import React from 'react';
import { formatHumanAmount } from './MoneyInput';
import type { CurrencyCode, SimulationResponse } from './types';

const ym = (iso: string) => iso.slice(0, 7).replace('-', '.');
const signed = (v: number) => `${v > 0 ? '+' : ''}${v.toFixed(1)}%`;

const rowStyle: React.CSSProperties = { margin: 0, fontSize: '0.84rem', lineHeight: 1.6 };
const mutedStyle: React.CSSProperties = { margin: 0, color: 'var(--text-muted)', fontSize: '0.78rem' };

function Step({ n, title, children }: { n: number; title: string; children: React.ReactNode }) {
  return (
    <li style={{ display: 'grid', gap: '0.2rem' }}>
      <strong style={{ fontSize: '0.86rem' }}>
        {n}. {title}
      </strong>
      {children}
    </li>
  );
}

/** Explains where each headline number of the Monte Carlo result came from. */
export function SimulationBasisCard({ res }: { res: SimulationResponse }) {
  const b = res.basis;
  if (!b) return null;
  const s = res.summary;
  const cur: CurrencyCode = res.base_currency;
  const money = (v: number) => formatHumanAmount(v, cur);
  const onceInYears =
    b.model_worst_month_prob_pct > 0 ? Math.round(100 / b.model_worst_month_prob_pct / 12) : null;

  return (
    <section className="card" aria-labelledby="sim-basis-title" style={{ marginBlockEnd: '1.15rem' }}>
      <h3 className="card-title" id="sim-basis-title">
        <span>판단 근거 — 이 숫자들은 어떻게 나왔나</span>
        <span className="badge">
          실제 시세 {ym(b.data_start)}~{ym(b.data_end)} · {b.data_years}년
        </span>
      </h3>

      {b.cautions.length > 0 && (
        <div
          role="note"
          style={{
            background: 'var(--negative-bg, #fef2f2)',
            border: '1px solid var(--negative, #b91c1c)',
            borderRadius: '0.5rem',
            padding: '0.55rem 0.75rem',
            marginBlockEnd: '0.85rem',
            fontSize: '0.82rem',
          }}
        >
          <strong>먼저 확인하세요</strong>
          <ul style={{ margin: '0.3rem 0 0', paddingInlineStart: '1.1rem', display: 'grid', gap: '0.2rem' }}>
            {b.cautions.map((c) => (
              <li key={c}>{c}</li>
            ))}
          </ul>
        </div>
      )}

      <ol style={{ listStyle: 'none', padding: 0, margin: 0, display: 'grid', gap: '0.8rem' }}>
        <Step n={1} title="사용한 데이터">
          <p style={rowStyle}>
            이 포트폴리오의 실제 일별 시세 {b.data_years}년치({ym(b.data_start)}~{ym(b.data_end)})로 수익률과 변동성을
            쟀습니다.
            {b.data_years + 0.5 < b.lookback_years_requested && (
              <span style={mutedStyle}> (요청 {b.lookback_years_requested}년 → 가장 늦게 상장된 종목에 맞춰 단축)</span>
            )}
          </p>
          <p style={mutedStyle}>
            이 기간의 실제 성적: 연복리 {signed(b.hist_cagr_pct)} · 최대 낙폭 -{b.hist_max_drawdown_pct.toFixed(1)}%
            {b.hist_worst_12m_pct != null && <> · 최악의 1년 {signed(b.hist_worst_12m_pct)}</>} · 최악의 한 달{' '}
            {signed(b.hist_worst_month_pct)}
          </p>
        </Step>

        <Step n={2} title={`기대수익률 ${b.expected_annual_return_pct.toFixed(2)}%`}>
          <p style={rowStyle}>
            과거 연복리 <strong>{b.hist_cagr_pct.toFixed(2)}%</strong>를 그대로 쓰지 않고, 장기 평균 수익률{' '}
            <strong>{b.equilibrium_return_pct.toFixed(2)}%</strong> 쪽으로 당겼습니다: 과거 {b.hist_weight_pct}% + 장기 평균{' '}
            {100 - b.hist_weight_pct}% (로그수익률 기준) → <strong>{b.expected_annual_return_pct.toFixed(2)}%</strong>.
          </p>
          <p style={mutedStyle}>짧은 호황기 수익률이 미래에 그대로 이어진다고 가정하지 않기 위한 조정입니다.</p>
        </Step>

        <Step n={3} title={`변동성 ${b.volatility_pct.toFixed(2)}% → 결과의 폭`}>
          <p style={rowStyle}>
            과거 일별 등락폭을 연 단위로 환산한 값입니다. 이 값으로 매달 수익률을 무작위로 뽑아 {b.num_paths.toLocaleString()}개의
            미래 경로를 만들었고, 그 분포에서 하위 10%·중앙값·상위 10%를 읽었습니다(
            {money(s.final_p10)} · {money(s.final_p50)} · {money(s.final_p90)}).
          </p>
        </Step>

        <Step n={4} title={`목표 달성 확률 ${s.goal_achievement_prob_pct.toFixed(1)}%`}>
          <p style={rowStyle}>
            {b.num_paths.toLocaleString()}개 경로 가운데 {s.horizon_years}년 뒤 자산이 목표 {money(s.goal_amount)} 이상인
            경로의 비율입니다.
            {s.expected_goal_year != null && <> 도달 연도({s.expected_goal_year}년차)는 중앙값 경로 기준입니다.</>}
          </p>
        </Step>

        <Step n={5} title="배당·인출 추정">
          <p style={rowStyle}>
            월 배당금은 종목별 예상 배당률(카탈로그 기준, 가중평균 {s.est_dividend_yield_pct.toFixed(2)}%)을 중앙값 자산에
            곱한 세전 추정치입니다. 월 인출 가능액은 중앙값 자산의 연 4%를 12로 나눈 값(4% 규칙)입니다.
          </p>
        </Step>
      </ol>

      <div style={{ marginBlockStart: '1rem' }}>
        <strong style={{ fontSize: '0.86rem' }}>가정이 달라지면</strong>
        <div className="table-wrapper" style={{ marginBlockStart: '0.35rem' }}>
          <table className="data-table">
            <caption className="sr-only">기대수익률 가정별 결과 비교</caption>
            <thead>
              <tr>
                <th scope="col">가정</th>
                <th scope="col" className="num">
                  연 기대수익률
                </th>
                <th scope="col" className="num">
                  {s.horizon_years}년 후 중앙값
                </th>
                <th scope="col" className="num">
                  목표 달성 확률
                </th>
              </tr>
            </thead>
            <tbody>
              {b.scenarios.map((sc) => (
                <tr key={sc.key}>
                  <th scope="row">{sc.key === 'BASE' ? <strong>{sc.label}</strong> : sc.label}</th>
                  <td className="num">{sc.expected_annual_return_pct.toFixed(2)}%</td>
                  <td className="num">{money(sc.final_p50)}</td>
                  <td className="num">{sc.goal_achievement_prob_pct.toFixed(1)}%</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <details style={{ marginBlockStart: '0.85rem', fontSize: '0.8rem', color: 'var(--text-muted)' }}>
        <summary style={{ cursor: 'pointer' }}>모델의 한계</summary>
        <ul style={{ margin: '0.4rem 0 0', paddingInlineStart: '1.1rem', display: 'grid', gap: '0.25rem' }}>
          <li>
            매달 수익률을 정규분포에서 독립적으로 뽑습니다. 실제 시장은 폭락이 더 자주, 연달아 옵니다. 과거 최악의 달(
            {signed(b.hist_worst_month_pct)})은 이 모델에서 한 달에 {b.model_worst_month_prob_pct.toFixed(2)}% 확률
            {onceInYears != null && <>(약 {onceInYears.toLocaleString()}년에 한 번)</>}로만 나옵니다.
          </li>
          <li>비중은 항상 목표 비중으로 유지된다고 가정합니다. 매매 비용·세금·환전 비용은 반영하지 않았습니다.</li>
          <li>달러 자산은 과거 환율 변동까지 포함한 원화 수익률로 계산했습니다. 미래 환율은 따로 예측하지 않습니다.</li>
          <li>같은 입력이면 항상 같은 결과가 나오도록 난수를 고정했습니다.</li>
        </ul>
      </details>
    </section>
  );
}
