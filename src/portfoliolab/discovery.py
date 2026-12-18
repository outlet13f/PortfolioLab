from __future__ import annotations

import re
from collections.abc import Callable

from portfoliolab.catalog import CATALOG_BY_TICKER, PRESET_PORTFOLIOS, enrich_allocation
from portfoliolab.models import (
    AccountType,
    AllocationItem,
    DiscoverPortfolioItem,
    DiscoverRequest,
    DiscoverResponse,
    HoldingItem,
    InvestorProfile,
    PortfolioRecord,
)
from portfoliolab.storage import Storage

EQUITY_CLASSES = {"US_EQUITY", "KR_EQUITY", "GLOBAL_EQUITY", "REIT"}
SAFE_BOND_CASH_CLASSES = {"BOND", "CASH_SHORT"}
INDIVIDUAL_KR_STOCKS = {"005930", "000660", "105560", "005380"}


def _analyze_allocations(
    allocs: list[AllocationItem],
) -> tuple[float, float, float, str, list[AccountType]]:
    total_w = sum(a.weight for a in allocs) or 100.0
    eq_w = 0.0
    safe_irp_w = 0.0
    est_div = 0.0
    markets: set[str] = set()
    has_individual_kr_stock = False

    for a in allocs:
        norm_w = (a.weight / total_w) * 100.0
        markets.add(a.market)
        if a.ticker in INDIVIDUAL_KR_STOCKS:
            has_individual_kr_stock = True
        if a.asset_class in EQUITY_CLASSES:
            eq_w += norm_w
        if a.asset_class in SAFE_BOND_CASH_CLASSES:
            safe_irp_w += norm_w
        cat = CATALOG_BY_TICKER.get(a.ticker.upper())
        if cat and cat.dividend_yield_est:
            est_div += (cat.dividend_yield_est * norm_w) / 100.0

    if markets == {"KR"}:
        m_focus = "KR"
    elif markets == {"US"}:
        m_focus = "US"
    else:
        m_focus = "MIXED"

    accounts: list[AccountType] = ["GENERAL"]
    if m_focus == "KR":
        accounts.append("ISA")
        if not has_individual_kr_stock:
            accounts.append("PENSION")
            if safe_irp_w >= 29.5:
                accounts.append("IRP")

    return round(eq_w, 1), round(safe_irp_w, 1), round(est_div, 2), m_focus, accounts


def _score_recommendation(
    item: DiscoverPortfolioItem,
    profile: InvestorProfile,
    holdings: list[HoldingItem],
) -> tuple[int, list[str]]:
    score = 52.0
    reasons: list[str] = []

    # 1. Account compatibility (strongest constraint)
    if profile.account_type in item.compatible_accounts:
        if profile.account_type == "IRP":
            score += 22
            reasons.append(f"퇴직연금 IRP 안전자산 규정 충족 ({item.safe_weight_pct:.0f}%)")
        elif profile.account_type in ("PENSION", "ISA"):
            score += 18
            reasons.append(f"{profile.account_type} 절세계좌 100% 매수 호환")
        else:
            score += 6
    else:
        score -= 35

    # 2. Market preference
    if profile.market_preference == "KR_ONLY":
        if item.market_focus == "KR":
            score += 12
            if "국내 상장 전용 선호 부합" not in reasons and profile.account_type == "GENERAL":
                reasons.append("국내 상장 종목 전용 구성")
        else:
            score -= 22
    elif profile.market_preference == "US_ONLY":
        if item.market_focus == "US":
            score += 12
            reasons.append("미국 직투 ETF 중심 구성")
        else:
            score -= 15
    else:
        score += 6

    # 3. Goal alignment
    if item.goal == profile.goal:
        score += 14
        goal_map = {
            "GROWTH": "장기 자본성장 목표 일치",
            "BALANCED": "균형 자산배분 목표 일치",
            "DIVIDEND": "배당 현금흐름 목표 일치",
            "RETIREMENT": "노후·연금 준비 목적 최적화",
        }
        reasons.append(goal_map[item.goal])
    elif (profile.goal == "RETIREMENT" and item.goal in ("BALANCED", "DIVIDEND")) or (
        profile.goal == "BALANCED" and item.goal == "RETIREMENT"
    ):
        score += 8

    # 4. Risk tolerance & MDD budget
    if item.risk_level == profile.risk_tolerance:
        score += 16 if profile.risk_tolerance == "MAX_RETURN" else 10
        risk_map = {
            "CONSERVATIVE": "안정형 위험성향 부합",
            "MODERATE": "중립·균형 위험성향 부합",
            "AGGRESSIVE": "적극 성장 성향 부합",
            "MAX_RETURN": "수익률 위주(초고수익) 성향 부합",
        }
        reasons.append(risk_map[item.risk_level])
    elif profile.risk_tolerance == "MAX_RETURN" and item.risk_level == "AGGRESSIVE":
        score -= 4
    elif profile.risk_tolerance == "AGGRESSIVE" and item.risk_level == "MAX_RETURN":
        score -= 4
    elif (
        (profile.risk_tolerance == "CONSERVATIVE" and item.risk_level in ("AGGRESSIVE", "MAX_RETURN"))
        or (profile.risk_tolerance in ("AGGRESSIVE", "MAX_RETURN") and item.risk_level == "CONSERVATIVE")
    ):
        score -= 20 if profile.risk_tolerance == "MAX_RETURN" or item.risk_level == "MAX_RETURN" else 14
    elif profile.risk_tolerance == "MAX_RETURN" and item.risk_level == "MODERATE":
        score -= 8

    if profile.risk_tolerance == "MAX_RETURN":
        if item.equity_weight_pct >= 95:
            score += 9
            reasons.append(f"고수익 성장자산 100% 집중 (주식 {item.equity_weight_pct:.0f}%)")
        elif item.equity_weight_pct >= 80:
            score += 3
            reasons.append(f"고수익 성장자산 중심 (주식 {item.equity_weight_pct:.0f}%)")
        elif item.equity_weight_pct < 60:
            score -= 12

    if item.mdd_pct <= profile.max_drawdown_limit + 1.0:
        score += 8
        if item.mdd_source == "ESTIMATE":
            reasons.append(f"허용 낙폭(-{profile.max_drawdown_limit:.0f}%) 이내 리스크 설계")
        else:
            reasons.append(
                f"과거 {item.mdd_years:.0f}년 최대 낙폭 -{item.mdd_pct:.0f}%로 허용 낙폭(-{profile.max_drawdown_limit:.0f}%) 이내"
            )
    else:
        over = item.mdd_pct - profile.max_drawdown_limit
        mdd_penalty_mult = 0.45 if profile.risk_tolerance == "MAX_RETURN" else 1.2
        score -= min(10.0 if profile.risk_tolerance == "MAX_RETURN" else 18.0, over * mdd_penalty_mult)

    # 5. Dividend preference
    if profile.dividend_preference == "HIGH" and item.est_dividend_yield_pct >= 2.8:
        score += 9
        reasons.append(f"높은 예상 배당수익률 (연 ≈{item.est_dividend_yield_pct:.2f}%)")
    elif profile.dividend_preference == "LOW" and item.goal == "GROWTH":
        score += 5

    # 6. Horizon fit
    if profile.horizon_years >= 15 and item.equity_weight_pct >= 65:
        score += 5
    elif profile.horizon_years <= 4 and item.risk_level == "CONSERVATIVE":
        score += 7

    # 7. Existing holdings overlap
    held_tickers = {h.ticker.upper() for h in holdings if h.quantity > 0}
    if held_tickers:
        overlap = [a.ticker for a in item.allocations if a.ticker.upper() in held_tickers]
        if overlap:
            score += min(6.0, len(overlap) * 2.5)
            reasons.append(f"보유 종목({', '.join(overlap[:2])}) 활용 가능")

    clamped = max(15, min(99, int(round(score))))
    return clamped, reasons[:3]


MddLookup = Callable[[], dict[str, tuple[float, str, float]]]


class PortfolioDiscoveryService:
    def __init__(self, storage: Storage, mdd_lookup: MddLookup | None = None) -> None:
        self.storage = storage
        # Preset key -> (backtested MDD %, MEASURED|EXTENDED, years); falls back to the hand-set estimate.
        self.mdd_lookup = mdd_lookup

    def _build_all_items(self, profile: InvestorProfile, holdings: list[HoldingItem]) -> list[DiscoverPortfolioItem]:
        items: list[DiscoverPortfolioItem] = []
        measured = self.mdd_lookup() if self.mdd_lookup else {}

        # 1. Curated Strategy Catalog
        for p in PRESET_PORTFOLIOS:
            hint = float(p.get("expected_mdd_hint", 16.0))
            mdd, mdd_source, mdd_years = measured.get(p["key"], (hint, "ESTIMATE", None))
            allocs = [enrich_allocation(AllocationItem(**a)) for a in p["allocations"]]
            eq_w, safe_w, est_div, m_focus, accounts = _analyze_allocations(allocs)
            card = DiscoverPortfolioItem(
                key=f"preset:{p['key']}",
                source="CATALOG",
                name=p["name"],
                guru_or_theme=p.get("guru_or_theme", "검증 전략"),
                description=p["description"],
                tags=list(p.get("tags", [])),
                goal=p.get("goal", "BALANCED"),
                risk_level=p.get("risk_level", "MODERATE"),
                market_focus=m_focus,  # type: ignore[arg-type]
                compatible_accounts=accounts,
                equity_weight_pct=eq_w,
                safe_weight_pct=safe_w,
                est_dividend_yield_pct=est_div,
                expected_mdd_hint_pct=hint,
                mdd_pct=mdd,
                mdd_source=mdd_source,  # type: ignore[arg-type]
                mdd_years=mdd_years,
                base_currency=p["base_currency"],
                benchmark=p["benchmark"],
                rebalance_freq=p["rebalance_freq"],
                allocations=allocs,
            )
            sc, rsn = _score_recommendation(card, profile, holdings)
            card.match_score = sc
            card.match_reasons = rsn
            items.append(card)

        # 2. User's Saved Portfolios
        for sp in self.storage.list_portfolios():
            items.append(self._saved_to_discover_item(sp, profile, holdings))

        return items

    @staticmethod
    def _saved_to_discover_item(
        sp: PortfolioRecord, profile: InvestorProfile, holdings: list[HoldingItem]
    ) -> DiscoverPortfolioItem:
        allocs = [enrich_allocation(a) for a in sp.allocations]
        eq_w, safe_w, est_div, m_focus, accounts = _analyze_allocations(allocs)
        risk_lvl = (
            "CONSERVATIVE"
            if eq_w <= 40
            else ("MODERATE" if eq_w <= 72 else ("AGGRESSIVE" if eq_w < 92 else "MAX_RETURN"))
        )
        goal_guess = "DIVIDEND" if est_div >= 3.2 else ("GROWTH" if eq_w >= 75 else "BALANCED")
        mdd_guess = round(6.0 + eq_w * 0.25, 1)

        card = DiscoverPortfolioItem(
            key=f"saved:{sp.id}",
            source="SAVED",
            saved_id=sp.id,
            name=sp.name,
            guru_or_theme="내 저장 포트폴리오",
            description=sp.description or "직접 설계하여 저장한 커스텀 포트폴리오",
            tags=["내포트폴리오", m_focus, f"주식{eq_w:.0f}%"],
            goal=sp.profile.goal if sp.profile else goal_guess,  # type: ignore[arg-type]
            risk_level=sp.profile.risk_tolerance if sp.profile else risk_lvl,  # type: ignore[arg-type]
            market_focus=m_focus,  # type: ignore[arg-type]
            compatible_accounts=accounts,
            equity_weight_pct=eq_w,
            safe_weight_pct=safe_w,
            est_dividend_yield_pct=est_div,
            expected_mdd_hint_pct=mdd_guess,
            mdd_pct=mdd_guess,
            base_currency=sp.base_currency,
            benchmark=sp.benchmark,
            rebalance_freq=sp.rebalance_freq,
            allocations=allocs,
        )
        sc, rsn = _score_recommendation(card, profile, holdings)
        card.match_score = sc
        card.match_reasons = rsn
        return card

    def discover(self, req: DiscoverRequest) -> DiscoverResponse:
        all_items = self._build_all_items(req.profile, req.holdings)

        def _match_sort_key(x: DiscoverPortfolioItem) -> tuple:
            exact_risk = 1 if x.risk_level == req.profile.risk_tolerance else 0
            secondary = (
                x.equity_weight_pct
                if req.profile.risk_tolerance in ("MAX_RETURN", "AGGRESSIVE") or req.profile.goal == "GROWTH"
                else x.est_dividend_yield_pct
            )
            return (-x.match_score, -exact_risk, -secondary)

        # Top 3 personalized recommendations from catalog (sorted strictly by match_score & profile tie-breaker)
        catalog_ranked = sorted(
            [i for i in all_items if i.source == "CATALOG"],
            key=_match_sort_key,
        )
        top_recs = catalog_ranked[:3]

        # Apply search & filters
        tokens = [t.lower() for t in re.split(r"\s+", req.query.strip()) if t]
        filtered: list[DiscoverPortfolioItem] = []

        for item in all_items:
            if req.source_filter != "ALL" and item.source != req.source_filter:
                continue
            if req.market_filter != "ALL" and item.market_focus != req.market_filter:
                continue
            if req.account_filter != "ALL" and req.account_filter not in item.compatible_accounts:
                continue
            if req.risk_filter != "ALL" and item.risk_level != req.risk_filter:
                continue
            if req.goal_filter != "ALL" and item.goal != req.goal_filter:
                continue

            if tokens:
                searchable = " ".join(
                    [
                        item.name,
                        item.guru_or_theme,
                        item.description,
                        " ".join(item.tags),
                        " ".join(f"{a.ticker} {a.name} {a.rationale}" for a in item.allocations),
                    ]
                ).lower()
                if not all(tok in searchable for tok in tokens):
                    continue

            filtered.append(item)

        if req.sort_by == "DIVIDEND":
            filtered.sort(key=lambda x: (-x.est_dividend_yield_pct, -x.match_score))
        elif req.sort_by == "LOW_RISK":
            filtered.sort(key=lambda x: (x.mdd_pct, -x.match_score))
        elif req.sort_by == "EQUITY_HIGH":
            filtered.sort(key=lambda x: (-x.equity_weight_pct, -x.match_score))
        else:  # MATCH
            filtered.sort(key=_match_sort_key)

        return DiscoverResponse(
            total_count=len(filtered),
            top_recommendations=top_recs,
            results=filtered,
        )
