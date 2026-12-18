import React from 'react';
import type {
  CurrencyCode,
  EvidenceRun,
  PresetEvidence as Evidence,
  StressWindowResult,
  SuitabilityPoint,
} from './types';

const ym = (iso: string) => iso.slice(0, 7).replace('-', '.');
const pct = (v: number | null | undefined, digits = 1) => (v == null ? '–' : `${v.toFixed(digits)}%`);

function recoveryText(recovered: boolean | null, months: number | null): string {
  if (recovered == null) return '–';
  if (!recovered) return '아직 미회복';
  return months != null && months < 1 ? '1개월 이내' : `${Math.round(months ?? 0)}개월`;
}

/** The run that covers the most history: proxy-extended if available, else measured. */
export function longestRun(ev: Evidence): EvidenceRun | null {
  return ev.extended ?? ev.measured;
}

/** Compact MDD label for list cards: measured value with its period, or the hand-entered estimate. */
export function MddLabel({ ev, hint }: { ev?: Evidence; hint: number }) {
  const run = ev?.measured;
  if (!run) {
    return (
      <>
        추정 MDD: <strong className="text-neg">~-{hint.toFixed(0)}%</strong>
      </>
    );
  }
  const long = ev?.extended;
  return (
    <>
      실측 MDD: <strong className="text-neg">-{run.max_drawdown_pct.toFixed(1)}%</strong>{' '}
      <span style={{ color: 'var(--text-muted)' }}>({run.years}년)</span>
      {long && (
        <>
          {' · '}장기 <strong className="text-neg">-{long.max_drawdown_pct.toFixed(1)}%</strong>{' '}
          <span style={{ color: 'var(--text-muted)' }}>({long.years}년)</span>
        </>
      )}
    </>
  );
}

/** Long-run equity average the simulation shrinks toward (≈ e^0.068 − 1). */
const LONG_RUN_CAGR_PCT = 7;
const HIGH_CAGR_PCT = 15;
const EXTREME_CAGR_PCT = 20;

type ReturnCaution = { level: 'high' | 'extreme'; cagr: number; text: string };

/**
 * Warns when even the longest available history returned far above the long-run average: a boom window,
 * or (above 20%) winners picked with today's knowledge. Judged on the longest run so a short lucky window
 * that a proxy-extended history already tempers doesn't trigger it.
 */
export function returnCaution(ev?: Evidence): ReturnCaution | null {
  const run = ev ? longestRun(ev) : null;
  if (!ev?.measured || !run || run.cagr_pct <= HIGH_CAGR_PCT) return null;
  const cagr = run.cagr_pct;
  const basis = `${ym(run.start_date)}~${ym(run.end_date)} ${run.years}년${run.data_kind === 'EXTENDED' ? '(대체 데이터 포함)' : ''}`;
  if (cagr > EXTREME_CAGR_PCT) {
    return {
      level: 'extreme',
      cagr,
      text:
        `${basis} 연 ${cagr.toFixed(1)}%는 장기 평균(약 ${LONG_RUN_CAGR_PCT}%)의 3배 안팎인 이례적인 수치입니다. ` +
        '지금 시점에서 이미 크게 오른 종목·테마를 골라 과거에 대입한 결과(사후 선택 편향)가 섞여 있어, ' +
        '앞으로 같은 수익률을 기대하기는 어렵습니다. 시뮬레이션은 이 수익률을 장기 평균 쪽으로 낮춰 계산합니다.',
    };
  }
  return {
    level: 'high',
    cagr,
    text:
      `${basis} 연 ${cagr.toFixed(1)}%는 장기 평균(약 ${LONG_RUN_CAGR_PCT}%)보다 훨씬 높습니다. ` +
      '측정 기간이 미국 기술주가 유난히 강했던 상승장과 겹쳐, 같은 성적이 반복된다고 보기 어렵습니다.',
  };
}

/** Small marker for list cards; the full explanation lives in the preset's evidence panel. */
export function ReturnCautionBadge({ ev }: { ev?: Evidence }) {
  const c = returnCaution(ev);
  if (!c) return null;
  return (
    <span
      className="badge"
      title={c.text}
      style={{ fontSize: '0.7rem', color: 'var(--negative)', borderColor: 'var(--negative)' }}
    >
      {c.level === 'extreme' ? '⚠ 사후 선택 편향 주의' : '⚠ 고수익 구간 주의'}
    </span>
  );
}

function SuitabilityList({ title, points, tone }: { title: string; points: SuitabilityPoint[]; tone: 'fit' | 'not' }) {
  if (!points.length) return null;
  const color = tone === 'fit' ? 'var(--positive, #047857)' : 'var(--negative)';
  return (
    <div>
      <strong style={{ fontSize: '0.78rem', color }}>{title}</strong>
      <ul style={{ margin: '0.2rem 0 0', paddingInlineStart: 0, listStyle: 'none', display: 'grid', gap: '0.3rem' }}>
        {points.map((p) => (
          <li key={p.text} style={{ display: 'grid', gridTemplateColumns: '1rem 1fr', fontSize: '0.78rem', lineHeight: 1.45 }}>
            <span aria-hidden="true" style={{ color, fontWeight: 700 }}>
              {tone === 'fit' ? '✓' : '✕'}
            </span>
            <span>
              <span style={{ fontWeight: 600 }}>{p.text}</span>
              {p.why && <span style={{ display: 'block', color: 'var(--text-muted)', fontSize: '0.74rem' }}>{p.why}</span>}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** "Who this suits / who it doesn't", each point backed by a measured number. */
export function SuitabilityBlock({ ev, compact = false }: { ev?: Evidence; compact?: boolean }) {
  const s = ev?.suitability;
  if (!s || (!s.fits.length && !s.not_fits.length)) return null;
  const body = (
    <div style={{ display: 'grid', gap: '0.45rem', marginBlockStart: compact ? '0.35rem' : 0 }}>
      <SuitabilityList title="이런 분께 맞아요" points={s.fits} tone="fit" />
      <SuitabilityList title="이런 분께는 맞지 않아요" points={s.not_fits} tone="not" />
      <span style={{ fontSize: '0.7rem', color: 'var(--text-muted)' }}>{s.basis} · 미래 성과를 보장하지 않습니다.</span>
    </div>
  );
  if (compact) {
    return (
      <details style={{ fontSize: '0.78rem' }}>
        <summary style={{ cursor: 'pointer', fontWeight: 600 }}>
          이런 분께 맞음 {s.fits.length} · 맞지 않음 {s.not_fits.length}
        </summary>
        {body}
      </details>
    );
  }
  return (
    <section aria-label="이런 분께 맞음과 맞지 않음" style={{ borderBlockEnd: '1px solid var(--border)', paddingBlockEnd: '0.5rem' }}>
      {body}
    </section>
  );
}

function ReturnCautionBox({ ev }: { ev: Evidence }) {
  const c = returnCaution(ev);
  if (!c) return null;
  return (
    <div
      role="note"
      style={{
        fontSize: '0.76rem',
        lineHeight: 1.5,
        background: 'var(--negative-bg, #fef2f2)',
        border: '1px solid #fca5a5',
        borderRadius: '0.4rem',
        padding: '0.4rem 0.55rem',
      }}
    >
      <strong style={{ color: 'var(--negative)' }}>
        {c.level === 'extreme' ? '⚠ 이 수익률을 그대로 믿지 마세요' : '⚠ 높은 수익률 구간 주의'}
      </strong>
      <div>{c.text}</div>
    </div>
  );
}

function RunRow({ run, label }: { run: EvidenceRun; label: string }) {
  return (
    <tr>
      <th scope="row" style={{ textAlign: 'start', fontWeight: 600 }}>
        {label}
        <div style={{ fontWeight: 400, color: 'var(--text-muted)', fontSize: '0.72rem' }}>
          {ym(run.start_date)}~{ym(run.end_date)} · {run.years}년
        </div>
      </th>
      <td className={run.cagr_pct >= 0 ? 'text-pos' : 'text-neg'}>{pct(run.cagr_pct)}</td>
      <td className="text-neg">-{run.max_drawdown_pct.toFixed(1)}%</td>
      <td>{run.benchmark_max_drawdown_pct != null ? `-${run.benchmark_max_drawdown_pct.toFixed(1)}%` : '–'}</td>
      <td>{run.sharpe_ratio.toFixed(2)}</td>
    </tr>
  );
}

function StressRow({ s }: { s: StressWindowResult }) {
  if (!s.covered) {
    return (
      <tr>
        <th scope="row" style={{ textAlign: 'start', fontWeight: 600 }}>
          {s.label}
        </th>
        <td colSpan={3} style={{ color: 'var(--text-muted)' }}>
          데이터 없음 (상장 전 구간)
        </td>
      </tr>
    );
  }
  return (
    <tr>
      <th scope="row" style={{ textAlign: 'start', fontWeight: 600 }}>
        {s.label}
      </th>
      <td className="text-neg">{pct(s.portfolio_drawdown_pct)}</td>
      <td>{pct(s.benchmark_drawdown_pct)}</td>
      <td>{recoveryText(s.recovered, s.recovery_months)}</td>
    </tr>
  );
}

const tableStyle: React.CSSProperties = {
  inlineSize: '100%',
  borderCollapse: 'collapse',
  fontSize: '0.76rem',
  fontVariantNumeric: 'tabular-nums',
};

const START_AMOUNT: Record<CurrencyCode, number> = { KRW: 10_000_000, USD: 10_000 };

function money(value: number, currency: CurrencyCode): string {
  if (currency === 'USD') return `$${Math.round(value).toLocaleString('en-US')}`;
  return `${Math.round(value / 10_000).toLocaleString('ko-KR')}만 원`;
}

/** "If you had 10M KRW at the peak": the worst drawdown and its recovery, in money. */
function DrawdownInMoney({ run, currency }: { run: EvidenceRun; currency: CurrencyCode }) {
  const start = START_AMOUNT[currency];
  const low = start * (1 - run.max_drawdown_pct / 100);
  const months = run.max_drawdown_recovery_months;
  const recovery =
    months == null
      ? '아직 그 고점을 회복하지 못했습니다.'
      : months < 1
        ? '1개월 안에 회복했습니다.'
        : `${Math.round(months)}개월 뒤 회복했습니다.`;
  return (
    <p style={{ margin: 0, fontSize: '0.8rem', lineHeight: 1.5 }}>
      고점({ym(run.max_drawdown_peak_date)})에 <strong>{money(start, currency)}</strong>이던 자산이{' '}
      {ym(run.max_drawdown_date)} 최저 <strong className="text-neg">{money(low, currency)}</strong>까지 줄었고, {recovery}
    </p>
  );
}

const signed = (v: number) => `${v > 0 ? '+' : ''}${v.toFixed(1)}%`;

function HoldingPeriods({ run }: { run: EvidenceRun }) {
  if (run.holding_periods.length === 0) return null;
  // Shortest horizon from which every longer horizon also never ended in a loss.
  const safeFrom = run.holding_periods.find((h, i, all) => all.slice(i).every((x) => x.loss_probability_pct === 0));
  return (
    <>
      <table className="evidence-table" style={tableStyle}>
        <caption style={{ textAlign: 'start', fontWeight: 600, fontSize: '0.78rem', paddingBlockEnd: '0.2rem' }}>
          보유 기간별 손실 확률{run.data_kind === 'EXTENDED' ? ' (대체 데이터 기준)' : ''}
          <div style={{ fontWeight: 400, color: 'var(--text-muted)', fontSize: '0.72rem' }}>
            {ym(run.start_date)} 이후 아무 날에나 사서 그 기간 동안 들고 있었다면
          </div>
        </caption>
        <thead>
          <tr style={{ color: 'var(--text-muted)' }}>
            <th scope="col" style={{ fontWeight: 500 }}>보유</th>
            <th scope="col" style={{ fontWeight: 500 }}>손실 확률</th>
            <th scope="col" style={{ fontWeight: 500 }}>최악</th>
            <th scope="col" style={{ fontWeight: 500 }}>보통(연)</th>
          </tr>
        </thead>
        <tbody>
          {run.holding_periods.map((h) => (
            <tr key={h.years}>
              <th scope="row" style={{ fontWeight: 600 }}>
                {h.years}년
              </th>
              <td className={h.loss_probability_pct > 0 ? 'text-neg' : 'text-pos'}>{h.loss_probability_pct.toFixed(0)}%</td>
              <td className={h.worst_return_pct < 0 ? 'text-neg' : ''}>{signed(h.worst_return_pct)}</td>
              <td>{signed(h.median_annual_return_pct)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {safeFrom && (
        <p style={{ margin: 0, fontSize: '0.76rem', color: 'var(--text-muted)' }}>
          이 기간에는 {safeFrom.years}년 이상 보유했을 때 손실로 끝난 적이 없었습니다.
        </p>
      )}
    </>
  );
}

export function PresetEvidencePanel({ ev, loading }: { ev?: Evidence; loading: boolean }) {
  if (!ev) {
    return (
      <p style={{ fontSize: '0.78rem', color: 'var(--text-muted)', margin: 0 }} role="status">
        {loading ? '실제 시세로 백테스트 근거를 계산하는 중… (첫 계산은 최대 1분)' : '백테스트 근거를 불러오지 못했습니다.'}
      </p>
    );
  }
  if (ev.error || !ev.measured) {
    return (
      <p style={{ fontSize: '0.78rem', color: 'var(--text-muted)', margin: 0 }}>
        {ev.error ?? '실측 데이터가 없습니다.'}
      </p>
    );
  }
  const measured = ev.measured;
  const stressRun = longestRun(ev) ?? measured;
  const shortHistory = measured.years < 5;

  return (
    <section
      aria-label={`${ev.name} 백테스트 근거`}
      style={{
        background: 'var(--surface-muted)',
        border: '1px solid var(--border)',
        borderRadius: '0.5rem',
        padding: '0.55rem 0.65rem',
        display: 'grid',
        gap: '0.5rem',
      }}
    >
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.3rem', alignItems: 'center' }}>
        <strong style={{ fontSize: '0.8rem' }}>실제 시세 백테스트</strong>
        <span className="badge" style={{ fontSize: '0.7rem' }}>
          실측 {measured.years}년
        </span>
        {ev.extended && (
          <span className="badge" style={{ fontSize: '0.7rem' }}>
            대체 데이터 포함 {ev.extended.years}년
          </span>
        )}
        {shortHistory && !ev.extended && (
          <span className="badge" style={{ fontSize: '0.7rem', color: 'var(--negative)' }}>
            실측 기간 짧음
          </span>
        )}
      </div>

      <ReturnCautionBox ev={ev} />

      <SuitabilityBlock ev={ev} />

      <DrawdownInMoney run={stressRun} currency={ev.base_currency} />

      <table className="evidence-table" style={tableStyle}>
        <thead>
          <tr style={{ color: 'var(--text-muted)', textAlign: 'start' }}>
            <th scope="col" style={{ textAlign: 'start', fontWeight: 500 }}>
              데이터
            </th>
            <th scope="col" style={{ fontWeight: 500 }}>연수익률</th>
            <th scope="col" style={{ fontWeight: 500 }}>최대 낙폭</th>
            <th scope="col" style={{ fontWeight: 500 }}>
              지수{measured.benchmark_ticker ? `(${measured.benchmark_ticker})` : ''}
            </th>
            <th scope="col" style={{ fontWeight: 500 }}>샤프</th>
          </tr>
        </thead>
        <tbody>
          <RunRow run={measured} label="실측" />
          {ev.extended && <RunRow run={ev.extended} label="대체 데이터 포함" />}
        </tbody>
      </table>

      <table className="evidence-table" style={tableStyle}>
        <caption style={{ textAlign: 'start', fontWeight: 600, fontSize: '0.78rem', paddingBlockEnd: '0.2rem' }}>
          위기 구간 성적{stressRun.data_kind === 'EXTENDED' ? ' (대체 데이터 기준)' : ''}
        </caption>
        <thead>
          <tr style={{ color: 'var(--text-muted)' }}>
            <th scope="col" style={{ textAlign: 'start', fontWeight: 500 }}>
              구간
            </th>
            <th scope="col" style={{ fontWeight: 500 }}>낙폭</th>
            <th scope="col" style={{ fontWeight: 500 }}>지수{stressRun.benchmark_ticker ? `(${stressRun.benchmark_ticker})` : ''}</th>
            <th scope="col" style={{ fontWeight: 500 }}>회복</th>
          </tr>
        </thead>
        <tbody>
          {stressRun.stress.map((s) => (
            <StressRow key={s.key} s={s} />
          ))}
        </tbody>
      </table>

      <HoldingPeriods run={stressRun} />

      <details style={{ fontSize: '0.74rem', color: 'var(--text-muted)' }}>
        <summary style={{ cursor: 'pointer' }}>데이터 기간·출처 안내</summary>
        <ul style={{ margin: '0.35rem 0 0', paddingInlineStart: '1.1rem', display: 'grid', gap: '0.2rem' }}>
          <li>
            실측 기간은 가장 늦게 상장된 <strong>{ev.limiting_ticker}</strong>의 상장일(또는 데이터 시작일)에 맞춰집니다.
          </li>
          {ev.proxies.length > 0 && (
            <li>
              대체 데이터: 상장 전 구간을 아래 지수로 이어 붙였습니다. 실제 ETF 성과와 다를 수 있습니다.
              <ul style={{ paddingInlineStart: '1rem' }}>
                {ev.proxies.map((p) => (
                  <li key={p.ticker}>
                    {p.ticker} ← {p.proxy} ({p.quality === 'SAME_INDEX' ? '동일 지수' : '유사 자산'}): {p.note}
                  </li>
                ))}
              </ul>
            </li>
          )}
          <li>회복 = 위기 저점에서 직전 고점을 되찾기까지 걸린 기간. 프리셋의 리밸런싱 주기와 거래비용 0.1%를 반영했습니다.</li>
          <li>
            국내·미국 모두 분배금·배당을 재투자한 기준입니다(국내 ETF는 네이버 수정주가, 국내 개별주는 Yahoo Finance 배당 내역으로
            보정). 배당소득세는 반영하지 않았습니다.
          </li>
          <li>
            기존 추정 MDD ~-{ev.expected_mdd_hint_pct.toFixed(0)}%는 직접 입력한 참고치입니다. 과거 성과는 미래 수익을 보장하지
            않습니다.
          </li>
        </ul>
      </details>
    </section>
  );
}
