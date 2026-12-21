"""Proxy-extended historical price series for newly listed ETFs."""

from __future__ import annotations

import logging
from dataclasses import dataclass

import pandas as pd

from portfoliolab.catalog import normalize_ticker
from portfoliolab.market import MarketDataService

logger = logging.getLogger(__name__)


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


def splice_proxy(actual: pd.Series, proxy: pd.Series) -> pd.Series:
    """Prepend the proxy's history, scaled so it meets the real series on its first date."""
    first = actual.index[0]
    before = proxy[proxy.index < first]
    anchor = proxy[proxy.index <= first]
    if before.empty or anchor.empty:
        return actual
    scaled = before * (float(actual.iloc[0]) / float(anchor.iloc[-1]))
    return pd.concat([scaled, actual]).sort_index()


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
