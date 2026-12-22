"""Self-contained, print-ready HTML investment plan (save as .html or print to PDF from the browser).

Everything the user typed (names, descriptions, rationales) is HTML-escaped. Charts are inline SVG so the
file has no external dependencies and prints the same everywhere.
"""

from __future__ import annotations

from datetime import datetime
from html import escape

from portfoliolab.catalog import enrich_allocation
from portfoliolab.models import (
    BacktestResponse,
    CurrencyCode,
    PortfolioRecord,
    RebalanceResponse,
    SimulationResponse,
)
from portfoliolab.rebalance import format_signed_shares

ASSET_CLASS_LABEL = {
    "US_EQUITY": "미국 주식",
    "KR_EQUITY": "한국 주식",
    "GLOBAL_EQUITY": "글로벌 주식",
    "BOND": "채권",
    "GOLD_COMMODITY": "금·원자재",
    "REIT": "리츠",
    "CASH_SHORT": "현금·단기채",
}
REBALANCE_LABEL = {
    "NONE": "리밸런싱 안 함",
    "MONTHLY": "매월",
    "QUARTERLY": "분기마다",
    "YEARLY": "매년",
    "BAND_5": "비중이 ±5%p 벗어날 때",
}
ACTION_LABEL = {"BUY": "매수", "SELL": "매도", "HOLD": "유지"}

CSS = """
@page { size: A4; margin: 14mm 13mm; }
* { box-sizing: border-box; }
body { font-family: -apple-system, BlinkMacSystemFont, "Pretendard", "Apple SD Gothic Neo", "Malgun Gothic",
  "Segoe UI", Roboto, sans-serif; color: #0f172a; margin: 0; background: #f1f5f9; font-size: 13px; line-height: 1.6; }
main { max-width: 860px; margin: 24px auto; background: #fff; padding: 36px 40px; border-radius: 10px;
  box-shadow: 0 1px 3px rgba(15,23,42,.08); }
h1 { font-size: 22px; margin: 0 0 4px; letter-spacing: -0.02em; }
h2 { font-size: 16px; margin: 28px 0 10px; padding-bottom: 6px; border-bottom: 2px solid #1d4ed8; break-after: avoid; }
h3 { font-size: 13.5px; margin: 16px 0 6px; break-after: avoid; }
p { margin: 4px 0; }
.meta { color: #475569; font-size: 12px; }
.lead { background: #f8fafc; border-left: 3px solid #1d4ed8; padding: 8px 12px; margin: 12px 0; }
table { width: 100%; border-collapse: collapse; margin: 6px 0 4px; font-variant-numeric: tabular-nums; }
th, td { padding: 5px 7px; border-bottom: 1px solid #e2e8f0; text-align: left; vertical-align: top; }
thead th { background: #f1f5f9; font-weight: 600; font-size: 12px; color: #334155; }
td.num, th.num { text-align: right; white-space: nowrap; }
tr { break-inside: avoid; }
.kpis { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin: 8px 0; }
.kpi { border: 1px solid #e2e8f0; border-radius: 8px; padding: 8px 10px; break-inside: avoid; }
.kpi .l { font-size: 11px; color: #64748b; }
.kpi .v { font-size: 16px; font-weight: 700; }
.kpi .s { font-size: 11px; color: #64748b; }
.pos { color: #047857; } .neg { color: #b91c1c; }
.caution { background: #fef2f2; border: 1px solid #fca5a5; border-radius: 8px; padding: 8px 12px; margin: 10px 0;
  break-inside: avoid; }
.caution ul, .basis ol, .notes ul { margin: 4px 0 0; padding-left: 18px; }
.basis li { margin-bottom: 6px; }
.muted { color: #64748b; font-size: 12px; }
figure { margin: 8px 0; break-inside: avoid; }
figcaption { font-size: 11.5px; color: #64748b; }
.legend span { display: inline-flex; align-items: center; gap: 4px; margin-right: 12px; font-size: 11.5px; }
.legend i { display: inline-block; width: 14px; height: 3px; }
footer { margin-top: 28px; padding-top: 10px; border-top: 1px solid #e2e8f0; color: #64748b; font-size: 11px; }
@media print {
  body { background: #fff; }
  main { margin: 0; padding: 0; box-shadow: none; border-radius: 0; max-width: none; }
  section { break-inside: auto; }
}
"""


def _e(text: object) -> str:
    return escape(str(text), quote=True)


def money(value: float, currency: CurrencyCode) -> str:
    """Readable amount: 1억 7,237만원 / $12,345."""
    if currency == "USD":
        return f"${value:,.0f}"
    sign = "-" if value < 0 else ""
    v = abs(round(value))
    eok, rest = divmod(v, 100_000_000)
    man = rest // 10_000
    if eok and man:
        return f"{sign}{eok:,}억 {man:,}만원"
    if eok:
        return f"{sign}{eok:,}억원"
    if man:
        return f"{sign}{man:,}만원"
    return f"{sign}{v:,}원"


def pct(value: float | None, signed: bool = False, digits: int = 2) -> str:
    if value is None:
        return "-"
    return f"{value:+.{digits}f}%" if signed else f"{value:.{digits}f}%"


def _line_chart(
    series: list[tuple[str, str, list[float]]],
    x_labels: list[str],
    fmt,
    height: int = 220,
    fill_between: tuple[int, int] | None = None,
    ref_line: tuple[float, str] | None = None,
) -> str:
    """Minimal SVG line chart. series: (name, color, values). fill_between: indexes of two series to shade."""
    width, pad_l, pad_r, pad_t, pad_b = 760, 78, 12, 10, 26
    values = [v for _, _, vals in series for v in vals]
    if ref_line:
        values.append(ref_line[0])
    if not values or len(x_labels) < 2:
        return ""
    lo, hi = min(values), max(values)
    if hi - lo < 1e-9:
        hi = lo + 1.0
    lo -= (hi - lo) * 0.04
    hi += (hi - lo) * 0.04
    n = len(x_labels)

    def x(i: int) -> float:
        return pad_l + (width - pad_l - pad_r) * i / (n - 1)

    def y(v: float) -> float:
        return pad_t + (height - pad_t - pad_b) * (1 - (v - lo) / (hi - lo))

    parts = [f'<svg viewBox="0 0 {width} {height}" width="100%" role="img" xmlns="http://www.w3.org/2000/svg">']
    for k in range(5):
        gv = lo + (hi - lo) * k / 4
        gy = y(gv)
        parts.append(f'<line x1="{pad_l}" x2="{width - pad_r}" y1="{gy:.1f}" y2="{gy:.1f}" stroke="#e2e8f0"/>')
        parts.append(
            f'<text x="{pad_l - 6}" y="{gy + 4:.1f}" font-size="10.5" text-anchor="end" fill="#64748b">{_e(fmt(gv))}</text>'
        )
    step = max(1, (n - 1) // 6)
    ticks = list(range(0, n, step))
    if ticks[-1] != n - 1:
        if (n - 1) - ticks[-1] < step / 2:
            ticks.pop()  # too close to the end label: they would overlap
        ticks.append(n - 1)
    for i in ticks:
        anchor = "start" if i == 0 else ("end" if i == n - 1 else "middle")  # keep edge labels inside the chart
        parts.append(
            f'<text x="{x(i):.1f}" y="{height - 8}" font-size="10.5" text-anchor="{anchor}" fill="#64748b">{_e(x_labels[i])}</text>'
        )
    if fill_between:
        a, b = series[fill_between[0]][2], series[fill_between[1]][2]
        pts = [f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(a)] + [
            f"{x(i):.1f},{y(v):.1f}" for i, v in reversed(list(enumerate(b)))
        ]
        parts.append(f'<polygon points="{" ".join(pts)}" fill="#dbeafe" opacity="0.6"/>')
    if ref_line:
        ry = y(ref_line[0])
        parts.append(
            f'<line x1="{pad_l}" x2="{width - pad_r}" y1="{ry:.1f}" y2="{ry:.1f}" stroke="#b45309" stroke-dasharray="6 4"/>'
        )
        parts.append(
            f'<text x="{width - pad_r - 4}" y="{ry - 5:.1f}" font-size="10.5" text-anchor="end" fill="#b45309">{_e(ref_line[1])}</text>'
        )
    for _, color, vals in series:
        pts = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(vals))
        dash = ' stroke-dasharray="5 4"' if color == "#334155" else ""
        parts.append(f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="1.8"{dash}/>')
    parts.append("</svg>")
    legend = "".join(f'<span><i style="background:{c}"></i>{_e(name)}</span>' for name, c, _ in series)
    return "".join(parts) + f'<div class="legend">{legend}</div>'


def _allocation_section(p: PortfolioRecord, no: int) -> str:
    rows = "".join(
        f"<tr><td><strong>{_e(a.ticker)}</strong></td><td>{_e(a.name)}</td>"
        f"<td>{_e(ASSET_CLASS_LABEL.get(a.asset_class, a.asset_class))}</td>"
        f'<td class="num"><strong>{a.weight:.1f}%</strong></td><td>{_e(a.rationale or "-")}</td></tr>'
        for a in p.allocations
    )
    return (
        f"<section><h2>{no}. 목표 자산배분</h2>"
        "<table><thead><tr><th>티커</th><th>종목명</th><th>자산군</th><th class='num'>목표 비중</th><th>편입 근거</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
        f"<p class='muted'>리밸런싱: {_e(REBALANCE_LABEL.get(p.rebalance_freq, p.rebalance_freq))} · "
        f"벤치마크: {_e(p.benchmark)}</p></section>"
    )


def _backtest_section(bt: BacktestResponse, cur: CurrencyCode, no: int) -> str:
    m, bm = bt.portfolio_metrics, bt.benchmark_metrics
    bname = _e(bt.benchmark_ticker or "-")

    def row(label: str, mine: str, bench: str) -> str:
        return f"<tr><th scope='row'>{label}</th><td class='num'>{mine}</td><td class='num'>{bench}</td></tr>"

    rows = "".join(
        [
            row("연평균 수익률 (CAGR)", f"<strong>{pct(m.cagr_pct, True)}</strong>", pct(bm.cagr_pct, True) if bm else "-"),
            row("누적 수익률", pct(m.total_return_pct, True), pct(bm.total_return_pct, True) if bm else "-"),
            row("최대 낙폭 (MDD)", f"<strong class='neg'>-{m.max_drawdown_pct:.2f}%</strong>", f"-{bm.max_drawdown_pct:.2f}%" if bm else "-"),
            row("연 변동성", pct(m.volatility_pct), pct(bm.volatility_pct) if bm else "-"),
            row("샤프 지수", f"{m.sharpe_ratio:.2f}", f"{bm.sharpe_ratio:.2f}" if bm else "-"),
            row("최고의 해 / 최악의 해", f"{pct(m.best_year_pct, True)} / {pct(m.worst_year_pct, True)}",
                f"{pct(bm.best_year_pct, True)} / {pct(bm.worst_year_pct, True)}" if bm else "-"),
            row("투입 원금 → 최종 평가액", f"{money(m.total_invested, cur)} → <strong>{money(m.final_value, cur)}</strong>",
                f"{money(bm.total_invested, cur)} → {money(bm.final_value, cur)}" if bm else "-"),
        ]
    )
    curve = bt.equity_curve
    chart = ""
    if len(curve) >= 2:
        series = [("내 포트폴리오", "#1d4ed8", [float(pt["portfolio"]) for pt in curve])]
        if bt.benchmark_ticker and all("benchmark" in pt for pt in curve):
            series.append((f"벤치마크 {bt.benchmark_ticker}", "#94a3b8", [float(pt["benchmark"]) for pt in curve]))
        chart = (
            "<figure>"
            + _line_chart(series, [str(pt["date"])[:7] for pt in curve], lambda v: money(v, cur))
            + "<figcaption>평가금액 추이 (실제 시세 기준)</figcaption></figure>"
        )
    annual = ""
    if bt.annual_returns:
        cells = "".join(
            f"<tr><th scope='row'>{int(r['year'])}</th><td class='num {'neg' if r['portfolio_pct'] < 0 else ''}'>"
            f"{pct(float(r['portfolio_pct']), True, 1)}</td><td class='num'>"
            f"{pct(float(r['benchmark_pct']), True, 1) if 'benchmark_pct' in r else '-'}</td></tr>"
            for r in bt.annual_returns
        )
        annual = (
            "<h3>연도별 수익률</h3><table><thead><tr><th>연도</th><th class='num'>내 포트폴리오</th>"
            f"<th class='num'>{bname}</th></tr></thead><tbody>{cells}</tbody></table>"
        )
    warn = ""
    if bt.warnings:
        warn = "<div class='caution'><strong>데이터 안내</strong><ul>" + "".join(
            f"<li>{_e(w)}</li>" for w in bt.warnings
        ) + "</ul></div>"
    return (
        f"<section><h2>{no}. 과거 성과 백테스트 ({_e(m.start_date)} ~ {_e(m.end_date)})</h2>"
        f"<table><thead><tr><th>지표</th><th class='num'>내 포트폴리오</th><th class='num'>벤치마크 {bname}</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>{chart}{annual}{warn}"
        f"<p class='muted'>적용 환율 USD/KRW {bt.fx_rate_used:,.2f}. 거래비용 반영, 세금 미반영. "
        "국내·미국 모두 분배금·배당 재투자 기준.</p></section>"
    )


def _rebalance_section(rb: RebalanceResponse, cur: CurrencyCode, no: int) -> str:
    rows = "".join(
        f"<tr><td><strong>{_e(a.ticker)}</strong> {_e(a.name)}</td><td class='num'>{a.current_qty:g}</td>"
        f"<td class='num'>{a.current_weight_pct:.1f}%</td><td class='num'>{a.target_weight_pct:.1f}%</td>"
        f"<td><strong>{ACTION_LABEL.get(a.action, a.action)}</strong></td><td class='num'>{format_signed_shares(a.delta_shares)}주</td>"
        f"<td class='num'>{money(a.trade_amount_base, cur)}</td><td class='num'>{a.post_weight_pct:.1f}%</td></tr>"
        for a in rb.actions + rb.unmapped_holdings
    )
    mode = "추가 납입만으로 맞추기 (매도 없음)" if rb.buy_only else "매수·매도로 목표 비중 맞추기"
    return (
        f"<section><h2>{no}. 리밸런싱 주문표 — {mode}</h2>"
        f"<p>총 예산 {money(rb.total_portfolio_budget, cur)} (보유 평가액 {money(rb.current_holdings_value, cur)} + "
        f"추가 현금 {money(rb.additional_cash, cur)}) · 주문 후 남는 현금 {money(rb.estimated_cash_remaining, cur)}</p>"
        "<table><thead><tr><th>종목</th><th class='num'>보유 수량</th><th class='num'>현재</th><th class='num'>목표</th>"
        "<th>주문</th><th class='num'>수량</th><th class='num'>금액</th><th class='num'>주문 후</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
        f"<p class='muted'>적용 환율 USD/KRW {rb.fx_usdkrw:,.2f}. 실제 체결가는 주문 시점 시세에 따라 달라집니다.</p></section>"
    )


def _simulation_section(sim: SimulationResponse, cur: CurrencyCode, no: int) -> str:
    s, b = sim.summary, sim.basis
    goal_year = f"{s.expected_goal_year}년차 도달 (중앙값 기준)" if s.expected_goal_year is not None else "기간 안에 중앙값 미도달"
    kpis = (
        "<div class='kpis'>"
        f"<div class='kpi'><div class='l'>{s.horizon_years}년 후 예상 자산 (중앙값)</div>"
        f"<div class='v pos'>{money(s.final_p50, cur)}</div><div class='s'>물가 반영 ≈ {money(s.real_final_p50, cur)}</div></div>"
        f"<div class='kpi'><div class='l'>나쁜 경우 ~ 좋은 경우 (하위·상위 10%)</div>"
        f"<div class='v' style='font-size:13.5px'>{money(s.final_p10, cur)} ~ {money(s.final_p90, cur)}</div>"
        f"<div class='s'>총 투입 원금 {money(s.total_invested, cur)}</div></div>"
        f"<div class='kpi'><div class='l'>목표 {money(s.goal_amount, cur)} 달성 확률</div>"
        f"<div class='v'>{s.goal_achievement_prob_pct:.1f}%</div><div class='s'>{goal_year}</div></div>"
        f"<div class='kpi'><div class='l'>기대 연 수익률 / 변동성</div>"
        f"<div class='v'>{s.expected_annual_return_pct:.2f}%</div><div class='s'>변동성 {s.expected_volatility_pct:.2f}%</div></div>"
        f"<div class='kpi'><div class='l'>예상 월 배당 (세전, 중앙값)</div>"
        f"<div class='v'>{money(s.est_monthly_dividend_p50, cur)}</div><div class='s'>배당률 ≈ {s.est_dividend_yield_pct:.2f}%</div></div>"
        f"<div class='kpi'><div class='l'>4% 규칙 월 인출 가능액</div>"
        f"<div class='v'>{money(s.est_safe_withdrawal_monthly_p50, cur)}</div><div class='s'>중앙값 자산의 연 4%</div></div>"
        "</div>"
    )
    pts = sim.yearly_projections
    chart = (
        "<figure>"
        + _line_chart(
            [
                ("상위 10%", "#10b981", [p.p90 for p in pts]),
                ("중앙값", "#1d4ed8", [p.p50 for p in pts]),
                ("하위 10%", "#64748b", [p.p10 for p in pts]),
                ("누적 투입 원금", "#334155", [p.invested for p in pts]),
            ],
            [f"{p.year}년" for p in pts],
            lambda v: money(v, cur),
            fill_between=(0, 2),
            ref_line=(s.goal_amount, f"목표 {money(s.goal_amount, cur)}") if s.goal_amount > 0 else None,
        )
        + f"<figcaption>몬테카를로 {s.num_paths:,}개 경로의 연차별 자산 분포</figcaption></figure>"
    )
    yearly = "".join(
        f"<tr><th scope='row'>{p.year}년 후</th><td class='num'>{money(p.invested, cur)}</td>"
        f"<td class='num'>{money(p.p10, cur)}</td><td class='num'><strong>{money(p.p50, cur)}</strong></td>"
        f"<td class='num'>{money(p.p90, cur)}</td><td class='num'>{money(p.real_p50, cur)}</td></tr>"
        for p in pts
        if p.year > 0
    )
    table = (
        "<h3>연차별 예상 자산</h3><table><thead><tr><th>시점</th><th class='num'>누적 원금</th><th class='num'>하위 10%</th>"
        "<th class='num'>중앙값</th><th class='num'>상위 10%</th><th class='num'>실질가치(중앙값)</th></tr></thead>"
        f"<tbody>{yearly}</tbody></table>"
    )
    comp_html = ""
    if sim.model_comparisons:
        comp_rows = "".join(
            f"<tr><th scope='row'>{_e(mc.short_label)}</th>"
            f"<td class='num'>{mc.summary.expected_annual_return_pct:+.2f}%</td>"
            f"<td class='num'>{money(mc.summary.final_p10, cur)}</td>"
            f"<td class='num'><strong>{money(mc.summary.final_p50, cur)}</strong></td>"
            f"<td class='num'>{money(mc.summary.final_p90, cur)}</td>"
            f"<td class='num neg'>-{mc.median_path_mdd_pct:.1f}%</td>"
            f"<td class='num'><strong>{mc.summary.goal_achievement_prob_pct:.1f}%</strong></td></tr>"
            for mc in sim.model_comparisons
        )
        comp_html = (
            "<h3>시뮬레이션 모델별 결과 비교</h3>"
            "<table><thead><tr><th>시뮬레이션 모델</th><th class='num'>유효 연수익률</th><th class='num'>하위 10%</th>"
            "<th class='num'>중앙값</th><th class='num'>상위 10%</th><th class='num'>경로 중간 MDD</th>"
            "<th class='num'>목표 달성률</th></tr></thead>"
            f"<tbody>{comp_rows}</tbody></table>"
        )
    ret_html = ""
    if sim.retirement:
        ret = sim.retirement
        ret_html = (
            f"<h3>은퇴 인출(FIRE) 시뮬레이션 (적립 후 {ret.retirement_years}년)</h3>"
            f"<p>희망 월 생활비(현재가치) <strong>{money(ret.monthly_withdrawal_real, cur)}/월</strong> 인출 시 "
            f"자산 비고갈 생존 확률 <strong>{ret.survival_prob_pct:.1f}%</strong> · "
            f"90% 생존 안전 월 인출 한도 <strong>{money(ret.safe_monthly_withdrawal_90pct, cur)}/월</strong> · "
            f"은퇴 종료 잔여 중앙값 {money(ret.final_p50, cur)}</p>"
        )
    return (
        f"<section><h2>{no}. 미래 예상 시뮬레이션 (향후 {s.horizon_years}년)</h2>{kpis}{comp_html}{ret_html}{chart}{table}"
        + (_basis_section(sim, cur) if b else "")
        + "</section>"
    )


def _basis_section(sim: SimulationResponse, cur: CurrencyCode) -> str:
    s, b = sim.summary, sim.basis
    assert b is not None
    cautions = ""
    if b.cautions:
        cautions = "<div class='caution'><strong>먼저 확인하세요</strong><ul>" + "".join(
            f"<li>{_e(c)}</li>" for c in b.cautions
        ) + "</ul></div>"
    shortened = (
        f" (요청 {b.lookback_years_requested}년 → 가장 늦게 상장된 종목에 맞춰 단축)"
        if b.data_years + 0.5 < b.lookback_years_requested
        else ""
    )
    worst_12m = f" · 최악의 1년 {pct(b.hist_worst_12m_pct, True, 1)}" if b.hist_worst_12m_pct is not None else ""
    steps = f"""
<ol class="basis">
<li><strong>사용한 데이터</strong> — 실제 일별 시세 {b.data_years}년치({_e(b.data_start)} ~ {_e(b.data_end)}){shortened}.
<br><span class="muted">이 기간의 실제 성적: 연복리 {pct(b.hist_cagr_pct, True, 1)} · 최대 낙폭 -{b.hist_max_drawdown_pct:.1f}%{worst_12m}
 · 최악의 한 달 {pct(b.hist_worst_month_pct, True, 1)}</span></li>
<li><strong>기대수익률 {b.expected_annual_return_pct:.2f}%</strong> — 과거 연복리 {b.hist_cagr_pct:.2f}%를 그대로 쓰지 않고
 장기 평균 {b.equilibrium_return_pct:.2f}% 쪽으로 당겼습니다: 과거 {b.hist_weight_pct:.0f}% + 장기 평균 {100 - b.hist_weight_pct:.0f}%
 (로그수익률 기준). 짧은 호황기 수익률이 계속된다고 가정하지 않기 위해서입니다.</li>
<li><strong>변동성 {b.volatility_pct:.2f}% → 결과의 폭</strong> — 과거 일별 등락을 연 단위로 환산한 값으로 매달 수익률을 무작위로 뽑아
 {b.num_paths:,}개 경로를 만들고, 그 분포의 하위 10%·중앙값·상위 10%를 읽었습니다.</li>
<li><strong>목표 달성 확률 {s.goal_achievement_prob_pct:.1f}%</strong> — {b.num_paths:,}개 경로 중 {s.horizon_years}년 뒤 자산이
 목표 {money(s.goal_amount, cur)} 이상인 경로의 비율입니다.</li>
<li><strong>배당·인출</strong> — 월 배당은 종목별 예상 배당률(가중평균 {s.est_dividend_yield_pct:.2f}%)을 중앙값 자산에 곱한 세전 추정,
 월 인출 가능액은 중앙값 자산의 연 4% ÷ 12입니다.</li>
</ol>"""
    scen = "".join(
        f"<tr><th scope='row'>{'<strong>' + _e(sc.label) + '</strong>' if sc.key == 'BASE' else _e(sc.label)}</th>"
        f"<td class='num'>{sc.expected_annual_return_pct:.2f}%</td><td class='num'>{money(sc.final_p50, cur)}</td>"
        f"<td class='num'>{sc.goal_achievement_prob_pct:.1f}%</td></tr>"
        for sc in b.scenarios
    )
    once = (
        f" (약 {100 / b.model_worst_month_prob_pct / 12:,.0f}년에 한 번)" if b.model_worst_month_prob_pct > 0 else ""
    )
    return f"""
<h3>판단 근거 — 이 숫자들은 어떻게 나왔나</h3>
{cautions}{steps}
<h3>가정이 달라지면</h3>
<table><thead><tr><th>가정</th><th class="num">연 기대수익률</th><th class="num">{s.horizon_years}년 후 중앙값</th>
<th class="num">목표 달성 확률</th></tr></thead><tbody>{scen}</tbody></table>
<div class="notes"><h3>모델의 한계</h3><ul>
<li>매달 수익률을 정규분포에서 독립적으로 뽑습니다. 실제 시장은 폭락이 더 자주, 연달아 옵니다. 과거 최악의 달
({pct(b.hist_worst_month_pct, True, 1)})은 이 모델에서 한 달에 {b.model_worst_month_prob_pct:.2f}% 확률{once}로만 나옵니다.</li>
<li>비중은 항상 목표 비중으로 유지된다고 가정합니다. 매매 비용·세금·환전 비용은 반영하지 않았습니다.</li>
<li>달러 자산은 과거 환율 변동까지 포함한 원화 수익률로 계산했습니다. 미래 환율은 따로 예측하지 않습니다.</li>
<li>같은 입력이면 같은 결과가 나오도록 난수를 고정했습니다.</li>
</ul></div>"""


def render_portfolio_html(
    portfolio: PortfolioRecord,
    backtest: BacktestResponse | None = None,
    rebalance: RebalanceResponse | None = None,
    simulation: SimulationResponse | None = None,
) -> str:
    cur = portfolio.base_currency
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    # API callers may send bare tickers: fill names and asset classes from the catalog
    portfolio = portfolio.model_copy(update={"allocations": [enrich_allocation(a) for a in portfolio.allocations]})
    included = [label for label, part in (("백테스트", backtest), ("리밸런싱", rebalance), ("시뮬레이션", simulation)) if part]
    lead = f"<div class='lead'>{_e(portfolio.description)}</div>" if portfolio.description else ""
    body = [
        f"<h1>{_e(portfolio.name)} — 투자 포트폴리오 계획서</h1>",
        f"<p class='meta'>작성 {now} · 기준 통화 {_e(cur)} · 포함: 자산배분"
        + "".join(f", {x}" for x in included)
        + "</p>",
        lead,
        _allocation_section(portfolio, 1),
    ]
    no = 1
    if backtest:
        no += 1
        body.append(_backtest_section(backtest, cur, no))
    if rebalance:
        no += 1
        body.append(_rebalance_section(rebalance, cur, no))
    if simulation:
        no += 1
        body.append(_simulation_section(simulation, cur, no))
    body.append(
        "<footer>PortfolioLab에서 실제 시세(네이버 금융·Yahoo Finance)로 계산한 참고 자료입니다. "
        "과거 성과와 시뮬레이션은 미래 수익을 보장하지 않으며, 투자 판단과 그 결과의 책임은 투자자 본인에게 있습니다.</footer>"
    )
    return (
        "<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        f"<title>{_e(portfolio.name)} — 투자 계획서</title><style>{CSS}</style></head>"
        f"<body><main>{''.join(body)}</main></body></html>"
    )
