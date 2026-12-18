"""'Who this suits / who it doesn't' for a preset, derived from its measured backtest, never hand-written.

Every statement cites the number it rests on, so the advice stays true when prices (and the evidence) change.
"""

from __future__ import annotations

from datetime import date

from portfoliolab.catalog import CATALOG_BY_TICKER
from portfoliolab.discovery import EQUITY_CLASSES, _analyze_allocations
from portfoliolab.models import (
    AllocationItem,
    CurrencyCode,
    EvidenceRun,
    PresetEvidence,
    Suitability,
    SuitabilityPoint,
)

MAX_POINTS = 5
LOW_MDD_PCT = 12.0  # at or below: a genuinely calm portfolio
HIGH_MDD_PCT = 25.0  # above: a drawdown many people sell into
SHORT_TERM_LOSS_PROB_PCT = 5.0  # 1-year loss odds at which money needed soon should stay out
SLOW_RECOVERY_MONTHS = 18.0
VOLATILE_MIN_HORIZON = 5  # years: the least to suggest when the drawdown is above HIGH_MDD_PCT
BENCH_GAP_PCT = 2.0  # CAGR gap vs the index that is worth telling
BENCH_MDD_GAP_PCT = 5.0
HIGH_DIVIDEND_PCT = 3.0
LOW_DIVIDEND_PCT = 1.0
EXTREME_CAGR_PCT = 20.0
CONCENTRATED_WEIGHT_PCT = 90.0
STOCK_HEAVY_WEIGHT_PCT = 50.0


def _is_individual_stock(a: AllocationItem) -> bool:
    """Curated ETFs all carry an expense ratio; single companies don't."""
    cat = CATALOG_BY_TICKER.get(a.ticker.upper())
    return a.asset_class in EQUITY_CLASSES and cat is not None and cat.expense_ratio is None


def _example(currency: CurrencyCode, mdd_pct: float) -> tuple[str, str]:
    """(start, trough) for a peak of 1,000만 원 / $10,000."""
    if currency == "USD":
        return "$10,000", f"${10_000 * (1 - mdd_pct / 100):,.0f}"
    return "1,000만 원", f"{1_000 * (1 - mdd_pct / 100):,.0f}만 원"


def _months_between(start: str, end: str) -> float | None:
    try:
        return (date.fromisoformat(end[:10]) - date.fromisoformat(start[:10])).days / 30.44
    except ValueError:
        return None


def _safe_horizon(run: EvidenceRun) -> int | None:
    """Shortest holding period from which no longer holding period ever ended in a loss."""
    stats = sorted(run.holding_periods, key=lambda h: h.years)
    for i, h in enumerate(stats):
        if all(s.loss_probability_pct == 0 for s in stats[i:]):
            return h.years
    return None


def assess(preset: dict, allocs: list[AllocationItem], ev: PresetEvidence) -> Suitability | None:
    run = ev.extended or ev.measured
    if run is None:
        return None
    period = f"과거 {run.years}년" + ("(대체 데이터 포함)" if run.data_kind == "EXTENDED" else "")
    mdd = run.max_drawdown_pct
    start, trough = _example(ev.base_currency, mdd)
    _, _, est_div, market_focus, accounts = _analyze_allocations(allocs)
    total_w = sum(a.weight for a in allocs) or 100.0
    stock_w = sum(a.weight for a in allocs if _is_individual_stock(a)) / total_w * 100
    top_w = max(a.weight for a in allocs) / total_w * 100
    by_years = {h.years: h for h in run.holding_periods}
    fits: list[SuitabilityPoint] = []
    not_fits: list[SuitabilityPoint] = []

    # 1. how long the money can stay invested
    horizon = _safe_horizon(run)
    if horizon is not None:
        why = f"{period} 동안 어느 날 샀더라도 {horizon}년 이상 들고 있었다면 손실로 끝난 적이 없었습니다."
        if mdd > HIGH_MDD_PCT and horizon < VOLATILE_MIN_HORIZON:
            why += " 다만 상승장이 길었던 기간이고 낙폭이 큰 만큼, 더 넉넉히 잡는 것이 안전합니다."
            horizon = VOLATILE_MIN_HORIZON
        fits.append(SuitabilityPoint(text=f"{horizon}년 이상 꾸준히 묻어 둘 수 있는 분", why=why))
    elif (ten := by_years.get(10)) and ten.loss_probability_pct > 0:
        not_fits.append(
            SuitabilityPoint(
                text="오래 들고 있으면 반드시 오른다고 기대하는 분",
                why=f"{period} 중 10년을 보유해도 {ten.loss_probability_pct:.0f}%의 경우 손실이었습니다.",
            )
        )

    # 2. drawdown tolerance, in money
    if mdd <= LOW_MDD_PCT:
        fits.append(
            SuitabilityPoint(
                text="큰 하락이 무서워 변동이 작은 쪽을 원하는 분",
                why=f"{period} 최대 낙폭 -{mdd:.1f}%: 고점 {start}이 가장 나빴을 때 {trough}이었습니다.",
            )
        )
    else:
        fits.append(
            SuitabilityPoint(
                text=f"{start}이 {trough}까지 줄어도 팔지 않고 버틸 수 있는 분",
                why=f"{period} 최대 낙폭 -{mdd:.1f}%입니다. 앞으로 더 크게 떨어질 수도 있습니다.",
            )
        )
        if mdd > HIGH_MDD_PCT:
            not_fits.append(
                SuitabilityPoint(
                    text=f"평가액이 {trough}까지 줄면 잠을 못 이룰 분",
                    why=f"{period} 실제로 -{mdd:.1f}%까지 떨어진 적이 있습니다. 이때 팔면 손실이 확정됩니다.",
                )
            )

    # 3. money needed soon
    one = by_years.get(1)
    if one and one.loss_probability_pct >= SHORT_TERM_LOSS_PROB_PCT:
        not_fits.append(
            SuitabilityPoint(
                text="1~2년 안에 써야 할 돈(전세금·결혼·학자금 등)",
                why=f"1년만 보유하면 손실일 확률 {one.loss_probability_pct:.0f}%, 최악 {one.worst_return_pct:+.1f}%였습니다.",
            )
        )

    # 4. versus the index it is measured against
    bench, bench_cagr, bench_mdd = run.benchmark_ticker, run.benchmark_cagr_pct, run.benchmark_max_drawdown_pct
    if bench and bench_cagr is not None and bench_mdd is not None:
        if bench_mdd - mdd >= BENCH_MDD_GAP_PCT:
            fits.append(
                SuitabilityPoint(
                    text="지수보다 덜 떨어지는 쪽을 원하는 분",
                    why=f"최대 낙폭 -{mdd:.1f}%로 같은 기간 지수({bench}) -{bench_mdd:.1f}%보다 작았습니다.",
                )
            )
        if bench_cagr - run.cagr_pct >= BENCH_GAP_PCT:
            not_fits.append(
                SuitabilityPoint(
                    text=f"상승장에서 지수({bench})만큼 벌기를 기대하는 분",
                    why=f"같은 기간 이 조합은 연 {run.cagr_pct:.1f}%, 지수는 연 {bench_cagr:.1f}%였습니다. 덜 떨어지는 대가입니다.",
                )
            )

    # 5. outsized past returns
    if run.cagr_pct > EXTREME_CAGR_PCT:
        not_fits.append(
            SuitabilityPoint(
                text=f"과거 연 {run.cagr_pct:.0f}% 수익이 앞으로도 이어진다고 기대하는 분",
                why="이미 크게 오른 종목·테마를 지금 골라 과거에 대입한 결과가 섞여 있습니다(사후 선택 편향).",
            )
        )

    # 6. concentration
    if stock_w >= STOCK_HEAVY_WEIGHT_PCT:
        not_fits.append(
            SuitabilityPoint(
                text="개별 기업 실적·뉴스에 계좌가 크게 흔들리는 것이 부담스러운 분",
                why=f"자산의 {stock_w:.0f}%가 개별 기업 주식입니다. 한 회사의 악재가 그대로 반영됩니다.",
            )
        )
    elif top_w >= CONCENTRATED_WEIGHT_PCT:
        not_fits.append(
            SuitabilityPoint(
                text="한 상품에 전부 거는 것이 불안한 분",
                why=f"한 종목 비중이 {top_w:.0f}%라 채권·금 같은 완충 자산이 거의 없습니다.",
            )
        )

    # 7. slow recoveries
    underwater = _months_between(run.max_drawdown_peak_date, run.end_date)
    if run.max_drawdown_recovery_date is None and underwater is not None and underwater > SLOW_RECOVERY_MONTHS:
        # a drop still under way is not evidence of a slow recovery; one that has lasted this long is
        not_fits.append(
            SuitabilityPoint(
                text="손실 구간이 길어지면 견디기 힘든 분",
                why=f"{run.max_drawdown_peak_date[:7]} 고점 이후 {underwater:.0f}개월째 그 고점을 되찾지 못했습니다.",
            )
        )
    elif (months := run.max_drawdown_recovery_months) is not None and months > SLOW_RECOVERY_MONTHS:
        not_fits.append(
            SuitabilityPoint(
                text="손실 구간이 길어지면 견디기 힘든 분",
                why=f"가장 크게 떨어진 뒤 이전 고점을 되찾기까지 {months:.0f}개월이 걸렸습니다.",
            )
        )

    # 8. cash flow
    if est_div >= HIGH_DIVIDEND_PCT:
        fits.append(
            SuitabilityPoint(
                text="배당으로 꾸준한 현금흐름을 받고 싶은 분",
                why=f"예상 배당률 연 {est_div:.1f}%(세전, 종목별 추정치 가중평균)입니다.",
            )
        )
    elif est_div < LOW_DIVIDEND_PCT:
        not_fits.append(
            SuitabilityPoint(
                text="배당으로 생활비를 받으려는 분",
                why=f"예상 배당률이 연 {est_div:.1f}%뿐입니다. 성장으로 불리는 구성입니다.",
            )
        )

    # 9. which account it can live in
    if "PENSION" in accounts:
        names = "연금저축·ISA" + ("·IRP" if "IRP" in accounts else "")
        fits.append(
            SuitabilityPoint(
                text=f"{names} 같은 절세 계좌로 굴리려는 분",
                why="모두 국내 상장 ETF라 절세 계좌에 그대로 담을 수 있습니다."
                + ("" if "IRP" in accounts else " IRP는 안전자산 30% 규정 때문에 그대로는 어렵습니다."),
            )
        )
    elif market_focus != "KR":
        not_fits.append(
            SuitabilityPoint(
                text="연금저축·IRP 계좌로만 투자하려는 분",
                why="미국 상장 종목이 들어 있어 해외주식 계좌가 필요합니다. 비슷한 국내 상장 ETF로 바꿔 담는 방법이 있습니다.",
            )
        )
    else:
        not_fits.append(
            SuitabilityPoint(
                text="연금저축·IRP 계좌로만 투자하려는 분",
                why="국내 개별 주식은 연금 계좌에 담을 수 없습니다(ISA·일반 계좌는 가능).",
            )
        )

    return Suitability(basis=f"{period} 실제 시세 백테스트 기준", fits=fits[:MAX_POINTS], not_fits=not_fits[:MAX_POINTS])
