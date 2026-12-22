from __future__ import annotations

import logging
import re
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx
import pandas as pd
import yfinance as yf
from yfinance.exceptions import YFRateLimitError

from portfoliolab.catalog import CURATED_INSTRUMENTS, infer_instrument, normalize_ticker
from portfoliolab.models import InstrumentInfo
from portfoliolab.storage import Storage

logger = logging.getLogger(__name__)

FX_TICKER = "USDKRW=X"
CACHE_TTL_HOURS = 12
# Bump when the meaning of cached remote prices changes, so old caches are fetched again.
# v2: KR prices are total-return (Naver ETFs already are; KR stocks get Yahoo dividend factors).
REMOTE_SOURCE = "remote-v2"


class MarketDataService:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    def search_instruments(self, query: str, limit: int = 15) -> list[InstrumentInfo]:
        q = query.strip()
        if not q:
            return CURATED_INSTRUMENTS[:limit]

        q_lower = q.lower()
        norm = normalize_ticker(q)
        scored: list[tuple[int, InstrumentInfo]] = []
        seen: set[str] = set()

        for item in CURATED_INSTRUMENTS:
            score = 0
            if item.ticker.upper() == norm:
                score = 100
            elif item.ticker.lower().startswith(q_lower):
                score = 80
            elif q_lower in item.name.lower():
                score = 70
            elif q_lower in item.description.lower() or q_lower in item.ticker.lower():
                score = 50
            if score > 0:
                scored.append((score, item))
                seen.add(item.ticker.upper())

        scored.sort(key=lambda x: (-x[0], x[1].ticker))
        results = [item for _, item in scored[:limit]]

        # Live autocomplete fallback if fewer than 5 curated matches
        if len(results) < 5 and len(q) >= 2:
            for remote in self._yahoo_autocomplete(q):
                if remote.ticker.upper() not in seen:
                    results.append(remote)
                    seen.add(remote.ticker.upper())
                if len(results) >= limit:
                    break

        return results[:limit]

    @staticmethod
    def _yahoo_autocomplete(query: str) -> list[InstrumentInfo]:
        url = "https://query2.finance.yahoo.com/v1/finance/search"
        try:
            resp = httpx.get(
                url,
                params={"q": query, "quotesCount": 8, "newsCount": 0},
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=4.0,
            )
            resp.raise_for_status()
            quotes = resp.json().get("quotes", [])
        except Exception:
            return []

        found: list[InstrumentInfo] = []
        for q in quotes:
            qtype = q.get("quoteType", "")
            if qtype not in ("ETF", "EQUITY"):
                continue
            raw_sym = q.get("symbol", "")
            if not raw_sym:
                continue
            norm = normalize_ticker(raw_sym)
            name = q.get("shortname") or q.get("longname") or norm
            is_kr = raw_sym.endswith((".KS", ".KQ")) or bool(re.fullmatch(r"\d{6}", norm))
            # Filter out non-KR / non-US exchanges
            exch = (q.get("exchange") or "").upper()
            if not is_kr and "." in raw_sym:
                continue
            if not is_kr and exch and exch not in ("PCX", "NMS", "NGM", "NYQ", "ASE", "BTS", "NCM"):
                continue
            found.append(
                InstrumentInfo(
                    ticker=norm,
                    name=str(name),
                    market="KR" if is_kr else "US",
                    currency="KRW" if is_kr else "USD",
                    asset_class="KR_EQUITY" if is_kr else "US_EQUITY",
                )
            )
        return found

    def get_price_series(
        self,
        ticker: str,
        start_date: str | None = None,
        end_date: str | None = None,
        force_refresh: bool = False,
    ) -> pd.Series:
        norm = FX_TICKER if ticker.upper() == FX_TICKER else normalize_ticker(ticker)
        cached_dict, fetched_at = self.storage.get_cached_prices(norm)

        needs_fetch = force_refresh or not cached_dict
        if not needs_fetch and self.storage.get_price_source(norm) == "remote":
            needs_fetch = True  # cached before total-return handling (REMOTE_SOURCE)
        if not needs_fetch and fetched_at:
            try:
                ts = datetime.fromisoformat(fetched_at)
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=UTC)
                if datetime.now(UTC) - ts > timedelta(hours=CACHE_TTL_HOURS):
                    needs_fetch = True
            except ValueError:
                needs_fetch = True

        if needs_fetch:
            fresh = self._fetch_remote_series(norm)
            if fresh:
                self.storage.save_cached_prices(norm, fresh, source=REMOTE_SOURCE)
                cached_dict.update(fresh)

        if not cached_dict:
            raise ValueError(f"종목 '{norm}'의 시세 데이터를 불러올 수 없습니다. 티커를 확인해 주세요.")

        series = pd.Series(cached_dict, name=norm, dtype=float)
        series.index = pd.to_datetime(series.index)
        series = series.sort_index()
        series = series[~series.index.duplicated(keep="last")]

        if start_date:
            series = series[series.index >= pd.to_datetime(start_date)]
        if end_date:
            series = series[series.index <= pd.to_datetime(end_date)]
        return series

    def get_latest_price(self, ticker: str) -> float:
        series = self.get_price_series(ticker)
        if series.empty:
            raise ValueError(f"종목 '{ticker}'의 최근 가격이 없습니다.")
        return float(series.iloc[-1])

    def get_usdkrw_series(self, start_date: str | None = None, end_date: str | None = None) -> pd.Series:
        try:
            return self.get_price_series(FX_TICKER, start_date=start_date, end_date=end_date)
        except Exception:
            idx = pd.date_range(start=start_date or "2010-01-01", end=end_date or datetime.now().strftime("%Y-%m-%d"), freq="B")
            return pd.Series(1380.0, index=idx, name=FX_TICKER)

    def get_latest_usdkrw(self, force_refresh: bool = False) -> float:
        try:
            s = self.get_price_series(FX_TICKER, force_refresh=force_refresh)
            if not s.empty:
                return float(s.iloc[-1])
        except Exception:
            pass
        return 1380.0

    def refresh_tickers(self, tickers: list[str], include_proxies: bool = True) -> dict:
        from portfoliolab.proxies import PROXIES

        targets: list[str] = []
        seen: set[str] = set()
        for raw in tickers:
            if not raw or not raw.strip():
                continue
            norm = FX_TICKER if raw.strip().upper() == FX_TICKER else normalize_ticker(raw)
            if norm not in seen:
                seen.add(norm)
                targets.append(norm)
            if include_proxies and norm in PROXIES:
                p_tk = normalize_ticker(PROXIES[norm].proxy)
                if p_tk not in seen:
                    seen.add(p_tk)
                    targets.append(p_tk)

        if FX_TICKER not in seen:
            targets.append(FX_TICKER)

        refreshed: list[str] = []
        latest_dates: dict[str, str] = {}
        for tk in targets:
            try:
                series = self.get_price_series(tk, force_refresh=True)
                if not series.empty:
                    refreshed.append(tk)
                    latest_dates[tk] = series.index[-1].strftime("%Y-%m-%d")
            except Exception as exc:
                logger.warning("Forced refresh skipped for %s: %s", tk, exc)

        fx_val = round(self.get_latest_usdkrw(force_refresh=False), 2)
        return {
            "refreshed_tickers": refreshed,
            "latest_dates": latest_dates,
            "fx_usdkrw": fx_val,
            "refreshed_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }

    def _fetch_remote_series(self, norm_ticker: str) -> dict[str, float]:
        if re.fullmatch(r"\d{6}", norm_ticker):
            naver_data = self._fetch_naver_kr_daily(norm_ticker)
            if naver_data:
                return add_kr_dividends(naver_data, self._fetch_yahoo_dividend_factor(norm_ticker))
            for suffix in (".KS", ".KQ"):
                yf_data = self._fetch_yfinance_daily(f"{norm_ticker}{suffix}")
                if yf_data:
                    return yf_data
            return {}
        return self._fetch_yfinance_daily(norm_ticker)

    @staticmethod
    def _fetch_naver_kr_daily(code: str, count: int = 3800) -> dict[str, float]:
        url = "https://fchart.stock.naver.com/sise.nhn"
        try:
            resp = httpx.get(
                url,
                params={"symbol": code, "timeframe": "day", "count": count, "requestType": 0},
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=8.0,
            )
            resp.raise_for_status()
            root = ET.fromstring(resp.text)
            prices: dict[str, float] = {}
            for item in root.findall(".//item"):
                raw = item.attrib.get("data", "")
                parts = raw.split("|")
                if len(parts) >= 5:
                    dt_raw, close_raw = parts[0], parts[4]
                    if len(dt_raw) == 8:
                        iso_dt = f"{dt_raw[:4]}-{dt_raw[4:6]}-{dt_raw[6:8]}"
                        px = float(close_raw)
                        if px > 0:
                            prices[iso_dt] = px
            return prices
        except Exception as exc:
            logger.warning("Naver fchart fetch failed for %s: %s", code, exc)
            return {}

    @staticmethod
    def _fetch_yahoo_dividend_factor(code: str) -> tuple[pd.Series, pd.Series] | None:
        """Yahoo's unadjusted close and Adj Close / Close (the cumulative dividend factor) for a KR code."""
        for suffix in (".KS", ".KQ"):
            try:
                symbol = f"{code}{suffix}"
                hist = _with_rate_limit_retry(
                    symbol, lambda s=symbol: yf.Ticker(s).history(period="max", interval="1d", auto_adjust=False)
                )
            except Exception as exc:
                logger.warning("yfinance dividend factor failed for %s%s: %s", code, suffix, exc)
                continue
            if hist is None or hist.empty or not {"Close", "Adj Close"} <= set(hist.columns):
                continue
            hist = hist[(hist["Close"] > 0) & (hist["Adj Close"] > 0)]
            idx = pd.DatetimeIndex(hist.index).tz_localize(None).normalize()
            raw = pd.Series(hist["Close"].to_numpy(dtype=float), index=idx)
            factor = pd.Series((hist["Adj Close"] / hist["Close"]).to_numpy(dtype=float), index=idx)
            return raw[~raw.index.duplicated()], factor[~factor.index.duplicated()]
        return None

    @staticmethod
    def _fetch_yfinance_daily(symbol: str) -> dict[str, float]:
        try:
            hist = _with_rate_limit_retry(
                symbol, lambda: yf.Ticker(symbol).history(period="15y", interval="1d", auto_adjust=True)
            )
            if hist is None or hist.empty or "Close" not in hist.columns:
                return {}
            closes = hist["Close"].dropna()
            out: dict[str, float] = {}
            for idx, val in closes.items():
                px = float(val)
                if px > 0:
                    dt_str = pd.Timestamp(idx).strftime("%Y-%m-%d")
                    out[dt_str] = round(px, 6)
            return out
        except Exception as exc:
            logger.warning("yfinance fetch failed for %s: %s", symbol, exc)
            return {}

    def get_instrument_info(self, ticker: str) -> InstrumentInfo:
        return infer_instrument(ticker)


YAHOO_RETRY_DELAYS_S = (3.0, 10.0)


def _with_rate_limit_retry[T](symbol: str, fetch: Callable[[], T]) -> T:
    """Yahoo throttles cloud IPs under bursts (e.g. right after a deploy, when every cache is cold).
    Back off and retry on that error only: an unknown ticker still fails at once."""
    for delay in (*YAHOO_RETRY_DELAYS_S, None):
        try:
            return fetch()
        except YFRateLimitError:
            if delay is None:
                raise
            logger.warning("Yahoo rate-limited %s; retrying in %.0fs", symbol, delay)
            time.sleep(delay)
    raise AssertionError("unreachable")


def add_kr_dividends(naver: dict[str, float], yahoo: tuple[pd.Series, pd.Series] | None) -> dict[str, float]:
    """Make Naver closes total-return when they are price-only.

    Naver's chart already reinvests ETF distributions but not stock dividends. Decide per ticker by
    comparing Naver with Yahoo's unadjusted close at the earliest common date where dividends matter:
    if Naver sits on the unadjusted price, multiply by Yahoo's Adj Close / Close factor.
    """
    if not yahoo:
        return naver
    raw, factor = yahoo
    nv = pd.Series(naver, dtype=float)
    nv.index = pd.to_datetime(nv.index)
    common = nv.index.intersection(raw.index)
    meaningful = [d for d in common if factor.loc[d] < 0.98]
    if not meaningful:
        return naver
    d0 = meaningful[0]
    adj0 = raw.loc[d0] * factor.loc[d0]
    if abs(nv.loc[d0] - raw.loc[d0]) >= abs(nv.loc[d0] - adj0):
        return naver  # already total-return (ETF)
    f = factor.reindex(nv.index.union(factor.index)).sort_index().ffill().bfill().reindex(nv.index)
    adjusted = nv * f
    return {d.strftime("%Y-%m-%d"): round(float(v), 4) for d, v in adjusted.items()}
