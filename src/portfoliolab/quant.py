from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
from scipy.optimize import minimize

from portfoliolab.catalog import CATALOG_BY_TICKER, enrich_allocation, infer_instrument, normalize_ticker
from portfoliolab.market import MarketDataService
from portfoliolab.models import (
    AllocationItem,
    BacktestMetrics,
    BacktestRequest,
    BacktestResponse,
    CurrencyCode,
    OptimizeRequest,
    RebalanceFreq,
    SimulationBasis,
    SimulationRequest,
    SimulationResponse,
    SimulationScenario,
    SimulationSummary,
    SimulationYearPoint,
)

TRADING_DAYS_PER_YEAR = 252
RISK_FREE_RATE = 0.03
# Monte Carlo expected return: history shrunk toward a long-term nominal equilibrium (log terms)
SIM_HIST_WEIGHT = 0.75
SIM_EQUILIBRIUM_LOG_RETURN = 0.068
SIM_SEED = 20261218
SIM_LOWER_RETURN_SHIFT = 0.02


@dataclass
class DailyBacktest:
    alloc_list: list[AllocationItem]
    target_weights: np.ndarray
    asset_prices: pd.DataFrame
    latest_fx: float
    warnings: list[str]
    bench_ticker: str
    port_vals: np.ndarray
    port_twr: np.ndarray
    port_metrics: BacktestMetrics
    bench_vals: np.ndarray | None
    bench_twr: np.ndarray | None
    bench_metrics: BacktestMetrics | None


class QuantEngine:
    def __init__(self, market: MarketDataService) -> None:
        self.market = market

    def _build_aligned_prices(
        self,
        tickers: list[str],
        base_currency: CurrencyCode,
        start_date: str,
        end_date: str | None,
    ) -> tuple[pd.DataFrame, float, list[str]]:
        warnings: list[str] = []
        raw_series: dict[str, pd.Series] = {}
        currencies: dict[str, CurrencyCode] = {}

        for tk in tickers:
            norm = normalize_ticker(tk)
            info = infer_instrument(norm)
            s = self.market.get_price_series(norm, start_date=start_date, end_date=end_date)
            if s.empty:
                raise ValueError(f"종목 '{norm}'의 지정 구간 시세가 비어 있습니다.")
            raw_series[norm] = s
            currencies[norm] = info.currency

        df = pd.DataFrame(raw_series).sort_index()
        # Check if any newly listed ETF truncates the window significantly
        req_start_ts = pd.to_datetime(start_date)
        first_valid_dates = {col: df[col].first_valid_index() for col in df.columns}
        latest_inception_col = max(first_valid_dates, key=lambda c: first_valid_dates[c] or req_start_ts)
        latest_inception = first_valid_dates[latest_inception_col]
        if latest_inception is not None and (latest_inception - req_start_ts).days > 60:
            warnings.append(
                f"'{latest_inception_col}' 종목의 상장일({latest_inception.strftime('%Y-%m-%d')})에 맞춰 공통 백테스트 시작일이 자동 조정되었습니다."
            )

        # Forward-fill across US/KR holiday mismatches after common start date, then drop leading NaNs
        df = df.ffill().dropna(how="any")
        if len(df) < 20:
            raise ValueError("선택한 종목들의 공통 거래일 데이터가 20일 미만이어서 백테스트할 수 없습니다.")

        fx_series = self.market.get_usdkrw_series(
            start_date=df.index[0].strftime("%Y-%m-%d"),
            end_date=df.index[-1].strftime("%Y-%m-%d"),
        )
        fx_aligned = fx_series.reindex(df.index).ffill().bfill()
        if fx_aligned.isna().all():
            fx_aligned = pd.Series(1380.0, index=df.index)
        latest_fx = float(fx_aligned.iloc[-1])

        converted = pd.DataFrame(index=df.index)
        for col in df.columns:
            cur = currencies[col]
            if cur == base_currency:
                converted[col] = df[col]
            elif cur == "USD" and base_currency == "KRW":
                converted[col] = df[col] * fx_aligned
            elif cur == "KRW" and base_currency == "USD":
                converted[col] = df[col] / fx_aligned
            else:
                converted[col] = df[col]

        return converted, round(latest_fx, 2), warnings

    def compute_daily(self, req: BacktestRequest) -> DailyBacktest:
        """Run the backtest and keep full daily series (used by the API response and preset evidence)."""
        active_allocs = [enrich_allocation(a) for a in req.allocations if a.weight > 0]
        if not active_allocs:
            raise ValueError("비중이 0보다 큰 종목을 최소 1개 이상 포함해 주세요.")

        # Merge duplicate tickers if any
        merged: dict[str, AllocationItem] = {}
        for a in active_allocs:
            if a.ticker in merged:
                merged[a.ticker].weight += a.weight
            else:
                merged[a.ticker] = a.model_copy()
        alloc_list = list(merged.values())

        total_w = sum(a.weight for a in alloc_list)
        target_weights = np.array([a.weight / total_w for a in alloc_list], dtype=float)
        tickers = [a.ticker for a in alloc_list]

        end_dt = req.end_date or datetime.now().strftime("%Y-%m-%d")
        if req.start_date:
            start_dt = req.start_date
        else:
            start_dt = (datetime.strptime(end_dt, "%Y-%m-%d") - timedelta(days=int(req.lookback_years * 365.25 + 10))).strftime(
                "%Y-%m-%d"
            )

        bench_norm = normalize_ticker(req.benchmark) if req.benchmark else ""
        fetch_tickers = list(dict.fromkeys(tickers + ([bench_norm] if bench_norm else [])))

        try:
            prices_all, latest_fx, warnings = self._build_aligned_prices(
                fetch_tickers, req.base_currency, start_dt, end_dt
            )
            has_bench = bool(bench_norm and bench_norm in prices_all.columns)
        except Exception:
            prices_all, latest_fx, warnings = self._build_aligned_prices(tickers, req.base_currency, start_dt, end_dt)
            has_bench = False

        asset_prices = prices_all[tickers]
        est_div = sum(
            (CATALOG_BY_TICKER.get(a.ticker).dividend_yield_est or 0.0) * (a.weight / total_w)
            if a.ticker in CATALOG_BY_TICKER
            else 0.0
            for a in alloc_list
        )

        port_vals, port_twr, total_invested = self._simulate_portfolio(
            prices=asset_prices,
            target_weights=target_weights,
            initial_capital=req.initial_capital,
            monthly_contribution=req.monthly_contribution,
            rebalance_freq=req.rebalance_freq,
            fee_rate=req.fee_bps / 10_000.0,
        )
        port_metrics = self._compute_metrics(
            dates=asset_prices.index,
            values=port_vals,
            twr_index=port_twr,
            initial_capital=req.initial_capital,
            total_invested=total_invested,
            est_div_yield=est_div,
        )

        bench_metrics: BacktestMetrics | None = None
        bench_vals: np.ndarray | None = None
        bench_twr: np.ndarray | None = None
        if has_bench:
            bench_df = prices_all[[bench_norm]]
            bench_vals, bench_twr, bench_inv = self._simulate_portfolio(
                prices=bench_df,
                target_weights=np.array([1.0]),
                initial_capital=req.initial_capital,
                monthly_contribution=req.monthly_contribution,
                rebalance_freq="NONE",
                fee_rate=0.0,
            )
            bench_div = (
                (CATALOG_BY_TICKER[bench_norm].dividend_yield_est or 0.0) if bench_norm in CATALOG_BY_TICKER else 0.0
            )
            bench_metrics = self._compute_metrics(
                dates=bench_df.index,
                values=bench_vals,
                twr_index=bench_twr,
                initial_capital=req.initial_capital,
                total_invested=bench_inv,
                est_div_yield=bench_div,
            )

        return DailyBacktest(
            alloc_list=alloc_list,
            target_weights=target_weights,
            asset_prices=asset_prices,
            latest_fx=latest_fx,
            warnings=warnings,
            bench_ticker=bench_norm if has_bench else "",
            port_vals=port_vals,
            port_twr=port_twr,
            port_metrics=port_metrics,
            bench_vals=bench_vals,
            bench_twr=bench_twr,
            bench_metrics=bench_metrics,
        )

    def run_backtest(self, req: BacktestRequest) -> BacktestResponse:
        run = self.compute_daily(req)
        alloc_list, target_weights, asset_prices = run.alloc_list, run.target_weights, run.asset_prices
        tickers = [a.ticker for a in alloc_list]
        port_vals, port_twr, port_metrics = run.port_vals, run.port_twr, run.port_metrics
        bench_vals, bench_twr, bench_metrics = run.bench_vals, run.bench_twr, run.bench_metrics
        bench_norm, has_bench = run.bench_ticker, bool(run.bench_ticker)
        latest_fx, warnings = run.latest_fx, run.warnings

        # Downsample curves to <= 350 points for smooth UI rendering while preserving peaks/troughs/endpoints
        dates_idx = asset_prices.index
        port_dd = self._drawdown_pct(port_twr)
        bench_dd = self._drawdown_pct(bench_twr) if bench_twr is not None else None

        step = max(1, len(dates_idx) // 320)
        sample_indices = sorted(set(list(range(0, len(dates_idx), step)) + [len(dates_idx) - 1, int(np.argmin(port_dd))]))

        equity_curve: list[dict[str, float | str]] = []
        drawdown_curve: list[dict[str, float | str]] = []
        for i in sample_indices:
            dt_str = dates_idx[i].strftime("%Y-%m-%d")
            eq_pt: dict[str, float | str] = {
                "date": dt_str,
                "portfolio": round(float(port_vals[i]), 2),
                "portfolio_twr": round(float((port_twr[i] - 1.0) * 100.0), 2),
            }
            dd_pt: dict[str, float | str] = {
                "date": dt_str,
                "portfolio": round(float(port_dd[i]), 2),
            }
            if bench_vals is not None and bench_twr is not None and bench_dd is not None:
                eq_pt["benchmark"] = round(float(bench_vals[i]), 2)
                eq_pt["benchmark_twr"] = round(float((bench_twr[i] - 1.0) * 100.0), 2)
                dd_pt["benchmark"] = round(float(bench_dd[i]), 2)
            equity_curve.append(eq_pt)
            drawdown_curve.append(dd_pt)

        # Annual returns from TWR index
        twr_series = pd.Series(port_twr, index=dates_idx)
        bench_twr_series = pd.Series(bench_twr, index=dates_idx) if bench_twr is not None else None
        annual_returns = self._compute_annual_returns(twr_series, bench_twr_series)

        # Correlation matrix & per-asset stats
        daily_rets = asset_prices.pct_change().dropna()
        corr_df = daily_rets.corr().fillna(0.0)
        corr_matrix: dict[str, dict[str, float]] = {
            r_tk: {c_tk: round(float(corr_df.loc[r_tk, c_tk]), 3) for c_tk in tickers} for r_tk in tickers
        }

        years_span = max((dates_idx[-1] - dates_idx[0]).days / 365.25, 1 / 252)
        individual_stats: list[dict[str, float | str]] = []
        for idx_a, a in enumerate(alloc_list):
            col_px = asset_prices[a.ticker].to_numpy(dtype=float)
            asset_twr = col_px / col_px[0]
            asset_cagr = (asset_twr[-1] ** (1.0 / years_span) - 1.0) * 100.0
            asset_vol = float(daily_rets[a.ticker].std(ddof=1) * np.sqrt(TRADING_DAYS_PER_YEAR) * 100.0) if len(daily_rets) > 1 else 0.0
            asset_mdd = float(np.min(self._drawdown_pct(asset_twr)))
            individual_stats.append(
                {
                    "ticker": a.ticker,
                    "name": a.name,
                    "weight_pct": round(float(target_weights[idx_a] * 100.0), 2),
                    "cagr_pct": round(float(asset_cagr), 2),
                    "volatility_pct": round(asset_vol, 2),
                    "max_drawdown_pct": round(abs(asset_mdd), 2),
                }
            )

        return BacktestResponse(
            base_currency=req.base_currency,
            fx_rate_used=latest_fx,
            portfolio_metrics=port_metrics,
            benchmark_ticker=bench_norm if has_bench else "",
            benchmark_metrics=bench_metrics,
            equity_curve=equity_curve,
            drawdown_curve=drawdown_curve,
            annual_returns=annual_returns,
            correlation_matrix=corr_matrix,
            individual_stats=individual_stats,
            warnings=warnings,
        )

    @staticmethod
    def _simulate_portfolio(
        prices: pd.DataFrame,
        target_weights: np.ndarray,
        initial_capital: float,
        monthly_contribution: float,
        rebalance_freq: RebalanceFreq,
        fee_rate: float,
    ) -> tuple[np.ndarray, np.ndarray, float]:
        px_mat = prices.to_numpy(dtype=float)
        dates = prices.index
        n_days, _ = px_mat.shape

        shares = (initial_capital * target_weights) / px_mat[0]
        total_invested = float(initial_capital)

        values = np.zeros(n_days, dtype=float)
        twr_index = np.ones(n_days, dtype=float)
        values[0] = initial_capital

        prev_month = (dates[0].year, dates[0].month)
        prev_quarter = (dates[0].year, (dates[0].month - 1) // 3)
        prev_year = dates[0].year

        for t in range(1, n_days):
            px_today = px_mat[t]
            val_before_flow = float(np.dot(shares, px_today))
            prev_val = values[t - 1]
            daily_ret = (val_before_flow / prev_val - 1.0) if prev_val > 0 else 0.0
            twr_index[t] = twr_index[t - 1] * (1.0 + daily_ret)

            dt = dates[t]
            cur_month = (dt.year, dt.month)
            cur_quarter = (dt.year, (dt.month - 1) // 3)
            cur_year = dt.year

            cur_val = val_before_flow
            if monthly_contribution > 0 and cur_month != prev_month:
                # Allocate new contribution toward under-weight assets first, or target weights
                cur_val += monthly_contribution
                total_invested += monthly_contribution
                shares += (monthly_contribution * target_weights) / px_today

            should_rebalance = False
            if rebalance_freq == "MONTHLY" and cur_month != prev_month:
                should_rebalance = True
            elif rebalance_freq == "QUARTERLY" and cur_quarter != prev_quarter:
                should_rebalance = True
            elif rebalance_freq == "YEARLY" and cur_year != prev_year:
                should_rebalance = True
            elif rebalance_freq == "BAND_5" and cur_val > 0:
                cur_weights = (shares * px_today) / cur_val
                if np.max(np.abs(cur_weights - target_weights)) >= 0.05:
                    should_rebalance = True

            if should_rebalance and cur_val > 0 and len(target_weights) > 1:
                cur_asset_vals = shares * px_today
                desired_vals = cur_val * target_weights
                turnover = float(np.sum(np.abs(desired_vals - cur_asset_vals))) * 0.5
                fee = turnover * fee_rate
                cur_val = max(0.0, cur_val - fee)
                shares = (cur_val * target_weights) / px_today

            values[t] = cur_val
            prev_month = cur_month
            prev_quarter = cur_quarter
            prev_year = cur_year

        return values, twr_index, total_invested

    @staticmethod
    def _drawdown_pct(twr_index: np.ndarray) -> np.ndarray:
        peaks = np.maximum.accumulate(twr_index)
        return ((twr_index - peaks) / peaks) * 100.0

    def _compute_metrics(
        self,
        dates: pd.DatetimeIndex,
        values: np.ndarray,
        twr_index: np.ndarray,
        initial_capital: float,
        total_invested: float,
        est_div_yield: float,
    ) -> BacktestMetrics:
        n_days = len(dates)
        years = max((dates[-1] - dates[0]).days / 365.25, 1.0 / TRADING_DAYS_PER_YEAR)

        twr_series = pd.Series(twr_index, index=dates)
        daily_rets = twr_series.pct_change().dropna()

        total_twr_pct = (float(twr_index[-1]) - 1.0) * 100.0
        cagr = (float(twr_index[-1]) ** (1.0 / years) - 1.0) * 100.0 if twr_index[-1] > 0 else -100.0
        vol = float(daily_rets.std(ddof=1) * np.sqrt(TRADING_DAYS_PER_YEAR) * 100.0) if len(daily_rets) > 1 else 0.0

        dd = self._drawdown_pct(twr_index)
        mdd = abs(float(np.min(dd)))

        rf_daily = (1.0 + RISK_FREE_RATE) ** (1.0 / TRADING_DAYS_PER_YEAR) - 1.0
        excess = daily_rets - rf_daily
        std_all = float(daily_rets.std(ddof=1)) if len(daily_rets) > 1 else 0.0
        sharpe = float((excess.mean() / std_all) * np.sqrt(TRADING_DAYS_PER_YEAR)) if std_all > 1e-12 else 0.0

        downside = excess[excess < 0]
        downside_std = float(np.sqrt(np.mean(np.square(downside)))) if len(downside) > 0 else 0.0
        sortino = float((excess.mean() / downside_std) * np.sqrt(TRADING_DAYS_PER_YEAR)) if downside_std > 1e-12 else 0.0

        annual_rows = self._compute_annual_returns(twr_series, None)
        yr_vals = [float(r["portfolio_pct"]) for r in annual_rows]

        return BacktestMetrics(
            start_date=dates[0].strftime("%Y-%m-%d"),
            end_date=dates[-1].strftime("%Y-%m-%d"),
            trading_days=n_days,
            initial_capital=round(initial_capital, 2),
            total_invested=round(total_invested, 2),
            final_value=round(float(values[-1]), 2),
            total_return_pct=round(total_twr_pct, 2),
            cagr_pct=round(cagr, 2),
            volatility_pct=round(vol, 2),
            max_drawdown_pct=round(mdd, 2),
            sharpe_ratio=round(sharpe, 2),
            sortino_ratio=round(sortino, 2),
            best_year_pct=round(max(yr_vals), 2) if yr_vals else None,
            worst_year_pct=round(min(yr_vals), 2) if yr_vals else None,
            est_dividend_yield_pct=round(est_div_yield, 2),
        )

    @staticmethod
    def _compute_annual_returns(
        port_twr: pd.Series, bench_twr: pd.Series | None
    ) -> list[dict[str, float | int]]:
        rows: list[dict[str, float | int]] = []
        years = sorted(port_twr.index.year.unique())
        prev_p = float(port_twr.iloc[0])
        prev_b = float(bench_twr.iloc[0]) if bench_twr is not None else None

        for yr in years:
            sub_p = port_twr[port_twr.index.year == yr]
            if sub_p.empty:
                continue
            end_p = float(sub_p.iloc[-1])
            ret_p = (end_p / prev_p - 1.0) * 100.0 if prev_p > 0 else 0.0
            prev_p = end_p

            item: dict[str, float | int] = {"year": int(yr), "portfolio_pct": round(ret_p, 2)}
            if bench_twr is not None and prev_b is not None:
                sub_b = bench_twr[bench_twr.index.year == yr]
                if not sub_b.empty:
                    end_b = float(sub_b.iloc[-1])
                    ret_b = (end_b / prev_b - 1.0) * 100.0 if prev_b > 0 else 0.0
                    prev_b = end_b
                    item["benchmark_pct"] = round(ret_b, 2)
            rows.append(item)
        return rows

    def optimize_weights(self, req: OptimizeRequest) -> list[AllocationItem]:
        items = [enrich_allocation(a) for a in req.allocations]
        if not items:
            raise ValueError("최적화할 종목이 없습니다.")

        n = len(items)
        locked_sum = 0.0
        free_indices: list[int] = []
        weights = np.zeros(n, dtype=float)

        for i, item in enumerate(items):
            if item.ticker in req.locked_tickers:
                w = float(req.locked_tickers[item.ticker])
                weights[i] = w
                locked_sum += w
            else:
                free_indices.append(i)

        remaining = round(100.0 - locked_sum, 4)
        if remaining <= 0 or not free_indices:
            total = float(np.sum(weights)) or 1.0
            for i, item in enumerate(items):
                item.weight = round(float(weights[i] / total * 100.0), 2)
            return items

        if req.method == "EQUAL" or len(free_indices) == 1:
            each = remaining / len(free_indices)
            for idx in free_indices:
                weights[idx] = each
        else:
            end_dt = datetime.now().strftime("%Y-%m-%d")
            start_dt = (datetime.now() - timedelta(days=int(req.lookback_years * 365.25 + 10))).strftime("%Y-%m-%d")
            free_tickers = [items[i].ticker for i in free_indices]
            prices, _, _ = self._build_aligned_prices(free_tickers, req.base_currency, start_dt, end_dt)
            rets = prices[free_tickers].pct_change().dropna()
            k = len(free_indices)

            if req.method == "INVERSE_VOL":
                vols = rets.std(ddof=1).to_numpy(dtype=float) * np.sqrt(TRADING_DAYS_PER_YEAR)
                inv = np.where(vols > 1e-8, 1.0 / vols, 1.0)
                raw_w = inv / np.sum(inv)
            else:
                mean_ann = rets.mean().to_numpy(dtype=float) * TRADING_DAYS_PER_YEAR
                cov_ann = rets.cov().to_numpy(dtype=float) * TRADING_DAYS_PER_YEAR

                rem_frac = remaining / 100.0
                lo = min(req.min_weight / 100.0, rem_frac / k)
                hi = max(req.max_weight / 100.0, rem_frac / k)
                bounds = [(lo, min(hi, rem_frac)) for _ in range(k)]
                x0 = np.full(k, rem_frac / k)

                if req.method == "MIN_VOL":
                    def obj(w: np.ndarray) -> float:
                        return float(w.T @ cov_ann @ w)
                elif req.method == "MAX_RETURN":
                    def obj(w: np.ndarray) -> float:
                        # Maximize annualized return with a tiny variance tie-breaker
                        return -float(np.dot(w, mean_ann)) + 1e-4 * float(w.T @ cov_ann @ w)
                else:  # MAX_SHARPE
                    def obj(w: np.ndarray) -> float:
                        port_ret = float(np.dot(w, mean_ann))
                        port_vol = float(np.sqrt(max(w.T @ cov_ann @ w, 1e-12)))
                        return -((port_ret - RISK_FREE_RATE * rem_frac) / port_vol)

                res = minimize(
                    obj,
                    x0=x0,
                    method="SLSQP",
                    bounds=bounds,
                    constraints={"type": "eq", "fun": lambda w: float(np.sum(w)) - rem_frac},
                )
                raw_w = (res.x / np.sum(res.x)) if res.success and np.sum(res.x) > 0 else np.full(k, 1.0 / k)

            for pos, idx in enumerate(free_indices):
                weights[idx] = float(raw_w[pos]) * remaining

        # Normalize exact 100.00%
        rounded = [round(float(w), 2) for w in weights]
        diff = round(100.0 - sum(rounded), 2)
        if abs(diff) > 0 and free_indices:
            largest_free = max(free_indices, key=lambda idx: rounded[idx])
            rounded[largest_free] = round(rounded[largest_free] + diff, 2)

        for i, item in enumerate(items):
            item.weight = max(0.0, rounded[i])
        return items

    def run_simulation(self, req: SimulationRequest) -> SimulationResponse:
        active_allocs = [enrich_allocation(a) for a in req.allocations if a.weight > 0]
        if not active_allocs:
            raise ValueError("비중이 0보다 큰 종목을 최소 1개 이상 포함해 주세요.")

        if req.initial_capital <= 0 and req.monthly_contribution <= 0:
            raise ValueError("초기 투자금 또는 월 적립금 중 하나는 0보다 커야 시뮬레이션할 수 있습니다.")

        merged: dict[str, AllocationItem] = {}
        for a in active_allocs:
            if a.ticker in merged:
                merged[a.ticker].weight += a.weight
            else:
                merged[a.ticker] = a.model_copy()
        alloc_list = list(merged.values())

        total_w = sum(a.weight for a in alloc_list)
        weights = np.array([a.weight / total_w for a in alloc_list], dtype=float)
        tickers = [a.ticker for a in alloc_list]

        end_dt = datetime.now().strftime("%Y-%m-%d")
        start_dt = (datetime.now() - timedelta(days=int(req.lookback_years * 365.25 + 10))).strftime("%Y-%m-%d")
        prices, latest_fx, warnings = self._build_aligned_prices(tickers, req.base_currency, start_dt, end_dt)

        daily_simple = prices[tickers].pct_change().dropna()
        port_daily_simple = daily_simple.to_numpy(dtype=float) @ weights
        port_daily_log = np.log1p(np.clip(port_daily_simple, -0.95, None))

        # Annualized drift & volatility from historical daily log returns, shrunk slightly toward long-term equilibrium
        hist_mu_ann = float(np.mean(port_daily_log) * TRADING_DAYS_PER_YEAR)
        # Mild shrinkage toward 7.0% nominal equilibrium so short hot streaks don't extrapolate unrealistically
        shrunk_log_mu_ann = SIM_HIST_WEIGHT * hist_mu_ann + (1.0 - SIM_HIST_WEIGHT) * SIM_EQUILIBRIUM_LOG_RETURN
        sigma_ann = float(np.std(port_daily_log, ddof=1) * np.sqrt(TRADING_DAYS_PER_YEAR))

        # Expected geometric CAGR = exp(mu_log) - 1; arithmetic expected return = exp(mu_log + 0.5*sigma^2) - 1
        expected_cagr_pct = (np.exp(shrunk_log_mu_ann) - 1.0) * 100.0
        est_div_pct = sum(
            (CATALOG_BY_TICKER.get(a.ticker).dividend_yield_est or 0.0) * (a.weight / total_w)
            if a.ticker in CATALOG_BY_TICKER
            else 0.0
            for a in alloc_list
        )

        n_years = req.horizon_years
        n_months = n_years * 12
        n_paths = req.num_paths

        dt_m = 1.0 / 12.0
        mu_m = shrunk_log_mu_ann * dt_m
        sigma_m = sigma_ann * np.sqrt(dt_m)

        rng = np.random.default_rng(SIM_SEED)
        shocks = rng.normal(loc=mu_m, scale=sigma_m, size=(n_paths, n_months))
        growth_factors = np.exp(shocks)

        vals = np.full(n_paths, float(req.initial_capital), dtype=float)
        invested_cum = float(req.initial_capital)

        yearly_points: list[SimulationYearPoint] = [
            SimulationYearPoint(
                year=0,
                invested=round(invested_cum, 2),
                p10=round(float(req.initial_capital), 2),
                p25=round(float(req.initial_capital), 2),
                p50=round(float(req.initial_capital), 2),
                p75=round(float(req.initial_capital), 2),
                p90=round(float(req.initial_capital), 2),
                real_p50=round(float(req.initial_capital), 2),
                est_monthly_dividend_p50=round(float(req.initial_capital) * (est_div_pct / 100.0) / 12.0, 2),
            )
        ]

        expected_goal_year: int | None = 0 if (req.goal_amount > 0 and req.initial_capital >= req.goal_amount) else None
        infl_rate = req.inflation_pct / 100.0
        contrib_growth = req.annual_contribution_growth_pct / 100.0

        for m in range(n_months):
            yr_idx = m // 12
            monthly_add = float(req.monthly_contribution) * ((1.0 + contrib_growth) ** yr_idx)
            vals = vals * growth_factors[:, m] + monthly_add
            invested_cum += monthly_add

            if (m + 1) % 12 == 0:
                yr = yr_idx + 1
                p10, p25, p50, p75, p90 = np.percentile(vals, [10, 25, 50, 75, 90])
                deflator = (1.0 + infl_rate) ** yr
                real_p50 = float(p50) / deflator
                div_monthly = float(p50) * (est_div_pct / 100.0) / 12.0
                if expected_goal_year is None and req.goal_amount > 0 and float(p50) >= req.goal_amount:
                    expected_goal_year = yr
                yearly_points.append(
                    SimulationYearPoint(
                        year=yr,
                        invested=round(invested_cum, 2),
                        p10=round(float(p10), 2),
                        p25=round(float(p25), 2),
                        p50=round(float(p50), 2),
                        p75=round(float(p75), 2),
                        p90=round(float(p90), 2),
                        real_p50=round(real_p50, 2),
                        est_monthly_dividend_p50=round(div_monthly, 2),
                    )
                )

        last_pt = yearly_points[-1]
        goal_prob = float(np.mean(vals >= req.goal_amount) * 100.0) if req.goal_amount > 0 else 100.0
        swr_monthly = last_pt.p50 * 0.04 / 12.0

        summary = SimulationSummary(
            horizon_years=n_years,
            num_paths=n_paths,
            expected_annual_return_pct=round(float(expected_cagr_pct), 2),
            expected_volatility_pct=round(float(sigma_ann * 100.0), 2),
            est_dividend_yield_pct=round(float(est_div_pct), 2),
            total_invested=last_pt.invested,
            final_p10=last_pt.p10,
            final_p50=last_pt.p50,
            final_p90=last_pt.p90,
            real_final_p50=last_pt.real_p50,
            est_monthly_dividend_p50=last_pt.est_monthly_dividend_p50,
            est_safe_withdrawal_monthly_p50=round(swr_monthly, 2),
            goal_amount=round(float(req.goal_amount), 2),
            goal_achievement_prob_pct=round(goal_prob, 1),
            expected_goal_year=expected_goal_year,
        )

        basis = self._simulation_basis(
            req=req,
            dates=prices.index,
            port_daily_simple=port_daily_simple,
            hist_mu_ann=hist_mu_ann,
            mu_ann=shrunk_log_mu_ann,
            sigma_ann=sigma_ann,
            base_p50=float(last_pt.p50),
            base_goal_prob=goal_prob,
        )

        return SimulationResponse(
            base_currency=req.base_currency,
            fx_rate_used=latest_fx,
            summary=summary,
            yearly_projections=yearly_points,
            warnings=warnings,
            basis=basis,
        )

    @staticmethod
    def _final_values(req: SimulationRequest, mu_ann: float, sigma_ann: float) -> np.ndarray:
        """Final wealth of every path for a given log drift; same seed and cash flows as the main run."""
        n_months = req.horizon_years * 12
        rng = np.random.default_rng(SIM_SEED)
        shocks = rng.normal(loc=mu_ann / 12.0, scale=sigma_ann * np.sqrt(1.0 / 12.0), size=(req.num_paths, n_months))
        growth = np.exp(shocks)
        vals = np.full(req.num_paths, float(req.initial_capital), dtype=float)
        contrib_growth = req.annual_contribution_growth_pct / 100.0
        for m in range(n_months):
            vals = vals * growth[:, m] + float(req.monthly_contribution) * ((1.0 + contrib_growth) ** (m // 12))
        return vals

    def _simulation_basis(
        self,
        req: SimulationRequest,
        dates: pd.DatetimeIndex,
        port_daily_simple: np.ndarray,
        hist_mu_ann: float,
        mu_ann: float,
        sigma_ann: float,
        base_p50: float,
        base_goal_prob: float,
    ) -> SimulationBasis:
        data_years = max((dates[-1] - dates[0]).days / 365.25, 1.0 / TRADING_DAYS_PER_YEAR)
        twr = np.concatenate([[1.0], np.cumprod(1.0 + port_daily_simple)])
        twr_series = pd.Series(twr, index=dates[: len(twr)])
        hist_mdd = abs(float(np.min(self._drawdown_pct(twr))))
        worst_12m = (
            (float(np.min(twr[TRADING_DAYS_PER_YEAR:] / twr[:-TRADING_DAYS_PER_YEAR])) - 1.0) * 100.0
            if len(twr) > TRADING_DAYS_PER_YEAR
            else None
        )
        monthly = twr_series.resample("ME").last()
        monthly = pd.concat([twr_series.iloc[:1], monthly]).pct_change().dropna()
        worst_month = float(monthly.min()) if not monthly.empty else 0.0

        # Probability the model draws a month at least as bad as the worst one in the data
        mu_m, sigma_m = mu_ann / 12.0, sigma_ann * math.sqrt(1.0 / 12.0)
        if sigma_m > 1e-12 and worst_month > -1.0:
            z = (math.log1p(worst_month) - mu_m) / sigma_m
            model_worst_prob = 0.5 * (1.0 + math.erf(z / math.sqrt(2.0))) * 100.0
        else:
            model_worst_prob = 0.0

        def goal_prob(vals: np.ndarray) -> float:
            return float(np.mean(vals >= req.goal_amount) * 100.0) if req.goal_amount > 0 else 100.0

        scenarios = [
            SimulationScenario(
                key="BASE",
                label="기본 (현재 결과)",
                expected_annual_return_pct=round((math.exp(mu_ann) - 1.0) * 100.0, 2),
                final_p50=round(base_p50, 2),
                goal_achievement_prob_pct=round(base_goal_prob, 1),
            )
        ]
        lower_mu = mu_ann - SIM_LOWER_RETURN_SHIFT
        lower = self._final_values(req, lower_mu, sigma_ann)
        scenarios.append(
            SimulationScenario(
                key="LOWER",
                label=f"기대수익률이 {SIM_LOWER_RETURN_SHIFT * 100:.0f}%p 낮다면",
                expected_annual_return_pct=round((math.exp(lower_mu) - 1.0) * 100.0, 2),
                final_p50=round(float(np.median(lower)), 2),
                goal_achievement_prob_pct=round(goal_prob(lower), 1),
            )
        )
        hist = self._final_values(req, hist_mu_ann, sigma_ann)
        scenarios.append(
            SimulationScenario(
                key="HISTORICAL",
                label="과거 수익률이 그대로 이어진다면",
                expected_annual_return_pct=round((math.exp(hist_mu_ann) - 1.0) * 100.0, 2),
                final_p50=round(float(np.median(hist)), 2),
                goal_achievement_prob_pct=round(goal_prob(hist), 1),
            )
        )

        hist_cagr = (math.exp(hist_mu_ann) - 1.0) * 100.0
        cautions: list[str] = []
        if data_years < 5:
            cautions.append(
                f"사용한 데이터가 {data_years:.1f}년뿐이라 큰 하락장을 포함하지 않았을 수 있습니다. 변동성과 위험이 실제보다 작게 잡혔을 수 있습니다."
            )
        if hist_cagr > 12.0:
            cautions.append(
                f"과거 연복리 {hist_cagr:.1f}%는 장기 평균보다 높은 구간입니다. 장기 평균 쪽으로 25%만 낮췄으므로 결과가 낙관적일 수 있습니다."
            )
        if hist_cagr > 20.0:
            cautions.append(
                "지금 성과가 좋은 종목·지수를 골라 과거를 계산하면 수익률이 부풀려집니다(사후 선택 편향). 과거 수익률이 다시 반복된다고 보기 어렵습니다."
            )
        if data_years + 0.5 < req.lookback_years:
            cautions.append(
                f"요청한 {req.lookback_years}년보다 짧은 {data_years:.1f}년치만 사용했습니다(가장 늦게 상장된 종목 기준)."
            )
        if model_worst_prob < 0.5 and worst_month < -0.05:
            once_in = 100.0 / model_worst_prob / 12.0 if model_worst_prob > 0 else float("inf")
            span = f"약 {once_in:,.0f}년에 한 번" if math.isfinite(once_in) else "사실상 0%"
            cautions.append(
                f"과거 최악의 달({worst_month * 100:.1f}%)이 이 모델에서는 {span} 수준으로만 나옵니다. 모델이 급락 가능성을 과소평가하므로 하위 10% 값도 더 나빠질 수 있습니다."
            )

        return SimulationBasis(
            data_start=dates[0].strftime("%Y-%m-%d"),
            data_end=dates[-1].strftime("%Y-%m-%d"),
            data_years=round(data_years, 1),
            lookback_years_requested=req.lookback_years,
            hist_cagr_pct=round(hist_cagr, 2),
            equilibrium_return_pct=round((math.exp(SIM_EQUILIBRIUM_LOG_RETURN) - 1.0) * 100.0, 2),
            hist_weight_pct=round(SIM_HIST_WEIGHT * 100.0, 0),
            expected_annual_return_pct=round((math.exp(mu_ann) - 1.0) * 100.0, 2),
            volatility_pct=round(sigma_ann * 100.0, 2),
            hist_max_drawdown_pct=round(hist_mdd, 2),
            hist_worst_12m_pct=round(worst_12m, 2) if worst_12m is not None else None,
            hist_worst_month_pct=round(worst_month * 100.0, 2),
            model_worst_month_prob_pct=round(model_worst_prob, 3),
            num_paths=req.num_paths,
            scenarios=scenarios,
            cautions=cautions,
        )
