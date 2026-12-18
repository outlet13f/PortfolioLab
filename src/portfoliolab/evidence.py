"""Measured evidence for the curated presets.

For every preset this runs the same backtest engine the dashboard uses over the longest
common history, reports how the portfolio behaved in well-known stress windows, and,
when short-lived Korean-listed ETFs cut the history short, re-runs it on a clearly
labeled proxy-extended history (same or similar index, converted to the ETF's currency).
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd

from portfoliolab.catalog import PRESET_PORTFOLIOS, enrich_allocation, normalize_ticker
from portfoliolab.market import MarketDataService
from portfoliolab.models import (
    AllocationItem,
    BacktestRequest,
    EvidenceRun,
    HoldingPeriodStat,
    PresetEvidence,
    PresetEvidenceResponse,
    ProxyNote,
    StressWindowResult,
)
from portfoliolab.quant import DailyBacktest, QuantEngine
from portfoliolab.suitability import assess

logger = logging.getLogger(__name__)

EVIDENCE_TTL = timedelta(hours=12)
EVIDENCE_RETRY_TTL = timedelta(minutes=15)  # when some presets failed (usually Yahoo throttling)
LOOKBACK_YEARS = 20
MIN_EXTENSION_DAYS = 365
HOLDING_YEARS = (1, 3, 5, 10)
TRADING_DAYS = 252
# With less history than this the backtested MDD has not seen a real crisis: never score below the estimate.
SHORT_HISTORY_YEARS = 5.0


@dataclass(frozen=True)
class StressWindow:
    key: str
    label: str
    start: str
    end: str


STRESS_WINDOWS: tuple[StressWindow, ...] = (
    StressWindow("2018Q4", "2018년 4분기 급락", "2018-09-20", "2018-12-24"),
    StressWindow("COVID2020", "2020년 코로나 폭락", "2020-02-19", "2020-03-23"),
    StressWindow("RATES2022", "2022년 금리 급등기", "2022-01-03", "2022-10-12"),
)


@dataclass(frozen=True)
class Proxy:
    proxy: str
    convert_fx: bool  # True: proxy is USD, the ETF is unhedged KRW -> multiply by USD/KRW
    quality: str  # SAME_INDEX | SIMILAR
    note: str


# Only used before the real ETF existed; spliced so the series joins the real price on its first day.
PROXIES: dict[str, Proxy] = {
    "360750": Proxy("SPY", True, "SAME_INDEX", "S&P500 동일 지수 (환노출, 원화 환산)"),
    "133690": Proxy("QQQ", True, "SAME_INDEX", "나스닥100 동일 지수 (환노출, 원화 환산)"),
    "458730": Proxy("SCHD", True, "SAME_INDEX", "다우존스 미국배당100 동일 지수 (환노출, 원화 환산)"),
    "381180": Proxy("QQQ", True, "SIMILAR", "미국테크TOP10 → 나스닥100으로 근사 (실제보다 낙폭이 작게 나올 수 있음)"),
    "305080": Proxy("IEF", True, "SIMILAR", "미국채10년선물 → 미국 7-10년 국채 ETF (원화 환산)"),
    "411060": Proxy("GLD", True, "SIMILAR", "KRX 금현물 → 국제 금 가격 (원화 환산)"),
    "453850": Proxy("TLT", False, "SIMILAR", "미국30년국채(환헤지) → 20년+ 국채 ETF 달러 수익률 (헤지 비용 미반영)"),
    "365780": Proxy("148070", False, "SAME_INDEX", "국고채 10년 동일 지수 (KOSEF 국고채10년)"),
    "459580": Proxy("153130", False, "SIMILAR", "CD금리 → 국내 단기채권 ETF"),
    "SGOV": Proxy("SHV", False, "SIMILAR", "0-3개월 미국 국채 → 단기 국채 ETF"),
}


class ProxyMarket:
    """Market view that back-fills short ETF histories with a scaled proxy series."""

    def __init__(self, base: MarketDataService) -> None:
        self.base = base
        self.used: dict[str, Proxy] = {}

    def get_usdkrw_series(self, start_date: str | None = None, end_date: str | None = None) -> pd.Series:
        return self.base.get_usdkrw_series(start_date=start_date, end_date=end_date)

    def get_price_series(self, ticker: str, start_date: str | None = None, end_date: str | None = None) -> pd.Series:
        norm = normalize_ticker(ticker)
        actual = self.base.get_price_series(norm)
        proxy = PROXIES.get(norm)
        if proxy is not None and not actual.empty:
            try:
                spliced = splice_proxy(actual, self._proxy_series(proxy))
            except Exception as exc:  # proxy unavailable: fall back to real data only
                logger.warning("proxy %s for %s unavailable: %s", proxy.proxy, norm, exc)
                spliced = actual
            if spliced.index[0] < actual.index[0]:
                self.used[norm] = proxy
            actual = spliced
        if start_date:
            actual = actual[actual.index >= pd.to_datetime(start_date)]
        if end_date:
            actual = actual[actual.index <= pd.to_datetime(end_date)]
        return actual

    def _proxy_series(self, proxy: Proxy) -> pd.Series:
        px = self.base.get_price_series(proxy.proxy)
        if proxy.convert_fx:
            fx = self.base.get_usdkrw_series(
                start_date=px.index[0].strftime("%Y-%m-%d"), end_date=px.index[-1].strftime("%Y-%m-%d")
            )
            fx = fx.reindex(px.index).ffill().bfill()
            px = (px * fx).dropna()
        return px


def splice_proxy(actual: pd.Series, proxy: pd.Series) -> pd.Series:
    """Prepend the proxy's history, scaled so it meets the real series on its first date."""
    first = actual.index[0]
    before = proxy[proxy.index < first]
    anchor = proxy[proxy.index <= first]
    if before.empty or anchor.empty:
        return actual
    scaled = before * (float(actual.iloc[0]) / float(anchor.iloc[-1]))
    return pd.concat([scaled, actual]).sort_index()


def _window_stats(twr: pd.Series, window: StressWindow) -> tuple[float, float, float | None, bool] | None:
    """Drawdown from the running peak inside the window, window return, and months to regain that peak."""
    start, end = pd.to_datetime(window.start), pd.to_datetime(window.end)
    if twr.index[0] > start + timedelta(days=5):
        return None
    running_peak = twr.cummax()
    in_window = twr[(twr.index >= start) & (twr.index <= end)]
    if in_window.empty:
        return None
    dd = in_window / running_peak.loc[in_window.index] - 1.0
    trough_date = dd.idxmin()
    peak_value = float(running_peak.loc[trough_date])
    before_start = twr[twr.index <= start]
    start_value = float(before_start.iloc[-1]) if not before_start.empty else float(in_window.iloc[0])
    window_ret = float(in_window.iloc[-1]) / start_value - 1.0

    after = twr[twr.index > trough_date]
    regained = after[after >= peak_value]
    if regained.empty:
        months, recovered = None, False
    else:
        months, recovered = round((regained.index[0] - trough_date).days / 30.44, 1), True
    return round(float(dd.min()) * 100.0, 2), round(window_ret * 100.0, 2), months, recovered


def max_drawdown_path(dates: pd.DatetimeIndex, twr: np.ndarray) -> tuple[str, str, str | None, float | None]:
    """Peak date, trough date, recovery date and months from trough to regaining the peak, for the worst drawdown."""
    series = pd.Series(twr, index=dates)
    running_peak = series.cummax()
    trough = (series / running_peak - 1.0).idxmin()
    peak_value = float(running_peak.loc[trough])
    peak_date = series[: trough][series[: trough] >= peak_value].index[0]
    regained = series[(series.index > trough) & (series >= peak_value)]
    if regained.empty:
        return peak_date.strftime("%Y-%m-%d"), trough.strftime("%Y-%m-%d"), None, None
    rec = regained.index[0]
    return (
        peak_date.strftime("%Y-%m-%d"),
        trough.strftime("%Y-%m-%d"),
        rec.strftime("%Y-%m-%d"),
        round((rec - trough).days / 30.44, 1),
    )


def holding_period_stats(twr: np.ndarray) -> list[HoldingPeriodStat]:
    """For every possible start day: the return after holding N years. Skipped without a year of start days."""
    out: list[HoldingPeriodStat] = []
    for years in HOLDING_YEARS:
        h = years * TRADING_DAYS
        samples = len(twr) - h
        if samples < TRADING_DAYS:
            continue
        ratios = twr[h:] / twr[:-h]
        out.append(
            HoldingPeriodStat(
                years=years,
                samples=int(samples),
                loss_probability_pct=round(float(np.mean(ratios < 1.0)) * 100.0, 1),
                worst_return_pct=round((float(ratios.min()) - 1.0) * 100.0, 1),
                median_annual_return_pct=round((float(np.median(ratios)) ** (1.0 / years) - 1.0) * 100.0, 1),
            )
        )
    return out


def stress_results(dates: pd.DatetimeIndex, port_twr: np.ndarray, bench_twr: np.ndarray | None) -> list[StressWindowResult]:
    p_series = pd.Series(port_twr, index=dates)
    b_series = pd.Series(bench_twr, index=dates) if bench_twr is not None else None
    out: list[StressWindowResult] = []
    for w in STRESS_WINDOWS:
        p = _window_stats(p_series, w)
        res = StressWindowResult(key=w.key, label=w.label, start=w.start, end=w.end, covered=p is not None)
        if p is not None:
            res.portfolio_drawdown_pct, res.portfolio_return_pct, res.recovery_months, res.recovered = p
            b = _window_stats(b_series, w) if b_series is not None else None
            if b is not None:
                res.benchmark_drawdown_pct, _, res.benchmark_recovery_months, res.benchmark_recovered = b
        out.append(res)
    return out


def to_evidence_run(run: DailyBacktest, kind: str) -> EvidenceRun:
    m = run.port_metrics
    dates = run.asset_prices.index
    peak_date, trough_date, rec_date, rec_months = max_drawdown_path(dates, run.port_twr)
    return EvidenceRun(
        data_kind=kind,  # type: ignore[arg-type]
        start_date=m.start_date,
        end_date=m.end_date,
        years=round((dates[-1] - dates[0]).days / 365.25, 1),
        cagr_pct=m.cagr_pct,
        max_drawdown_pct=m.max_drawdown_pct,
        max_drawdown_date=trough_date,
        max_drawdown_peak_date=peak_date,
        max_drawdown_recovery_date=rec_date,
        max_drawdown_recovery_months=rec_months,
        volatility_pct=m.volatility_pct,
        sharpe_ratio=m.sharpe_ratio,
        worst_year_pct=m.worst_year_pct,
        benchmark_ticker=run.bench_ticker,
        benchmark_cagr_pct=run.bench_metrics.cagr_pct if run.bench_metrics else None,
        benchmark_max_drawdown_pct=run.bench_metrics.max_drawdown_pct if run.bench_metrics else None,
        stress=stress_results(dates, run.port_twr, run.bench_twr),
        holding_periods=holding_period_stats(run.port_twr),
    )


def _preset_request(preset: dict) -> BacktestRequest:
    krw = preset["base_currency"] == "KRW"
    return BacktestRequest(
        allocations=[AllocationItem(ticker=a["ticker"], weight=a["weight"]) for a in preset["allocations"]],
        lookback_years=LOOKBACK_YEARS,
        initial_capital=10_000_000 if krw else 10_000,
        monthly_contribution=0.0,
        base_currency=preset["base_currency"],
        rebalance_freq=preset["rebalance_freq"],
        benchmark=preset["benchmark"],
        fee_bps=10.0,
    )


def build_preset_evidence(market: MarketDataService, preset: dict, preset_id: int) -> PresetEvidence:
    ev = _build_runs(market, preset, preset_id)
    if ev.measured is not None:
        allocs = [enrich_allocation(AllocationItem(**a)) for a in preset["allocations"]]
        ev.suitability = assess(preset, allocs, ev)
    return ev


def _build_runs(market: MarketDataService, preset: dict, preset_id: int) -> PresetEvidence:
    ev = PresetEvidence(
        key=preset["key"],
        preset_id=preset_id,
        name=preset["name"],
        base_currency=preset["base_currency"],
        expected_mdd_hint_pct=float(preset.get("expected_mdd_hint", 0.0)),
    )
    req = _preset_request(preset)
    try:
        measured = QuantEngine(market).compute_daily(req)
    except Exception as exc:
        ev.error = f"실측 백테스트 실패: {exc}"
        return ev
    ev.measured = to_evidence_run(measured, "MEASURED")

    holdings = [normalize_ticker(a["ticker"]) for a in preset["allocations"]]
    firsts = {tk: market.get_price_series(tk).index[0] for tk in holdings}
    ev.limiting_ticker = max(firsts, key=lambda t: firsts[t])

    if not any(tk in PROXIES for tk in holdings):
        return ev
    proxy_market = ProxyMarket(market)
    try:
        extended = QuantEngine(proxy_market).compute_daily(req)  # type: ignore[arg-type]
    except Exception as exc:
        logger.warning("extended backtest failed for %s: %s", preset["key"], exc)
        return ev
    gained = (measured.asset_prices.index[0] - extended.asset_prices.index[0]).days
    if gained >= MIN_EXTENSION_DAYS:
        ev.extended = to_evidence_run(extended, "EXTENDED")
        ev.proxies = [
            ProxyNote(ticker=tk, proxy=p.proxy, quality=p.quality, note=p.note)  # type: ignore[arg-type]
            for tk, p in proxy_market.used.items()
            if tk in holdings or tk == normalize_ticker(preset["benchmark"])
        ]
    return ev


class PresetEvidenceService:
    """Computes evidence for all presets in a background thread and caches it in memory."""

    def __init__(self, market: MarketDataService) -> None:
        self.market = market
        self._lock = threading.Lock()
        self._items: list[PresetEvidence] = []
        self._computed_at: datetime | None = None
        self._thread: threading.Thread | None = None
        self._ttl = EVIDENCE_TTL

    def compute_all(self) -> list[PresetEvidence]:
        return [build_preset_evidence(self.market, p, -idx) for idx, p in enumerate(PRESET_PORTFOLIOS, start=1)]

    def _run(self) -> None:
        try:
            items = self.compute_all()
            with self._lock:
                # a transient fetch failure must not wipe a preset that was measured before
                previous = {ev.key: ev for ev in self._items if ev.measured is not None}
                items = [previous.get(ev.key, ev) if ev.measured is None else ev for ev in items]
                self._items = items
                self._computed_at = datetime.now(UTC)
                self._ttl = EVIDENCE_TTL if all(ev.measured is not None for ev in items) else EVIDENCE_RETRY_TTL
        except Exception:
            logger.exception("preset evidence computation failed")

    def matching_mdd(self) -> dict[str, tuple[float, str, float]]:
        """Preset key -> (MDD %, MEASURED|EXTENDED, years) from whatever has been computed, without starting work."""
        with self._lock:
            items = list(self._items)
        out: dict[str, tuple[float, str, float]] = {}
        for ev in items:
            run = ev.extended or ev.measured
            if run is None:
                continue
            if run.years < SHORT_HISTORY_YEARS and ev.expected_mdd_hint_pct > run.max_drawdown_pct:
                out[ev.key] = (ev.expected_mdd_hint_pct, "ESTIMATE", run.years)
            else:
                out[ev.key] = (run.max_drawdown_pct, run.data_kind, run.years)
        return out

    def get(self) -> PresetEvidenceResponse:
        with self._lock:
            fresh = self._computed_at is not None and datetime.now(UTC) - self._computed_at < self._ttl
            running = self._thread is not None and self._thread.is_alive()
            if not fresh and not running:
                self._thread = threading.Thread(target=self._run, name="preset-evidence", daemon=True)
                self._thread.start()
            return PresetEvidenceResponse(
                status="ready" if fresh else "computing",
                computed_at=self._computed_at.isoformat() if self._computed_at else None,
                items=list(self._items),
            )
