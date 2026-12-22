from __future__ import annotations

import csv
import io
from datetime import datetime

from portfoliolab.models import BacktestResponse, PortfolioRecord, RebalanceResponse, SimulationResponse
from portfoliolab.rebalance import format_signed_shares


def render_portfolio_markdown(
    portfolio: PortfolioRecord,
    backtest: BacktestResponse | None = None,
    rebalance: RebalanceResponse | None = None,
    simulation: SimulationResponse | None = None,
) -> str:
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    cur_sym = "₩" if portfolio.base_currency == "KRW" else "$"
    lines: list[str] = [
        f"# {portfolio.name} — 투자 포트폴리오 계획서",
        "",
        f"- **생성 일시**: {now_str}",
        f"- **기준 통화**: {portfolio.base_currency} | **벤치마크**: `{portfolio.benchmark}` | **리밸런싱 주기**: `{portfolio.rebalance_freq}`",
    ]
    if portfolio.description:
        lines.extend(["", f"> {portfolio.description}"])

    lines.extend(
        [
            "",
            "## 1. 목표 자산배분 비중",
            "",
            "| 티커 | 종목명 | 시장 | 자산군 | 목표 비중(%) | 편입 근거 |",
            "| :--- | :--- | :---: | :---: | ---: | :--- |",
        ]
    )
    for a in portfolio.allocations:
        lines.append(
            f"| `{a.ticker}` | {a.name} | {a.market} | {a.asset_class} | **{a.weight:.2f}%** | {a.rationale or '-'} |"
        )

    if backtest:
        m = backtest.portfolio_metrics
        bm = backtest.benchmark_metrics
        lines.extend(
            [
                "",
                f"## 2. 정량 백테스트 성과 ({m.start_date} ~ {m.end_date})",
                "",
                f"- **적용 환율(USD/KRW)**: {backtest.fx_rate_used:,.2f}",
                "",
                "| 지표 | 내 포트폴리오 | 벤치마크 (" + (backtest.benchmark_ticker or "-") + ") |",
                "| :--- | ---: | ---: |",
                f"| 연평균 복리수익률 (CAGR) | **{m.cagr_pct:+.2f}%** | {(f'{bm.cagr_pct:+.2f}%' if bm else '-')} |",
                f"| 누적 시간가중수익률 (TWR) | {m.total_return_pct:+.2f}% | {(f'{bm.total_return_pct:+.2f}%' if bm else '-')} |",
                f"| 최대 낙폭 (MDD) | **-{m.max_drawdown_pct:.2f}%** | {(f'-{bm.max_drawdown_pct:.2f}%' if bm else '-')} |",
                f"| 연환산 변동성 | {m.volatility_pct:.2f}% | {(f'{bm.volatility_pct:.2f}%' if bm else '-')} |",
                f"| 샤프 지수 (Sharpe) | **{m.sharpe_ratio:.2f}** | {(f'{bm.sharpe_ratio:.2f}' if bm else '-')} |",
                f"| 소르티노 지수 (Sortino) | {m.sortino_ratio:.2f} | {(f'{bm.sortino_ratio:.2f}' if bm else '-')} |",
                f"| 예상 배당수익률 (세전) | {m.est_dividend_yield_pct:.2f}% | {(f'{bm.est_dividend_yield_pct:.2f}%' if bm else '-')} |",
                f"| 총 투입 원금 | {cur_sym}{m.total_invested:,.0f} | {(f'{cur_sym}{bm.total_invested:,.0f}' if bm else '-')} |",
                f"| 최종 평가 금액 | **{cur_sym}{m.final_value:,.0f}** | {(f'{cur_sym}{bm.final_value:,.0f}' if bm else '-')} |",
            ]
        )

    if rebalance:
        mode_txt = "무매도 추가납입 리밸런싱" if rebalance.buy_only else "표준 매수·매도 리밸런싱"
        lines.extend(
            [
                "",
                f"## 3. 리밸런싱 실행 주문표 ({mode_txt})",
                "",
                f"- **총 포트폴리오 예산**: {cur_sym}{rebalance.total_portfolio_budget:,.0f} "
                f"(보유 평가액 {cur_sym}{rebalance.current_holdings_value:,.0f} + 추가 현금 {cur_sym}{rebalance.additional_cash:,.0f})",
                f"- **리밸런싱 후 예상 잔여 현금**: {cur_sym}{rebalance.estimated_cash_remaining:,.0f} (환율 {rebalance.fx_usdkrw:,.2f}원/USD)",
                "",
                "| 티커 | 종목명 | 현재 수량 | 현재 비중 | 목표 비중 | 주문 구분 | 주문 수량 | 예상 체결금액(" + rebalance.base_currency + ") | 실행 후 비중 |",
                "| :--- | :--- | ---: | ---: | ---: | :---: | ---: | ---: | ---: |",
            ]
        )
        for act in rebalance.actions + rebalance.unmapped_holdings:
            lines.append(
                f"| `{act.ticker}` | {act.name} | {act.current_qty:g} | {act.current_weight_pct:.2f}% | "
                f"{act.target_weight_pct:.2f}% | **{act.action}** | **{format_signed_shares(act.delta_shares)}주** | "
                f"{cur_sym}{act.trade_amount_base:,.0f} | {act.post_weight_pct:.2f}% |"
            )

    if simulation:
        s = simulation.summary
        goal_yr = f"{s.expected_goal_year}년차 도달 예상" if s.expected_goal_year is not None else "기간 내 중앙값 미도달"
        lines.extend(
            [
                "",
                f"## 4. 미래 자산 예상 시뮬레이션 (몬테카를로 {s.num_paths:,}회 · 향후 {s.horizon_years}년)",
                "",
                f"- **추정 연복리 수익률 / 변동성**: {s.expected_annual_return_pct:+.2f}% / {s.expected_volatility_pct:.2f}%",
                f"- **총 투입 원금**: {cur_sym}{s.total_invested:,.0f}",
                f"- **최종 예상 자산 (하위 10% ~ 중앙값 50% ~ 상위 10%)**: "
                f"{cur_sym}{s.final_p10:,.0f} ~ **{cur_sym}{s.final_p50:,.0f}** ~ {cur_sym}{s.final_p90:,.0f}",
                f"- **물가상승 반영 실질 자산 (중앙값)**: {cur_sym}{s.real_final_p50:,.0f}",
                f"- **예상 월 평균 배당금 (세전)**: **{cur_sym}{s.est_monthly_dividend_p50:,.0f}/월** "
                f"(4% 은퇴 인출 기준 {cur_sym}{s.est_safe_withdrawal_monthly_p50:,.0f}/월)",
                f"- **목표 자산({cur_sym}{s.goal_amount:,.0f}) 달성 확률**: **{s.goal_achievement_prob_pct:.1f}%** ({goal_yr})",
            ]
        )
        if simulation.model_comparisons:
            lines.extend(
                [
                    "",
                    "### 시뮬레이션 모델별 예측 비교",
                    "",
                    "| 시뮬레이션 모델 | 유효 연수익률 | 하위 10%(P10) | 기대 중앙값(P50) | 상위 10%(P90) | 경로 중간 MDD | 목표 달성률 |",
                    "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
                ]
            )
            for mc in simulation.model_comparisons:
                ms = mc.summary
                lines.append(
                    f"| **{mc.short_label}** | {ms.expected_annual_return_pct:+.2f}% | "
                    f"{cur_sym}{ms.final_p10:,.0f} | **{cur_sym}{ms.final_p50:,.0f}** | "
                    f"{cur_sym}{ms.final_p90:,.0f} | -{mc.median_path_mdd_pct:.1f}% | "
                    f"**{ms.goal_achievement_prob_pct:.1f}%** |"
                )
        if simulation.retirement:
            ret = simulation.retirement
            lines.extend(
                [
                    "",
                    f"### 은퇴 인출(FIRE) 시뮬레이션 (적립 후 {ret.retirement_years}년 인출)",
                    "",
                    f"- **희망 월 인출액 (현재가치)**: {cur_sym}{ret.monthly_withdrawal_real:,.0f}/월 "
                    f"(은퇴 첫해 명목 {cur_sym}{ret.first_year_monthly_withdrawal_nominal:,.0f}/월)",
                    f"- **자산 비고갈 생존 확률**: **{ret.survival_prob_pct:.1f}%** "
                    f"(90% 생존 기준 안전 월 인출 한도: **{cur_sym}{ret.safe_monthly_withdrawal_90pct:,.0f}/월**)",
                    f"- **은퇴 종료 시 잔여 자산 (중앙값)**: {cur_sym}{ret.final_p50:,.0f} "
                    f"(실질가치 {cur_sym}{ret.real_final_p50:,.0f})",
                ]
            )
        b = simulation.basis
        if b:
            lines.extend(["", "### 판단 근거", ""])
            if b.cautions:
                lines.append("> **먼저 확인하세요**")
                lines.extend(f"> - {c}" for c in b.cautions)
                lines.append("")
            lines.extend(
                [
                    f"1. **사용한 데이터**: 실제 일별 시세 {b.data_years}년치 ({b.data_start} ~ {b.data_end}, 요청 {b.lookback_years_requested}년). "
                    f"이 기간 연복리 {b.hist_cagr_pct:+.1f}%, 최대 낙폭 -{b.hist_max_drawdown_pct:.1f}%, 최악의 한 달 {b.hist_worst_month_pct:+.1f}%",
                    f"2. **기대수익률 {b.expected_annual_return_pct:.2f}%**: 과거 {b.hist_cagr_pct:.2f}% × {b.hist_weight_pct:.0f}% + "
                    f"장기 평균 {b.equilibrium_return_pct:.2f}% × {100 - b.hist_weight_pct:.0f}% (로그수익률 기준)",
                    f"3. **변동성 {b.volatility_pct:.2f}%**: 과거 일별 등락을 연환산, 매달 수익률을 무작위로 뽑아 {b.num_paths:,}개 경로 생성",
                    f"4. **목표 달성 확률**: {b.num_paths:,}개 경로 중 {s.horizon_years}년 뒤 목표 이상인 경로의 비율",
                    "5. **배당·인출**: 종목별 예상 배당률 가중평균 × 중앙값 자산(세전) / 중앙값 자산의 연 4% ÷ 12",
                    "",
                    "| 가정 | 연 기대수익률 | " + f"{s.horizon_years}년 후 중앙값 | 목표 달성 확률 |",
                    "| :--- | ---: | ---: | ---: |",
                ]
            )
            lines.extend(
                f"| {sc.label} | {sc.expected_annual_return_pct:.2f}% | {cur_sym}{sc.final_p50:,.0f} | {sc.goal_achievement_prob_pct:.1f}% |"
                for sc in b.scenarios
            )
            lines.extend(
                [
                    "",
                    f"- 모델 한계: 정규분포 독립 추출이라 폭락을 과소평가합니다 (과거 최악의 달이 모델에서 월 {b.model_worst_month_prob_pct:.2f}% 확률). "
                    "매매 비용·세금 미반영.",
                ]
            )

    lines.append("")
    return "\n".join(lines)


def _csv_text(value: str) -> str:
    """A spreadsheet runs text that starts like a formula; a leading apostrophe makes it plain text."""
    return f"'{value}" if value.lstrip().startswith(("=", "+", "-", "@")) else value


def render_rebalance_csv(rebalance: RebalanceResponse) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "ticker",
            "name",
            "market",
            "currency",
            "current_qty",
            "price_native",
            "current_weight_pct",
            "target_weight_pct",
            "drift_pct",
            "action",
            "delta_shares",
            "trade_amount_native",
            f"trade_amount_{rebalance.base_currency.lower()}",
            "post_weight_pct",
        ]
    )
    for act in rebalance.actions + rebalance.unmapped_holdings:
        writer.writerow(
            [
                _csv_text(act.ticker),
                _csv_text(act.name),
                act.market,
                act.currency,
                act.current_qty,
                act.price_native,
                act.current_weight_pct,
                act.target_weight_pct,
                act.drift_pct,
                act.action,
                act.delta_shares,
                act.trade_amount_native,
                act.trade_amount_base,
                act.post_weight_pct,
            ]
        )
    return "\ufeff" + buf.getvalue()
