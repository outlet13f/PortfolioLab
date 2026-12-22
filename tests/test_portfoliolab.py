from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

from portfoliolab.ai_advisor import _extract_json_object, get_cli_availability, resolve_gemini_command
from portfoliolab.api import create_app
from portfoliolab.market import FX_TICKER
from portfoliolab.models import (
    AIDesignRequest,
    AllocationItem,
    BacktestRequest,
    HoldingItem,
    InvestorProfile,
    OptimizeRequest,
    RebalanceRequest,
)
from portfoliolab.rebalance import parse_holdings_csv


def _seed_synthetic_market(app_client: TestClient) -> None:
    storage = app_client.app.state.storage  # type: ignore[attr-defined]
    dates = pd.date_range("2021-01-04", periods=800, freq="B")
    rng = np.random.default_rng(42)

    def make_series(start_px: float, drift: float, vol: float) -> dict[str, float]:
        rets = rng.normal(drift / 252.0, vol / math.sqrt(252.0), size=len(dates))
        prices = start_px * np.cumprod(1.0 + rets)
        return {dt.strftime("%Y-%m-%d"): round(float(px), 4) for dt, px in zip(dates, prices, strict=True)}

    storage.save_cached_prices("SPY", make_series(380.0, 0.11, 0.16))
    storage.save_cached_prices("VOO", make_series(350.0, 0.11, 0.16))
    storage.save_cached_prices("QQQ", make_series(310.0, 0.14, 0.22))
    storage.save_cached_prices("SCHD", make_series(70.0, 0.09, 0.14))
    storage.save_cached_prices("IEF", make_series(115.0, 0.02, 0.07))
    storage.save_cached_prices("TLT", make_series(140.0, 0.01, 0.15))
    storage.save_cached_prices("GLD", make_series(175.0, 0.08, 0.13))
    storage.save_cached_prices("SGOV", make_series(100.0, 0.04, 0.01))
    storage.save_cached_prices("VTI", make_series(200.0, 0.11, 0.16))
    storage.save_cached_prices("VXUS", make_series(60.0, 0.06, 0.15))
    storage.save_cached_prices("VIG", make_series(150.0, 0.09, 0.14))
    storage.save_cached_prices("JEPI", make_series(55.0, 0.07, 0.11))

    # Korean listed ETFs
    storage.save_cached_prices("360750", make_series(11000.0, 0.13, 0.15))
    storage.save_cached_prices("458730", make_series(10000.0, 0.10, 0.13))
    storage.save_cached_prices("133690", make_series(65000.0, 0.15, 0.21))
    storage.save_cached_prices("305080", make_series(11500.0, 0.03, 0.08))
    storage.save_cached_prices("365780", make_series(105000.0, 0.03, 0.06))
    storage.save_cached_prices("411060", make_series(12000.0, 0.09, 0.12))
    storage.save_cached_prices("459580", make_series(1000000.0, 0.035, 0.005))
    storage.save_cached_prices("329200", make_series(5200.0, 0.06, 0.11))
    storage.save_cached_prices("453850", make_series(10200.0, 0.04, 0.13))
    storage.save_cached_prices("069500", make_series(32000.0, 0.05, 0.17))
    storage.save_cached_prices(FX_TICKER, make_series(1200.0, 0.04, 0.07))


def test_backtest_and_multi_currency_dca(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "test.db")
    client = TestClient(app)
    _seed_synthetic_market(client)

    req = BacktestRequest(
        allocations=[
            AllocationItem(ticker="SPY", weight=50),
            AllocationItem(ticker="360750", weight=30),
            AllocationItem(ticker="IEF", weight=20),
        ],
        start_date="2021-02-01",
        end_date="2024-01-25",
        initial_capital=10_000_000,
        monthly_contribution=500_000,
        base_currency="KRW",
        rebalance_freq="QUARTERLY",
        benchmark="SPY",
    )
    resp = client.post("/api/backtest", json=req.model_dump())
    assert resp.status_code == 200
    data = resp.json()
    assert data["base_currency"] == "KRW"
    assert data["portfolio_metrics"]["total_invested"] > 10_000_000
    assert data["portfolio_metrics"]["trading_days"] > 500
    assert data["benchmark_metrics"] is not None
    assert "SPY" in data["correlation_matrix"]
    assert len(data["individual_stats"]) == 3


def test_weight_optimization_with_lock(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "test.db")
    client = TestClient(app)
    _seed_synthetic_market(client)

    quant = app.state.quant
    opt_items = quant.optimize_weights(
        OptimizeRequest(
            allocations=[
                AllocationItem(ticker="SPY", weight=25),
                AllocationItem(ticker="IEF", weight=25),
                AllocationItem(ticker="GLD", weight=25),
                AllocationItem(ticker="SGOV", weight=25),
            ],
            method="MIN_VOL",
            lookback_years=3,
            base_currency="USD",
            locked_tickers={"SPY": 30.0},
        )
    )
    weights = {i.ticker: i.weight for i in opt_items}
    assert weights["SPY"] == 30.0
    assert abs(sum(weights.values()) - 100.0) < 0.05


def test_rebalance_standard_and_buy_only(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "test.db")
    client = TestClient(app)
    _seed_synthetic_market(client)

    allocs = [
        AllocationItem(ticker="360750", weight=60),
        AllocationItem(ticker="305080", weight=40),
    ]
    holdings = [
        HoldingItem(ticker="360750", quantity=100, avg_cost=10000, current_price=15000),
        HoldingItem(ticker="305080", quantity=10, avg_cost=11000, current_price=10000),
    ]

    # Buy-only mode: must never generate SELL orders
    buy_only_res = app.state.rebalancer.calculate(
        RebalanceRequest(
            allocations=allocs,
            holdings=holdings,
            additional_cash=1_000_000,
            base_currency="KRW",
            buy_only=True,
        )
    )
    assert all(a.delta_shares >= 0 for a in buy_only_res.actions)
    bond_act = next(a for a in buy_only_res.actions if a.ticker == "305080")
    assert bond_act.action == "BUY"
    assert bond_act.delta_shares > 0

    # Standard mode: overweight 360750 should be sold if additional_cash is 0
    std_res = app.state.rebalancer.calculate(
        RebalanceRequest(
            allocations=allocs,
            holdings=holdings,
            additional_cash=0,
            base_currency="KRW",
            buy_only=False,
        )
    )
    eq_act = next(a for a in std_res.actions if a.ticker == "360750")
    assert eq_act.action == "SELL"
    assert eq_act.delta_shares < 0


def test_csv_parser_cp949_and_utf8() -> None:
    kr_csv = "종목코드,종목명,보유수량,평균단가,계좌구분\nA360750,TIGER 미국S&P500,\"1,250\",\"15,400\",연금저축\nSPY,SPDR S&P 500,12,480.5,일반\n"
    items = parse_holdings_csv(kr_csv.encode("cp949"))
    assert len(items) == 2
    assert items[0].ticker == "360750"
    assert items[0].quantity == 1250
    assert items[0].account_type == "PENSION"
    assert items[1].ticker == "SPY"
    assert items[1].currency == "USD"


def test_ai_design_rule_engine_and_cli_helpers(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "test.db")
    client = TestClient(app)
    _seed_synthetic_market(client)

    parsed = _extract_json_object("결과입니다:\n```json\n{\"proposals\": [], \"advisor_commentary\": \"ok\"}\n```")
    assert parsed["advisor_commentary"] == "ok"

    avail = get_cli_availability()
    assert avail["rule"]["available"] is True
    assert any(m["value"] == "gemini-3-flash" for m in avail["gemini"]["models"])
    assert any(m["value"] == "sonnet" for m in avail["claude"]["models"])
    # Check gemini command resolver handles environment cleanly
    gem_cmd = resolve_gemini_command()
    assert gem_cmd is None or isinstance(gem_cmd, list)

    req = AIDesignRequest(
        profile=InvestorProfile(
            goal="RETIREMENT",
            account_type="PENSION",
            market_preference="KR_ONLY",
            risk_tolerance="MODERATE",
            max_drawdown_limit=15,
            base_currency="KRW",
        ),
        provider="rule",
        gemini_model="gemini-3-pro",
        claude_model="opus",
    )
    resp = client.post("/api/ai/design", json=req.model_dump())
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["proposals"]) == 3
    for prop in body["proposals"]:
        assert abs(sum(a["weight"] for a in prop["allocations"]) - 100.0) < 0.05
        # Pension account must only recommend KR-listed ETFs
        assert all(a["market"] == "KR" for a in prop["allocations"])
        assert prop["metrics"] is not None


def test_portfolio_crud_and_exports(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "test.db")
    client = TestClient(app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50000))
    _seed_synthetic_market(client)

    presets = client.get("/api/presets").json()
    assert len(presets) >= 5

    saved = client.post(
        "/api/portfolios",
        json={
            "name": "테스트 포트폴리오",
            "description": "단위 테스트용",
            "base_currency": "KRW",
            "benchmark": "360750",
            "rebalance_freq": "QUARTERLY",
            "allocations": [{"ticker": "360750", "weight": 70}, {"ticker": "305080", "weight": 30}],
        },
    )
    assert saved.status_code == 200
    pf = saved.json()
    assert pf["id"] > 0

    md_resp = client.post("/api/export/markdown", json={"portfolio": pf})
    assert md_resp.status_code == 200
    assert "테스트 포트폴리오" in md_resp.text


def test_monte_carlo_future_simulation(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "test.db")
    client = TestClient(app)
    _seed_synthetic_market(client)

    sim_resp = client.post(
        "/api/simulate",
        json={
            "allocations": [{"ticker": "360750", "weight": 60}, {"ticker": "305080", "weight": 40}],
            "horizon_years": 10,
            "lookback_years": 3,
            "initial_capital": 20_000_000,
            "monthly_contribution": 1_000_000,
            "annual_contribution_growth_pct": 3.0,
            "inflation_pct": 2.5,
            "goal_amount": 200_000_000,
            "base_currency": "KRW",
            "num_paths": 500,
        },
    )
    assert sim_resp.status_code == 200
    body = sim_resp.json()
    s = body["summary"]
    assert s["horizon_years"] == 10
    assert s["final_p10"] <= s["final_p50"] <= s["final_p90"]
    assert s["real_final_p50"] < s["final_p50"]
    assert len(body["yearly_projections"]) == 11
    assert 0.0 <= s["goal_achievement_prob_pct"] <= 100.0

    # basis: the numbers the result was derived from
    b = body["basis"]
    assert b["expected_annual_return_pct"] == s["expected_annual_return_pct"]
    assert b["volatility_pct"] == s["expected_volatility_pct"]
    # synthetic prices end in early 2024, so "last 3 years" leaves only a sliver of data: it must be disclosed
    assert b["lookback_years_requested"] == 3 and 0 < b["data_years"] < 1
    # expected return sits between the history and the equilibrium it is shrunk toward
    lo, hi = sorted([b["hist_cagr_pct"], b["equilibrium_return_pct"]])
    assert lo - 0.01 <= b["expected_annual_return_pct"] <= hi + 0.01
    assert b["hist_max_drawdown_pct"] >= 0 and b["hist_worst_12m_pct"] is None  # under a year of data
    scen = {sc["key"]: sc for sc in b["scenarios"]}
    assert scen["BASE"]["final_p50"] == s["final_p50"]
    assert scen["BASE"]["goal_achievement_prob_pct"] == s["goal_achievement_prob_pct"]
    assert scen["LOWER"]["final_p50"] < scen["BASE"]["final_p50"]
    assert scen["LOWER"]["goal_achievement_prob_pct"] <= scen["BASE"]["goal_achievement_prob_pct"]
    assert any("데이터가" in c for c in b["cautions"])  # only ~3 years of data


def test_portfolio_discovery_search_and_recommendation(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "test.db")
    client = TestClient(app)

    # 1. IRP account recommendation: top pick must be IRP-compatible (KR-listed + >=30% safe bond/cash)
    irp_resp = client.post(
        "/api/portfolios/discover",
        json={
            "account_filter": "IRP",
            "profile": {
                "goal": "RETIREMENT",
                "account_type": "IRP",
                "risk_tolerance": "MODERATE",
                "max_drawdown_limit": 18,
            },
        },
    )
    assert irp_resp.status_code == 200
    irp_data = irp_resp.json()
    assert irp_data["total_count"] >= 2
    assert all("IRP" in item["compatible_accounts"] for item in irp_data["results"])
    assert "IRP" in irp_data["top_recommendations"][0]["compatible_accounts"]

    # 2. Keyword search by guru or ticker ("워런 버핏" / "SCHD")
    buffett_resp = client.post("/api/portfolios/discover", json={"query": "워런 버핏"})
    assert buffett_resp.status_code == 200
    assert buffett_resp.json()["total_count"] == 1
    assert "90/10" in buffett_resp.json()["results"][0]["name"]

    schd_resp = client.post("/api/portfolios/discover", json={"query": "SCHD"})
    assert schd_resp.status_code == 200
    assert schd_resp.json()["total_count"] >= 2


def test_preset_evidence_stress_and_proxy_extension(tmp_path: Path) -> None:
    from portfoliolab.evidence import (
        STRESS_WINDOWS,
        PresetEvidenceService,
        build_preset_evidence,
        splice_proxy,
        stress_results,
    )

    # splice: proxy history is scaled to meet the real series on its first day
    real = pd.Series([200.0, 210.0], index=pd.to_datetime(["2020-01-03", "2020-01-06"]))
    proxy = pd.Series([50.0, 75.0, 100.0], index=pd.to_datetime(["2020-01-01", "2020-01-02", "2020-01-03"]))
    spliced = splice_proxy(real, proxy)
    assert spliced.tolist() == [100.0, 150.0, 200.0, 210.0]

    # stress: a 20% fall inside the COVID window, recovered about two months after the trough
    dates = pd.bdate_range("2019-06-03", "2020-12-31")
    twr = np.ones(len(dates))
    s = pd.Series(twr, index=dates)
    s[(s.index >= "2020-03-02") & (s.index <= "2020-05-22")] = 0.8
    s[s.index >= "2020-05-25"] = 1.05
    results = {r.key: r for r in stress_results(dates, s.to_numpy(), None)}
    assert len(results) == len(STRESS_WINDOWS)
    assert results["COVID2020"].covered and results["COVID2020"].portfolio_drawdown_pct == -20.0
    assert results["COVID2020"].recovered and 2.0 <= (results["COVID2020"].recovery_months or 0) <= 3.0
    assert results["2018Q4"].covered is False

    # extension: a short-lived KR ETF (360750) is back-filled from SPY in KRW and the proxy is disclosed
    app = create_app(db_path=tmp_path / "test.db")
    client = TestClient(app)
    _seed_synthetic_market(client)
    storage = app.state.storage
    with storage._connect() as conn:
        conn.execute("DELETE FROM price_cache WHERE ticker = '360750' AND trade_date < '2023-01-02'")
    preset = {
        "key": "t",
        "name": "t",
        "base_currency": "KRW",
        "benchmark": "SPY",
        "rebalance_freq": "QUARTERLY",
        "expected_mdd_hint": 10.0,
        "allocations": [{"ticker": "360750", "weight": 60.0}, {"ticker": "IEF", "weight": 40.0}],
    }
    ev = build_preset_evidence(app.state.market, preset, -1)
    assert ev.error is None and ev.measured and ev.measured.start_date >= "2023-01-02"
    assert ev.limiting_ticker == "360750"
    assert ev.extended and ev.extended.start_date < "2021-02-01"
    assert [p.proxy for p in ev.proxies] == ["SPY"]

    # service: first call starts background work, later calls serve the cached result
    svc = PresetEvidenceService(app.state.market)
    svc.compute_all = lambda: [ev]  # type: ignore[method-assign]
    first = svc.get()
    assert first.status == "computing"
    svc._thread.join(timeout=5)  # type: ignore[union-attr]
    second = svc.get()
    assert second.status == "ready" and second.items[0].key == "t"


def test_drawdown_path_holding_periods_and_measured_matching(tmp_path: Path) -> None:
    from portfoliolab.discovery import PortfolioDiscoveryService
    from portfoliolab.evidence import PresetEvidenceService, holding_period_stats, max_drawdown_path
    from portfoliolab.models import DiscoverRequest, EvidenceRun, PresetEvidence

    # worst drawdown: peak on day 2, trough on day 3, peak regained on day 5
    dates = pd.bdate_range("2024-01-01", periods=6)
    peak, trough, rec, months = max_drawdown_path(dates, np.array([1.0, 1.1, 1.2, 0.9, 1.1, 1.25]))
    assert (peak, trough, rec) == ("2024-01-03", "2024-01-04", "2024-01-08")
    assert months is not None and months < 1

    # holding periods: steady growth never loses over 1 year; too little history skips longer horizons
    twr = np.cumprod(np.full(252 * 3, 1.0003))
    stats = {s.years: s for s in holding_period_stats(twr)}
    assert set(stats) == {1}
    assert stats[1].loss_probability_pct == 0.0 and stats[1].samples == 252 * 2
    falling = np.cumprod(np.full(252 * 3, 0.9997))
    assert holding_period_stats(falling)[0].loss_probability_pct == 100.0

    # matching: long history uses the backtested MDD; short history never scores below the estimate
    def run(mdd: float, years: float) -> EvidenceRun:
        return EvidenceRun(
            data_kind="EXTENDED", start_date="2014-01-01", end_date="2026-01-01", years=years, cagr_pct=7.0,
            max_drawdown_pct=mdd, max_drawdown_date="2020-03-23", volatility_pct=10.0, sharpe_ratio=0.5,
        )

    svc = PresetEvidenceService(market=None)  # type: ignore[arg-type]
    svc._items = [
        PresetEvidence(key="all-weather-us", preset_id=-7, name="a", base_currency="USD", expected_mdd_hint_pct=12.0, extended=run(23.7, 15.0)),
        PresetEvidence(key="kr-k-allweather", preset_id=-4, name="b", base_currency="KRW", expected_mdd_hint_pct=10.0, measured=run(4.0, 3.5)),
    ]
    lookup = svc.matching_mdd()
    assert lookup["all-weather-us"][0] == 23.7
    assert lookup["kr-k-allweather"][:2] == (10.0, "ESTIMATE")

    discovery = PortfolioDiscoveryService(mdd_lookup=svc.matching_mdd)
    req = DiscoverRequest(profile=InvestorProfile(max_drawdown_limit=15.0, risk_tolerance="CONSERVATIVE"))
    items = {i.key: i for i in discovery.discover(req).results}
    aw = items["preset:all-weather-us"]
    assert aw.mdd_pct == 23.7 and aw.mdd_source == "EXTENDED" and aw.expected_mdd_hint_pct == 12.0
    assert not any("허용 낙폭" in r for r in aw.match_reasons)
    assert items["preset:permanent-4x25"].mdd_source == "ESTIMATE"


def test_kr_dividend_adjustment_only_for_price_only_series() -> None:
    from portfoliolab.market import add_kr_dividends

    idx = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"])
    yahoo_raw = pd.Series([100.0, 100.0, 100.0], index=idx)
    factor = pd.Series([0.95, 0.95, 1.0], index=idx)  # a 5% dividend went ex on 2024-01-04

    # stock: Naver shows the unadjusted price -> scaled by the dividend factor, latest price unchanged
    stock = add_kr_dividends({"2024-01-02": 100.0, "2024-01-03": 100.0, "2024-01-04": 100.0}, (yahoo_raw, factor))
    assert stock == {"2024-01-02": 95.0, "2024-01-03": 95.0, "2024-01-04": 100.0}

    # ETF: Naver already reinvests distributions (matches Adj Close) -> left alone
    etf = {"2024-01-02": 95.0, "2024-01-03": 95.0, "2024-01-04": 100.0}
    assert add_kr_dividends(etf, (yahoo_raw, factor)) == etf
    assert add_kr_dividends(etf, None) == etf


def test_max_return_risk_tolerance_across_discover_ai_and_optimizer(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "test.db")
    client = TestClient(app)
    _seed_synthetic_market(client)
    storage = app.state.storage
    dates = pd.date_range("2021-01-04", periods=800, freq="B")
    storage.save_cached_prices(
        "381180",
        {dt.strftime("%Y-%m-%d"): round(10000.0 * (1.0008**i), 2) for i, dt in enumerate(dates)},
    )
    storage.save_cached_prices(
        "NVDA",
        {dt.strftime("%Y-%m-%d"): round(20.0 * (1.001**i), 2) for i, dt in enumerate(dates)},
    )
    storage.save_cached_prices(
        "MSFT",
        {dt.strftime("%Y-%m-%d"): round(220.0 * (1.0006**i), 2) for i, dt in enumerate(dates)},
    )
    storage.save_cached_prices(
        "GOOGL",
        {dt.strftime("%Y-%m-%d"): round(100.0 * (1.0006**i), 2) for i, dt in enumerate(dates)},
    )
    storage.save_cached_prices(
        "AMZN",
        {dt.strftime("%Y-%m-%d"): round(130.0 * (1.0005**i), 2) for i, dt in enumerate(dates)},
    )

    # 1. Discovery filter & recommendation for MAX_RETURN (no overlapping ETF soup)
    disc = client.post(
        "/api/portfolios/discover",
        json={
            "risk_filter": "MAX_RETURN",
            "profile": {
                "goal": "GROWTH",
                "risk_tolerance": "MAX_RETURN",
                "max_drawdown_limit": 42,
                "account_type": "PENSION",
                "market_preference": "KR_ONLY",
            },
        },
    )
    assert disc.status_code == 200
    disc_body = disc.json()
    assert disc_body["total_count"] == 4
    top_pick = disc_body["top_recommendations"][0]
    assert top_pick["risk_level"] == "MAX_RETURN"
    # Single-ETF all-in: 1 ETF at 100% without redundant multi-ETF splitting
    assert len(top_pick["allocations"]) == 1
    assert top_pick["allocations"][0]["weight"] == 100.0

    # 2. AI rule-based design for MAX_RETURN: single-ETF 100% or pure direct stocks (no QQQ+NVDA overlap)
    storage.save_cached_prices(
        "000660",
        {dt.strftime("%Y-%m-%d"): round(120000.0 * (1.0007**i), 2) for i, dt in enumerate(dates)},
    )
    storage.save_cached_prices(
        "005930",
        {dt.strftime("%Y-%m-%d"): round(65000.0 * (1.0004**i), 2) for i, dt in enumerate(dates)},
    )
    storage.save_cached_prices(
        "005380",
        {dt.strftime("%Y-%m-%d"): round(200000.0 * (1.0005**i), 2) for i, dt in enumerate(dates)},
    )
    ai_kr = client.post(
        "/api/ai/design",
        json={
            "profile": {
                "goal": "GROWTH",
                "risk_tolerance": "MAX_RETURN",
                "max_drawdown_limit": 40,
                "account_type": "ISA",
                "market_preference": "KR_ONLY",
            },
            "provider": "rule",
        },
    )
    assert ai_kr.status_code == 200
    kr_props = ai_kr.json()["proposals"]
    assert len(kr_props[0]["allocations"]) == 1 and kr_props[0]["allocations"][0]["weight"] == 100.0
    assert {a["ticker"] for a in kr_props[2]["allocations"]} == {"000660", "005930", "005380"}

    ai_us = client.post(
        "/api/ai/design",
        json={
            "profile": {
                "goal": "GROWTH",
                "risk_tolerance": "MAX_RETURN",
                "max_drawdown_limit": 45,
                "account_type": "GENERAL",
                "market_preference": "US_ONLY",
            },
            "provider": "rule",
        },
    )
    assert ai_us.status_code == 200
    us_props = ai_us.json()["proposals"]
    # Proposal 1: pure individual stocks (no QQQ mixed in); Proposal 2: QQQ 100% single ETF
    assert "QQQ" not in {a["ticker"] for a in us_props[0]["allocations"]}
    assert len(us_props[1]["allocations"]) == 1 and us_props[1]["allocations"][0]["ticker"] == "QQQ"

    # 3. MAX_RETURN weight optimizer tilts toward highest-drift asset
    opt_resp = client.post(
        "/api/optimize",
        json={
            "allocations": [
                {"ticker": "NVDA", "weight": 33.3},
                {"ticker": "IEF", "weight": 33.3},
                {"ticker": "SGOV", "weight": 33.4},
            ],
            "method": "MAX_RETURN",
            "lookback_years": 3,
            "base_currency": "USD",
        },
    )
    assert opt_resp.status_code == 200
    opt_weights = {a["ticker"]: a["weight"] for a in opt_resp.json()}
    assert opt_weights["NVDA"] > opt_weights["IEF"]
    assert opt_weights["NVDA"] > opt_weights["SGOV"]


def test_html_and_markdown_plan_export_with_basis(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "test.db")
    client = TestClient(app)
    _seed_synthetic_market(client)

    allocs = [{"ticker": "360750", "weight": 60, "rationale": "<script>alert(1)</script>"}, {"ticker": "305080", "weight": 40}]
    portfolio = {
        "name": "가족 <노후> 계획",
        "description": "A & B",
        "base_currency": "KRW",
        "benchmark": "360750",
        "rebalance_freq": "QUARTERLY",
        "allocations": allocs,
    }
    backtest = client.post(
        "/api/backtest",
        json={"allocations": allocs, "start_date": "2021-02-01", "end_date": "2024-01-25", "benchmark": "360750"},
    ).json()
    sim = client.post(
        "/api/simulate",
        json={"allocations": allocs, "horizon_years": 5, "lookback_years": 3, "goal_amount": 100_000_000, "num_paths": 200},
    ).json()
    payload = {"portfolio": portfolio, "backtest": backtest, "simulation": sim}

    html = client.post("/api/export/html", json=payload)
    assert html.status_code == 200 and html.headers["content-type"].startswith("text/html")
    doc = html.text
    assert doc.startswith("<!DOCTYPE html>") and "@page" in doc
    # user text is escaped, never executed
    assert "<script>alert(1)</script>" not in doc and "&lt;script&gt;" in doc
    assert "가족 &lt;노후&gt; 계획" in doc and "A &amp; B" in doc
    # every section and the simulation basis are there, with inline charts
    # sections are numbered by what is included (no rebalance here -> simulation is 3)
    for heading in ("1. 목표 자산배분", "2. 과거 성과 백테스트", "3. 미래 예상 시뮬레이션", "판단 근거", "가정이 달라지면", "모델의 한계"):
        assert heading in doc
    assert "TIGER 미국S&amp;P500" in doc  # bare tickers are enriched from the catalog
    assert doc.count("<svg") == 2
    assert f"{sim['basis']['expected_annual_return_pct']:.2f}%" in doc

    md = client.post("/api/export/markdown", json=payload).text
    assert "### 판단 근거" in md and "기대수익률이 2%p 낮다면" in md

    # portfolio only: no empty sections, no charts
    bare = client.post("/api/export/html", json={"portfolio": portfolio}).text
    assert "1. 목표 자산배분" in bare and "2. 과거 성과" not in bare and "<svg" not in bare


def test_suitability_is_derived_from_measured_evidence() -> None:
    from portfoliolab.catalog import enrich_allocation
    from portfoliolab.models import AllocationItem, EvidenceRun, HoldingPeriodStat, PresetEvidence
    from portfoliolab.suitability import assess

    def run(mdd: float, cagr: float, one_year_loss: float, recovery: float | None) -> EvidenceRun:
        return EvidenceRun(
            data_kind="MEASURED", start_date="2011-12-19", end_date="2026-12-18", years=15.0,
            cagr_pct=cagr, max_drawdown_pct=mdd, max_drawdown_date="2022-12-28",
            max_drawdown_peak_date="2021-12-01", max_drawdown_recovery_date="2024-01-02" if recovery else None,
            max_drawdown_recovery_months=recovery, volatility_pct=20, sharpe_ratio=0.8,
            benchmark_ticker="SPY", benchmark_cagr_pct=14.6, benchmark_max_drawdown_pct=33.7,
            holding_periods=[
                HoldingPeriodStat(years=1, samples=3000, loss_probability_pct=one_year_loss, worst_return_pct=-30, median_annual_return_pct=15),
                HoldingPeriodStat(years=3, samples=2500, loss_probability_pct=0, worst_return_pct=5, median_annual_return_pct=15),
                HoldingPeriodStat(years=5, samples=2000, loss_probability_pct=0, worst_return_pct=20, median_annual_return_pct=15),
            ],
        )

    # concentrated, volatile, US-listed stocks with a huge past return
    stocks = [enrich_allocation(AllocationItem(ticker=t, weight=25)) for t in ("NVDA", "MSFT", "AAPL", "AVGO")]
    ev = PresetEvidence(key="x", preset_id=1, name="x", base_currency="USD", expected_mdd_hint_pct=40, measured=run(48.8, 34.9, 11, 9))
    s = assess({}, stocks, ev)
    assert s is not None
    fits, nots = " ".join(p.text for p in s.fits), " ".join(p.text for p in s.not_fits)
    assert "5년 이상" in fits  # 3y was loss-free, but a -49% drawdown asks for a longer horizon
    assert "$5,120까지" in nots and "1~2년 안에" in nots and "연 35%" in nots and "개별 기업" in nots
    assert len(s.not_fits) == 5  # capped, most important first
    assert all(p.why for p in s.fits + s.not_fits)  # every claim cites its number

    # calm KR-listed mix: tax accounts fit, short money and index-chasers don't
    calm = [enrich_allocation(AllocationItem(ticker=t, weight=w)) for t, w in (("360750", 40), ("305080", 30), ("411060", 30))]
    ev2 = PresetEvidence(key="y", preset_id=2, name="y", base_currency="KRW", expected_mdd_hint_pct=10, measured=run(10.5, 8.0, 0, 30))
    s2 = assess({}, calm, ev2)
    fits2, nots2 = " ".join(p.text for p in s2.fits), " ".join(p.text for p in s2.not_fits)
    assert "변동이 작은" in fits2 and "연금저축·ISA·IRP" in fits2 and "지수보다 덜 떨어지는" in fits2
    assert "지수(SPY)만큼" in nots2 and "손실 구간이 길어지면" in nots2  # 30-month recovery
    assert "1~2년 안에" not in nots2  # no 1-year losses in this history


def test_yahoo_rate_limit_is_retried_but_other_errors_are_not(monkeypatch) -> None:
    import pytest
    from yfinance.exceptions import YFRateLimitError

    from portfoliolab import market

    monkeypatch.setattr(market, "YAHOO_RETRY_DELAYS_S", (0.0, 0.0))
    calls = {"n": 0}

    def throttled_twice() -> str:
        calls["n"] += 1
        if calls["n"] < 3:
            raise YFRateLimitError()
        return "ok"

    assert market._with_rate_limit_retry("QQQ", throttled_twice) == "ok" and calls["n"] == 3

    def bad_ticker() -> str:
        calls["n"] += 1
        raise ValueError("no data")

    calls["n"] = 0
    with pytest.raises(ValueError):
        market._with_rate_limit_retry("ZZZZ", bad_ticker)
    assert calls["n"] == 1


def test_visitor_pc_cli_bridge_script_prompt_parse_and_relay(tmp_path: Path, monkeypatch) -> None:
    import asyncio
    import json
    import threading
    import urllib.error
    import urllib.request
    from http.server import ThreadingHTTPServer

    import pytest

    from portfoliolab import client_bridge

    app = create_app(db_path=tmp_path / "test.db")
    client = TestClient(app)
    _seed_synthetic_market(client)

    # 1. Zero-install /bridge.py endpoint embeds forwarded server URL safely and compiles cleanly
    bridge_res = client.get(
        "/bridge.py",
        headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "portfoliolab-4scq.onrender.com"},
    )
    assert bridge_res.status_code == 200
    assert 'DEFAULT_SERVER_URL = "https://portfoliolab-4scq.onrender.com"' in bridge_res.text
    compile(bridge_res.text, "portfoliolab_bridge.py", "exec")

    # Malicious Host header must never inject Python code
    bad_host_res = client.get(
        "/bridge.py",
        headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": 'evil.com"; import os; #'},
    )
    assert bad_host_res.status_code == 200
    assert "import os; #" not in bad_host_res.text
    compile(bad_host_res.text, "portfoliolab_bridge_safe.py", "exec")

    # 2. Prompt & copy-paste terminal commands + raw CLI JSON parsing & backtest validation
    req_payload = {
        "profile": {
            "goal": "BALANCED",
            "account_type": "PENSION",
            "market_preference": "KR_ONLY",
            "risk_tolerance": "MODERATE",
            "max_drawdown_limit": 15,
            "base_currency": "KRW",
        },
        "provider": "gemini",
        "gemini_model": "gemini-3-flash",
        "claude_model": "sonnet",
    }
    prm_res = client.post("/api/ai/prompt", json=req_payload)
    assert prm_res.status_code == 200
    prm_body = prm_res.json()
    assert "PORTFOLIOLAB_EOF" in prm_body["bash_gemini_cmd"]
    assert "gemini -m gemini-3-flash" in prm_body["bash_gemini_cmd"]
    assert "@'" in prm_body["ps_claude_cmd"]

    sample_cli_stdout = """터미널 로그 안내...
```json
{
  "advisor_commentary": "접속자 본인 PC CLI로 생성한 연금저축 자산배분입니다.",
  "follow_up_questions": ["배당 비중을 더 늘릴까요?"],
  "proposals": [
    {
      "title": "내 PC CLI 연금 밸런스",
      "style_tag": "균형 성장형",
      "summary": "S&P500과 미국채 10년물로 균형을 맞춥니다.",
      "rebalance_freq": "QUARTERLY",
      "benchmark": "360750",
      "allocations": [
        {"ticker": "360750", "name": "TIGER 미국S&P500", "weight": 60, "rationale": "성장 코어"},
        {"ticker": "305080", "name": "TIGER 미국채10년선물", "weight": 40, "rationale": "안전 쿠션"}
      ],
      "key_risks": ["환율 변동성"]
    }
  ]
}
```"""
    parsed_res = client.post(
        "/api/ai/parse",
        json={
            "profile": req_payload["profile"],
            "raw_output": sample_cli_stdout,
            "provider_used": "내 PC Gemini CLI (터미널 붙여넣기)",
        },
    )
    assert parsed_res.status_code == 200
    parsed_body = parsed_res.json()
    assert parsed_body["provider_used"] == "내 PC Gemini CLI (터미널 붙여넣기)"
    assert len(parsed_body["proposals"]) == 1
    assert parsed_body["proposals"][0]["metrics"] is not None

    bad_parse = client.post(
        "/api/ai/parse",
        json={"profile": req_payload["profile"], "raw_output": "not json at all"},
    )
    assert bad_parse.status_code == 400

    # 3. Server pairing relay: register -> status -> dispatch via /api/ai/design -> worker poll & result
    reg_res = client.post(
        "/api/cli-bridge/register",
        json={
            "platform": "macOS",
            "hostname": "visitor-mac",
            "ai_providers": {
                "gemini": {"available": True, "command": "/usr/local/bin/gemini"},
                "claude": {"available": False, "command": ""},
            },
        },
    )
    assert reg_res.status_code == 200
    code = reg_res.json()["pairing_code"]
    secret = reg_res.json()["bridge_secret"]

    st_res = client.get(f"/api/cli-bridge/status/{code}")
    assert st_res.status_code == 200 and st_res.json()["online"] is True

    # Unauthorized poll must return 401
    unauth = client.get(f"/api/cli-bridge/poll?code={code}&timeout=0.05", headers={"X-Bridge-Secret": "wrong"})
    assert unauth.status_code == 401

    hub = app.state.bridge_hub

    async def _simulate_paired_roundtrip() -> None:
        async def _fake_pc_worker() -> None:
            job = await hub.poll_job(code=code, secret=secret, timeout=5.0)
            assert job is not None and job["provider"] == "gemini"
            hub.submit_result(
                code=code,
                secret=secret,
                job_id=job["job_id"],
                result={
                    "ok": True,
                    "provider_used": "내 PC Gemini CLI (gemini-3-flash)",
                    "raw_output": sample_cli_stdout,
                    "error": "",
                },
            )

        worker_task = asyncio.create_task(_fake_pc_worker())
        dispatched = await hub.dispatch_job(
            code=code,
            provider="gemini",
            prompt="test prompt",
            gemini_model="gemini-3-flash",
            claude_model="sonnet",
            timeout=5.0,
        )
        await worker_task
        assert dispatched["ok"] is True
        assert dispatched["provider_used"] == "내 PC Gemini CLI (gemini-3-flash)"

    asyncio.run(_simulate_paired_roundtrip())

    # End-to-end HTTP /api/ai/design using background worker thread on TestClient
    def _bg_bridge_responder() -> None:
        poll_r = client.get(
            f"/api/cli-bridge/poll?code={code}&timeout=5.0",
            headers={"X-Bridge-Secret": secret},
        )
        job = poll_r.json()["job"]
        assert job is not None
        client.post(
            "/api/cli-bridge/result",
            headers={"X-Bridge-Secret": secret},
            json={
                "code": code,
                "job_id": job["job_id"],
                "ok": True,
                "provider_used": "내 PC Gemini CLI (페어링)",
                "raw_output": sample_cli_stdout,
            },
        )

    worker = threading.Thread(target=_bg_bridge_responder, daemon=True)
    worker.start()
    design_res = client.post(
        "/api/ai/design",
        json={
            **req_payload,
            "execution_target": "client_bridge",
            "bridge_code": code,
        },
        headers={"X-Bridge-Token": hub.issue_token(code)},
    )
    worker.join(timeout=5.0)
    assert design_res.status_code == 200
    assert design_res.json()["provider_used"] == "내 PC Gemini CLI (페어링)"
    assert design_res.json()["proposals"][0]["metrics"] is not None

    # 4. Localhost 127.0.0.1 HTTP bridge server (PNA CORS + Origin allowlist + /invoke)
    monkeypatch.setattr(
        client_bridge,
        "invoke_local_cli",
        lambda **kwargs: {
            "ok": True,
            "provider_used": "내 PC Claude CLI (sonnet)",
            "raw_output": sample_cli_stdout,
        },
    )
    b_state = client_bridge.BridgeState(
        server_url="https://demo.onrender.com",
        allowed_origins={"https://demo.onrender.com"},
        allow_any_origin=False,
    )
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), client_bridge.make_http_handler(b_state))
    port = httpd.server_address[1]
    srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    srv_thread.start()
    try:
        # Allowed origin preflight includes Access-Control-Allow-Private-Network: true
        opt_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/invoke",
            method="OPTIONS",
            headers={"Origin": "https://demo.onrender.com"},
        )
        with urllib.request.urlopen(opt_req, timeout=5.0) as opt_resp:
            assert opt_resp.status == 204
            assert opt_resp.headers.get("Access-Control-Allow-Private-Network") == "true"

        # Disallowed external origin is rejected with 403
        evil_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/health",
            method="GET",
            headers={"Origin": "https://attacker.example.com"},
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(evil_req, timeout=5.0)
        assert exc_info.value.code == 403

        # Allowed origin /invoke returns visitor PC CLI output
        inv_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/invoke",
            data=json.dumps({"provider": "claude", "prompt": "hello"}).encode("utf-8"),
            method="POST",
            headers={"Origin": "https://demo.onrender.com", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(inv_req, timeout=5.0) as inv_resp:
            inv_data = json.loads(inv_resp.read().decode("utf-8"))
            assert inv_data["ok"] is True
            assert inv_data["provider_used"] == "내 PC Claude CLI (sonnet)"
    finally:
        httpd.shutdown()


def test_multi_model_future_simulations_and_fire_retirement(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "test.db")
    client = TestClient(app)
    _seed_synthetic_market(client)

    # Truncate 360750 to a short recent history so BOOTSTRAP exercises SPY proxy extension
    storage = app.state.storage
    with storage._connect() as conn:
        conn.execute("DELETE FROM price_cache WHERE ticker = '360750' AND trade_date < '2023-06-01'")

    sim_resp = client.post(
        "/api/simulate",
        json={
            "allocations": [{"ticker": "360750", "weight": 80}, {"ticker": "305080", "weight": 20}],
            "horizon_years": 10,
            "lookback_years": 5,
            "initial_capital": 50_000_000,
            "monthly_contribution": 1_000_000,
            "annual_contribution_growth_pct": 2.0,
            "inflation_pct": 2.5,
            "goal_amount": 300_000_000,
            "base_currency": "KRW",
            "num_paths": 400,
            "primary_model": "REGIME_FAT_TAIL",
            "retirement_years": 20,
            "monthly_withdrawal": 2_000_000,
            "withdrawal_inflation_adjusted": True,
        },
    )
    assert sim_resp.status_code == 200
    body = sim_resp.json()

    assert body["primary_model"] == "REGIME_FAT_TAIL"
    comps = {m["key"]: m for m in body["model_comparisons"]}
    assert set(comps.keys()) == {"GBM", "BOOTSTRAP", "REGIME_FAT_TAIL", "EARLY_CRASH"}

    for m in comps.values():
        ms = m["summary"]
        assert ms["final_p10"] <= ms["final_p50"] <= ms["final_p90"]
        assert len(m["yearly_projections"]) == 11
        assert m["p90_path_mdd_pct"] >= m["median_path_mdd_pct"] >= 0.0
        ret = m["retirement"]
        assert ret is not None
        assert ret["retirement_years"] == 20
        assert len(ret["yearly_projections"]) == 21
        assert 0.0 <= ret["survival_prob_pct"] <= 100.0
        assert ret["safe_monthly_withdrawal_90pct"] > 0.0

    # Primary model top-level fields match REGIME_FAT_TAIL selection
    assert body["summary"]["final_p50"] == comps["REGIME_FAT_TAIL"]["summary"]["final_p50"]
    assert body["retirement"]["survival_prob_pct"] == comps["REGIME_FAT_TAIL"]["retirement"]["survival_prob_pct"]

    # Proxy extension was used for short-lived 360750 in BOOTSTRAP
    assert "프록시 연장" in comps["BOOTSTRAP"]["data_note"]

    # Early crash stress imposes larger median path drawdown and lower P10 than smooth Gaussian GBM on equity-heavy mix
    assert comps["EARLY_CRASH"]["median_path_mdd_pct"] > comps["GBM"]["median_path_mdd_pct"]
    assert comps["EARLY_CRASH"]["summary"]["final_p10"] < comps["GBM"]["summary"]["final_p10"]

    # Excessive withdrawal causes depletion; tiny withdrawal survives
    ruin_resp = client.post(
        "/api/simulate",
        json={
            "allocations": [{"ticker": "SPY", "weight": 60}, {"ticker": "IEF", "weight": 40}],
            "horizon_years": 5,
            "lookback_years": 3,
            "initial_capital": 10_000_000,
            "monthly_contribution": 100_000,
            "goal_amount": 20_000_000,
            "base_currency": "KRW",
            "num_paths": 200,
            "retirement_years": 25,
            "monthly_withdrawal": 5_000_000,
        },
    )
    assert ruin_resp.status_code == 200
    ruin_ret = ruin_resp.json()["retirement"]
    assert ruin_ret["survival_prob_pct"] < 10.0
    assert ruin_ret["median_depletion_years"] is not None and ruin_ret["median_depletion_years"] <= 10

    # Exported Markdown & HTML include model comparison table and FIRE retirement section
    pf = {
        "name": "다중 시뮬레이션 검증",
        "description": "",
        "base_currency": "KRW",
        "benchmark": "360750",
        "rebalance_freq": "QUARTERLY",
        "allocations": [{"ticker": "360750", "weight": 80}, {"ticker": "305080", "weight": 20}],
    }
    md_text = client.post("/api/export/markdown", json={"portfolio": pf, "simulation": body}).text
    html_text = client.post("/api/export/html", json={"portfolio": pf, "simulation": body}).text
    assert "시뮬레이션 모델별 예측 비교" in md_text and "은퇴 인출(FIRE)" in md_text
    assert "시뮬레이션 모델별 결과 비교" in html_text and "은퇴 인출(FIRE)" in html_text


def test_saved_portfolios_export_and_import_modes(tmp_path: Path) -> None:
    import json

    app = create_app(db_path=tmp_path / "test.db")
    client = TestClient(app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50000))

    client.post(
        "/api/portfolios",
        json={
            "name": "연금 코어",
            "description": "초기 버전",
            "base_currency": "KRW",
            "benchmark": "360750",
            "rebalance_freq": "QUARTERLY",
            "allocations": [{"ticker": "360750", "weight": 60}, {"ticker": "305080", "weight": 40}],
        },
    )

    # 1. Export bundle
    exp = client.get("/api/portfolios/export")
    assert exp.status_code == 200
    bundle = exp.json()
    assert bundle["format"] == "portfoliolab-saved-portfolios"
    assert bundle["count"] == 1
    assert bundle["portfolios"][0]["id"] is None
    assert bundle["portfolios"][0]["name"] == "연금 코어"

    # 2. Merge import: updates matching '연금 코어' and adds new '미국 배당', normalizing weights & enriching tickers
    merge_payload = {
        "portfolios": [
            {
                "name": "연금 코어",
                "description": "업데이트된 70/30",
                "base_currency": "KRW",
                "allocations": [{"ticker": "360750", "weight": 70}, {"ticker": "305080", "weight": 30}],
            },
            {
                "name": "미국 배당",
                "base_currency": "USD",
                "allocations": [{"ticker": "SCHD", "weight": 30}, {"ticker": "IEF", "weight": 30}],
            },
        ]
    }
    imp_merge = client.post(
        "/api/portfolios/import",
        json={"raw_json": "\ufeff" + json.dumps(merge_payload, ensure_ascii=False), "mode": "merge"},
    )
    assert imp_merge.status_code == 200
    m_body = imp_merge.json()
    assert (m_body["added_count"], m_body["updated_count"], m_body["total_count"]) == (1, 1, 2)
    by_name = {p["name"]: p for p in m_body["portfolios"]}
    assert by_name["연금 코어"]["description"] == "업데이트된 70/30"
    # 30 + 30 was auto-normalized to 50% + 50%
    assert [a["weight"] for a in by_name["미국 배당"]["allocations"]] == [50.0, 50.0]

    # 3. Append mode with single object inside markdown fence
    single_fenced = '```json\n{"name": "연금 코어", "allocations": [{"ticker": "QQQ", "weight": 100}]}\n```'
    imp_append = client.post("/api/portfolios/import", json={"raw_json": single_fenced, "mode": "append"})
    assert imp_append.status_code == 200
    assert (imp_append.json()["added_count"], imp_append.json()["total_count"]) == (1, 3)

    # 4. Invalid JSON must fail with 400 and preserve existing saved portfolios
    bad_imp = client.post("/api/portfolios/import", json={"raw_json": '{"name": "빈 종목", "allocations": []}', "mode": "replace"})
    assert bad_imp.status_code == 400
    assert len(client.get("/api/portfolios").json()) == 3

    # 5. Replace mode wipes previous 3 and replaces cleanly
    replace_raw = json.dumps([{"name": "올웨더 단독", "allocations": [{"ticker": "SPY", "weight": 50}, {"ticker": "TLT", "weight": 50}]}])
    imp_rep = client.post("/api/portfolios/import", json={"raw_json": replace_raw, "mode": "replace"})
    assert imp_rep.status_code == 200
    assert imp_rep.json()["total_count"] == 1
    assert imp_rep.json()["portfolios"][0]["name"] == "올웨더 단독"


def test_force_refresh_bypasses_12h_cache_for_simulation_and_market_api(tmp_path: Path, monkeypatch) -> None:
    app = create_app(db_path=tmp_path / "test.db")
    client = TestClient(app)
    _seed_synthetic_market(client)

    fetched_symbols: list[str] = []

    def _fake_remote_fetch(norm_ticker: str) -> dict[str, float]:
        fetched_symbols.append(norm_ticker)
        if norm_ticker == FX_TICKER:
            return {"2024-01-26": 1425.0}
        return {"2024-01-26": 20000.0 if norm_ticker.isdigit() else 500.0}

    monkeypatch.setattr(app.state.market, "_fetch_remote_series", _fake_remote_fetch)

    # 1. Default run uses fresh (<12h) SQLite cache without remote fetch
    cached_sim = client.post(
        "/api/simulate",
        json={
            "allocations": [{"ticker": "360750", "weight": 60}, {"ticker": "305080", "weight": 40}],
            "horizon_years": 5,
            "lookback_years": 3,
            "num_paths": 150,
            "force_refresh": False,
        },
    )
    assert cached_sim.status_code == 200
    assert fetched_symbols == []

    # 2. force_refresh=True bypasses 12h cache, refreshes tickers + proxies + FX once each, and updates basis.data_end
    fresh_sim = client.post(
        "/api/simulate",
        json={
            "allocations": [{"ticker": "360750", "weight": 60}, {"ticker": "305080", "weight": 40}],
            "horizon_years": 5,
            "lookback_years": 3,
            "num_paths": 150,
            "force_refresh": True,
        },
    )
    assert fresh_sim.status_code == 200
    fresh_body = fresh_sim.json()
    assert set(fetched_symbols) == {"360750", "305080", "SPY", "IEF", FX_TICKER}
    # Each unique symbol was fetched only once (no duplicate remote calls)
    assert len(fetched_symbols) == 5
    assert fresh_body["fx_rate_used"] == 1425.0
    assert fresh_body["basis"]["data_end"] == "2024-01-26"

    # 3. Explicit POST /api/market/refresh endpoint also refreshes requested tickers + FX
    fetched_symbols.clear()
    ref_api = client.post("/api/market/refresh", json={"tickers": ["QQQ"], "include_proxies": False})
    assert ref_api.status_code == 200
    ref_body = ref_api.json()
    assert set(fetched_symbols) == {"QQQ", FX_TICKER}
    assert ref_body["fx_usdkrw"] == 1425.0
    assert ref_body["latest_dates"]["QQQ"] == "2024-01-26"


def test_toss_securities_local_bridge_dry_run_safety_and_relay(tmp_path: Path, monkeypatch) -> None:
    import json
    import threading
    import urllib.parse
    import urllib.request
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from portfoliolab import client_bridge

    # 1. Tick rounding & config template placeholder guard
    assert client_bridge.round_krx_tick_price(18523, is_etf=True) == 18520
    assert client_bridge.round_krx_tick_price(65030, is_etf=False) == 65000
    assert client_bridge.format_toss_limit_price(480.567, "US") == "480.57"

    cfg_path = tmp_path / "toss.json"
    monkeypatch.setenv("PORTFOLIOLAB_TOSS_CONFIG", str(cfg_path))
    monkeypatch.delenv("TOSS_CLIENT_ID", raising=False)
    monkeypatch.delenv("TOSS_CLIENT_SECRET", raising=False)

    client_bridge.init_toss_config_template(cfg_path)
    assert cfg_path.exists()
    assert client_bridge.get_toss_status()["configured"] is False

    # 2. Spin up a fake Toss Open API server to test OAuth2, sync, dry-run, live guard, SELL-first & halt-on-error
    submitted_live_orders: list[dict] = []
    canceled_order_ids: list[str] = []
    fail_sell_flag = {"enabled": False}

    class FakeTossApiHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            return

        def _json(self, code: int, body: dict) -> None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.headers.get("Authorization") != "Bearer fake-toss-token":
                self._json(401, {"message": "unauthorized"})
                return
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path == "/api/v1/accounts":
                self._json(
                    200,
                    {
                        "result": {
                            "accounts": [
                                {
                                    "accountSeq": 7,
                                    "accountNo": "1234567890",
                                    "accountType": "ISA_BROKERAGE",
                                    "accountName": "중개형 ISA",
                                }
                            ]
                        }
                    },
                )
                return
            if parsed.path == "/api/v1/holdings":
                assert self.headers.get("X-Tossinvest-Account") == "7"
                self._json(
                    200,
                    {
                        "result": {
                            "items": [
                                {
                                    "symbol": "A360750",
                                    "name": "TIGER 미국S&P500",
                                    "market": "KRX",
                                    "currency": "KRW",
                                    "quantity": "120",
                                    "averagePurchasePrice": "17500",
                                    "lastPrice": "18520",
                                },
                                {
                                    "symbol": "SCHD",
                                    "name": "Schwab US Dividend Equity ETF",
                                    "market": "US",
                                    "currency": "USD",
                                    "quantity": "15",
                                    "averagePurchasePrice": "78.50",
                                    "lastPrice": "82.10",
                                },
                            ]
                        }
                    },
                )
                return
            if parsed.path == "/api/v1/buying-power":
                qs = urllib.parse.parse_qs(parsed.query)
                cur = qs.get("currency", ["KRW"])[0]
                amt = 2_500_000 if cur == "KRW" else 420.50
                self._json(200, {"result": {"cashBuyingPower": amt}})
                return
            if parsed.path == "/api/v1/orders":
                self._json(
                    200,
                    {
                        "result": {
                            "items": [
                                {
                                    "orderId": "ORD-9001",
                                    "clientOrderId": "plab-test-1",
                                    "symbol": "360750",
                                    "name": "TIGER 미국S&P500",
                                    "side": "BUY",
                                    "orderType": "LIMIT",
                                    "status": "OPEN",
                                    "quantity": 10,
                                    "filledQuantity": 0,
                                    "price": 18520,
                                }
                            ]
                        }
                    },
                )
                return
            self._json(404, {"message": "not found"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length).decode("utf-8") if length > 0 else ""
            if self.path == "/oauth2/token":
                form = urllib.parse.parse_qs(raw_body)
                if form.get("client_id") == ["toss-demo-id"] and form.get("client_secret") == ["toss-demo-secret"]:
                    self._json(200, {"access_token": "fake-toss-token", "expires_in": 3600})
                else:
                    self._json(401, {"message": "bad credentials"})
                return
            if self.headers.get("Authorization") != "Bearer fake-toss-token":
                self._json(401, {"message": "unauthorized"})
                return
            if self.path == "/api/v1/orders":
                payload = json.loads(raw_body)
                if fail_sell_flag["enabled"] and payload.get("side") == "SELL":
                    self._json(400, {"message": "매도 가능 수량이 부족합니다."})
                    return
                submitted_live_orders.append(payload)
                self._json(200, {"result": {"orderId": f"LIVE-{len(submitted_live_orders)}"}})
                return
            if self.path.endswith("/cancel"):
                parts = self.path.split("/")
                canceled_order_ids.append(parts[-2])
                self._json(200, {"result": {"canceled": True}})
                return
            self._json(404, {"message": "not found"})

    fake_toss_srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeTossApiHandler)
    toss_port = fake_toss_srv.server_address[1]
    threading.Thread(target=fake_toss_srv.serve_forever, daemon=True).start()

    # Fast sleep during batch execution in tests
    monkeypatch.setattr(client_bridge.time, "sleep", lambda _s: None)

    try:
        cfg_path.write_text(
            json.dumps(
                {
                    "client_id": "toss-demo-id",
                    "client_secret": "toss-demo-secret",
                    "account_seq": 7,
                    "base_url": f"http://127.0.0.1:{toss_port}",
                }
            ),
            encoding="utf-8",
        )
        # Reset cached token fingerprint across tests
        client_bridge.TOSS_CLIENT = client_bridge.TossBrokerClient()

        app = create_app(db_path=tmp_path / "test.db")
        client = TestClient(app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50000))
        monkeypatch.setattr(client_bridge, "request_terminal_approval", lambda lines: True)

        # Status & Sync
        st = client.get("/api/toss/status").json()
        assert st["configured"] is True and "toss****id" in st["client_id_hint"]

        sync_res = client.post("/api/toss/sync", json={})
        assert sync_res.status_code == 200
        sync_body = sync_res.json()
        assert sync_body["selected_account_seq"] == 7
        assert sync_body["cash_krw"] == 2_500_000 and sync_body["cash_usd"] == 420.5
        assert [h["ticker"] for h in sync_body["holdings"]] == ["360750", "SCHD"]
        assert sync_body["holdings"][0]["account_type"] == "ISA"

        sample_orders = [
            # Intentionally pass BUY first and SELL second to verify SELL-first sorting!
            {
                "symbol": "305080",
                "name": "TIGER 미국채10년선물",
                "market": "KR",
                "currency": "KRW",
                "side": "BUY",
                "order_type": "LIMIT",
                "quantity": 10,
                "price": 11523,
                "is_etf": True,
            },
            {
                "symbol": "360750",
                "name": "TIGER 미국S&P500",
                "market": "KR",
                "currency": "KRW",
                "side": "SELL",
                "order_type": "LIMIT",
                "quantity": 5,
                "price": 18524,
                "is_etf": True,
            },
        ]

        # Dry-Run: sorts SELL first, rounds KRX ETF prices to 5 KRW tick, sends ZERO live orders
        dry_res = client.post(
            "/api/toss/orders/execute",
            json={"dry_run": True, "confirm_live": False, "orders": sample_orders},
        )
        assert dry_res.status_code == 200
        dry_body = dry_res.json()
        assert dry_body["dry_run"] is True
        assert submitted_live_orders == []
        assert [r["side"] for r in dry_body["results"]] == ["SELL", "BUY"]
        assert [r["price"] for r in dry_body["results"]] == ["18520", "11520"]
        assert "예수금 확인 통과" in dry_body["cash_check_note"]

        # Safety guard 1: Live order without confirm_live=True MUST fail with 400
        no_confirm = client.post(
            "/api/toss/orders/execute",
            json={"dry_run": False, "confirm_live": False, "orders": sample_orders},
        )
        assert no_confirm.status_code == 400
        assert submitted_live_orders == []

        # Safety guard 2: Exceeding max_total_krw MUST fail with 400
        over_cap = client.post(
            "/api/toss/orders/execute",
            json={
                "dry_run": True,
                "max_total_krw": 100_000,
                "orders": sample_orders,
            },
        )
        assert over_cap.status_code == 400

        # Safety guard 3: When SELL fails and halt_buy_on_sell_error=True, BUY order is automatically SKIPPED
        fail_sell_flag["enabled"] = True
        halted_live = client.post(
            "/api/toss/orders/execute",
            json={
                "dry_run": False,
                "confirm_live": True,
                "halt_buy_on_sell_error": True,
                "request_id": "halted-live-1",
                "orders": sample_orders,
            },
        )
        assert halted_live.status_code == 200
        halted_body = halted_live.json()
        assert halted_body["failed_count"] == 1 and halted_body["skipped_count"] == 1
        assert [r["status"] for r in halted_body["results"]] == ["FAILED", "SKIPPED"]
        assert submitted_live_orders == []

        # Normal Live Execution: SELL then BUY both submitted
        fail_sell_flag["enabled"] = False
        ok_live = client.post(
            "/api/toss/orders/execute",
            json={"dry_run": False, "confirm_live": True, "request_id": "normal-live-1", "orders": sample_orders},
        )
        assert ok_live.status_code == 200
        ok_body = ok_live.json()
        assert ok_body["ok"] is True and ok_body["submitted_count"] == 2
        assert [o["side"] for o in submitted_live_orders] == ["SELL", "BUY"]
        assert [o["price"] for o in submitted_live_orders] == ["18520", "11520"]

        # Open order listing & cancellation
        open_res = client.post("/api/toss/orders/list", json={"status_filter": "OPEN"})
        assert open_res.status_code == 200 and open_res.json()["orders"][0]["order_id"] == "ORD-9001"

        cancel_res = client.post("/api/toss/orders/cancel", json={"order_id": "ORD-9001"})
        assert cancel_res.status_code == 200 and canceled_order_ids == ["ORD-9001"]

        # 3. Remote server pairing relay for Toss actions (`bridge_code` -> `bridge_hub` -> local PC worker)
        reg = client.post(
            "/api/cli-bridge/register",
            json={"platform": "macOS", "hostname": "pc", "toss": client_bridge.get_toss_status()},
        ).json()
        b_code, b_sec = reg["pairing_code"], reg["bridge_secret"]

        def _toss_relay_worker() -> None:
            poll_r = client.get(
                f"/api/cli-bridge/poll?code={b_code}&timeout=5.0",
                headers={"X-Bridge-Secret": b_sec},
            )
            job = poll_r.json()["job"]
            assert job["action"] == "toss_sync"
            t_data = client_bridge.handle_toss_action(job["action"], job["payload"])
            client.post(
                "/api/cli-bridge/result",
                headers={"X-Bridge-Secret": b_sec},
                json={
                    "code": b_code,
                    "job_id": job["job_id"],
                    "ok": bool(t_data.get("ok")),
                    "provider_used": "내 PC 토스증권 Open API",
                    "data": t_data,
                },
            )

        t_worker = threading.Thread(target=_toss_relay_worker, daemon=True)
        t_worker.start()
        relayed_sync = client.post(
            "/api/toss/sync",
            json={"bridge_code": b_code},
            headers={"X-Bridge-Token": client.app.state.bridge_hub.issue_token(b_code)},
        )
        t_worker.join(timeout=5.0)
        assert relayed_sync.status_code == 200
        assert relayed_sync.json()["selected_account_seq"] == 7

        # 4. Localhost 127.0.0.1 HTTP bridge `/toss/sync` direct browser route
        b_state = client_bridge.BridgeState(
            server_url="https://demo.onrender.com",
            allowed_origins={"https://demo.onrender.com"},
            allow_any_origin=False,
        )
        local_httpd = ThreadingHTTPServer(("127.0.0.1", 0), client_bridge.make_http_handler(b_state))
        l_port = local_httpd.server_address[1]
        threading.Thread(target=local_httpd.serve_forever, daemon=True).start()
        try:
            direct_req = urllib.request.Request(
                f"http://127.0.0.1:{l_port}/toss/sync",
                data=b"{}",
                method="POST",
                headers={"Origin": "https://demo.onrender.com", "Content-Type": "application/json"},
            )
            with urllib.request.urlopen(direct_req, timeout=5.0) as resp:
                direct_body = json.loads(resp.read().decode("utf-8"))
                assert direct_body["ok"] is True and len(direct_body["holdings"]) == 2
        finally:
            local_httpd.shutdown()
    finally:
        fake_toss_srv.shutdown()
