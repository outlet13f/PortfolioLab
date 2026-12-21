import React, { useEffect, useId, useMemo, useRef, useState } from 'react';
import {
  Area,
  AreaChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { formatHumanAmount } from './MoneyInput';
import { SimulationBasisCard } from './SimulationBasis';
import type {
  CurrencyCode,
  SimulationModelKey,
  SimulationModelResult,
  SimulationResponse,
} from './types';

const MODEL_COLORS: Record<SimulationModelKey, string> = {
  GBM: '#1d4ed8',
  BOOTSTRAP: '#047857',
  REGIME_FAT_TAIL: '#7c3aed',
  EARLY_CRASH: '#be123c',
};

function formatMoneyExact(val: number, currency: CurrencyCode): string {
  const sym = currency === 'KRW' ? '₩' : '$';
  const digits = currency === 'KRW' ? 0 : 2;
  return `${sym}${val.toLocaleString('ko-KR', { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
}

export interface SimulationComparePanelProps {
  portfolioName: string;
  res: SimulationResponse;
  activeModelKey: SimulationModelKey;
  onSelectModel: (key: SimulationModelKey) => void;
  onQuickEnableRetirement: () => void;
}

export function SimulationComparePanel({
  portfolioName,
  res,
  activeModelKey,
  onSelectModel,
  onQuickEnableRetirement,
}: SimulationComparePanelProps) {
  const uid = useId();
  const [activeTab, setActiveTab] = useState<'compare' | 'detail' | 'retirement'>('compare');
  const [compareMetric, setCompareMetric] = useState<'p50' | 'p10' | 'real_p50'>('p50');
  const [lifecycleMetric, setLifecycleMetric] = useState<'p50' | 'p10'>('p50');

  const tabRefs = {
    compare: useRef<HTMLButtonElement | null>(null),
    detail: useRef<HTMLButtonElement | null>(null),
    retirement: useRef<HTMLButtonElement | null>(null),
  };
  const panelRefs = {
    compare: useRef<HTMLDivElement | null>(null),
    detail: useRef<HTMLDivElement | null>(null),
    retirement: useRef<HTMLDivElement | null>(null),
  };

  // Sync `hidden="until-found"` & `beforematch` per `modern-web-guidance: tabs`
  useEffect(() => {
    const keys: Array<'compare' | 'detail' | 'retirement'> = ['compare', 'detail', 'retirement'];
    const cleanups: Array<() => void> = [];
    for (const key of keys) {
      const panel = panelRefs[key].current;
      const tabBtn = tabRefs[key].current;
      if (tabBtn) {
        if (key === activeTab) {
          tabBtn.setAttribute('focusgroupstart', '');
        } else {
          tabBtn.removeAttribute('focusgroupstart');
        }
      }
      if (!panel) continue;
      if (key === activeTab) {
        panel.removeAttribute('hidden');
      } else {
        panel.setAttribute('hidden', 'until-found');
      }
      const onMatch = () => setActiveTab(key);
      panel.addEventListener('beforematch', onMatch);
      cleanups.push(() => panel.removeEventListener('beforematch', onMatch));
    }
    tabRefs[activeTab].current?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    return () => cleanups.forEach((fn) => fn());
  }, [activeTab]);

  const models: SimulationModelResult[] = useMemo(() => {
    if (res.model_comparisons && res.model_comparisons.length > 0) {
      return res.model_comparisons;
    }
    return [
      {
        key: 'GBM',
        label: '정규분포 몬테카를로 (평균회귀 보정)',
        short_label: '정규분포 (기본)',
        methodology: '매월 독립적인 정규분포에서 수익률을 무작위 추출합니다.',
        data_note: '실측 일별 시세 기반',
        summary: res.summary,
        median_path_mdd_pct: 0,
        p90_path_mdd_pct: 0,
        yearly_projections: res.yearly_projections,
        retirement: res.retirement ?? null,
      },
    ];
  }, [res]);

  const activeModel = useMemo(
    () => models.find((m) => m.key === activeModelKey) ?? models[0],
    [models, activeModelKey],
  );
  const s = activeModel.summary;
  const cur = res.base_currency;
  const hasRetirement = Boolean(activeModel.retirement);

  // Build multi-model comparison chart series across accumulation years (0 .. horizon_years)
  const compareChartData = useMemo(() => {
    const years = activeModel.yearly_projections.map((pt) => pt.year);
    return years.map((yr, idx) => {
      const row: Record<string, number> = {
        year: yr,
        invested: activeModel.yearly_projections[idx]?.invested ?? 0,
      };
      for (const m of models) {
        const pt = m.yearly_projections[idx];
        if (pt) {
          row[m.key] = pt[compareMetric];
        }
      }
      return row;
    });
  }, [models, activeModel, compareMetric]);

  // Build full lifecycle chart (Accumulation 0..H + Retirement H+1..H+R) across all 4 models
  const lifecycleChartData = useMemo(() => {
    if (!activeModel.retirement) return [];
    const horizon = s.horizon_years;
    const retYears = activeModel.retirement.retirement_years;
    const rows: Array<Record<string, number>> = [];

    for (let yr = 0; yr <= horizon; yr++) {
      const row: Record<string, number> = { year: yr };
      for (const m of models) {
        const pt = m.yearly_projections.find((p) => p.year === yr);
        if (pt) row[m.key] = pt[lifecycleMetric];
      }
      rows.push(row);
    }

    for (let rYr = 1; rYr <= retYears; rYr++) {
      const totYr = horizon + rYr;
      const row: Record<string, number> = { year: totYr };
      for (const m of models) {
        const rPt = m.retirement?.yearly_projections.find((p) => p.retirement_year === rYr);
        if (rPt) row[m.key] = rPt[lifecycleMetric];
      }
      rows.push(row);
    }
    return rows;
  }, [models, activeModel, s.horizon_years, lifecycleMetric]);

  const compareMetricLabel =
    compareMetric === 'p50'
      ? '기대 중앙값 (P50)'
      : compareMetric === 'p10'
        ? '보수적 하위 10% (P10 · 위기 경로)'
        : '물가반영 실질 중앙값 (현재 구매력)';

  return (
    <div>
      {/* Active Model KPI Summary */}
      <div className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-label">
            [{activeModel.short_label}] {s.horizon_years}년 후 기대 자산 (P50)
          </div>
          <div className="kpi-val text-pos">{formatHumanAmount(s.final_p50, cur)}</div>
          <div className="kpi-sub">물가반영 실질가치 ≈ {formatHumanAmount(s.real_final_p50, cur)}</div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">보수적(하위 10%) ~ 낙관적(상위 10%)</div>
          <div className="kpi-val" style={{ fontSize: '1.05rem' }}>
            {formatHumanAmount(s.final_p10, cur)} ~ {formatHumanAmount(s.final_p90, cur)}
          </div>
          <div className="kpi-sub">
            경로 중간 MDD -{activeModel.median_path_mdd_pct.toFixed(1)}% (하위10% -{activeModel.p90_path_mdd_pct.toFixed(1)}%)
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">총 투입 원금 대비 수익</div>
          <div className="kpi-val">{s.total_invested > 0 ? `${(s.final_p50 / s.total_invested).toFixed(2)}배` : '-'}</div>
          <div className="kpi-sub">누적 원금 {formatHumanAmount(s.total_invested, cur)}</div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">목표({formatHumanAmount(s.goal_amount, cur)}) 달성 확률</div>
          <div className={`kpi-val ${s.goal_achievement_prob_pct >= 50 ? 'text-pos' : 'text-neg'}`}>
            {s.goal_achievement_prob_pct.toFixed(1)}%
          </div>
          <div className="kpi-sub">
            {s.expected_goal_year != null ? `중앙값 경로 ${s.expected_goal_year}년차 도달` : `${s.horizon_years}년 내 중앙값 미도달`}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">예상 월 평균 배당금 (세전)</div>
          <div className="kpi-val text-pos">{formatHumanAmount(s.est_monthly_dividend_p50, cur)}/월</div>
          <div className="kpi-sub">포트폴리오 배당률 ≈ {s.est_dividend_yield_pct.toFixed(2)}%</div>
        </div>

        {activeModel.retirement ? (
          <div className="kpi-card">
            <div className="kpi-label">은퇴 {activeModel.retirement.retirement_years}년 자산 비고갈 생존율</div>
            <div
              className={`kpi-val ${
                activeModel.retirement.survival_prob_pct >= 80
                  ? 'text-pos'
                  : activeModel.retirement.survival_prob_pct < 50
                    ? 'text-neg'
                    : ''
              }`}
            >
              {activeModel.retirement.survival_prob_pct.toFixed(1)}%
            </div>
            <div className="kpi-sub">
              90% 안전 인출 한도: <strong>{formatHumanAmount(activeModel.retirement.safe_monthly_withdrawal_90pct, cur)}/월</strong>
            </div>
          </div>
        ) : (
          <div className="kpi-card">
            <div className="kpi-label">4% 룰 은퇴 시 월 인출 가능액</div>
            <div className="kpi-val">{formatHumanAmount(s.est_safe_withdrawal_monthly_p50, cur)}/월</div>
            <div className="kpi-sub">기대 최종 자산의 연 4% 안전 인출 기준</div>
          </div>
        )}
      </div>

      {/* Side-by-Side 4-Model Comparison Table */}
      {models.length > 1 && (
        <section className="card" aria-labelledby={`${uid}-comp-heading`} style={{ marginBlockEnd: '1.15rem' }}>
          <div className="card-title">
            <span id={`${uid}-comp-heading`}>
              시뮬레이션 모델별 미래 예측 비교 ({s.horizon_years}년 적립
              {activeModel.retirement ? ` + 은퇴 ${activeModel.retirement.retirement_years}년 인출` : ''})
            </span>
            <span className="badge">{s.num_paths.toLocaleString()}회 경로 동일 현금흐름 비교</span>
          </div>

          <div tabIndex={0} role="region" aria-labelledby={`${uid}-comp-cap`} className="table-wrapper">
            <table
              className="data-table"
              style={
                {
                  '--label-2': '"보수적 (P10)"',
                  '--label-3': '"기대 중앙값 (P50)"',
                  '--label-4': '"낙관적 (P90)"',
                  '--label-5': '"경로 내 MDD"',
                  '--label-6': '"목표 달성 확률"',
                  '--label-7': hasRetirement ? '"은퇴 생존율 (안전한도)"' : '"유효 연수익률"',
                  '--label-8': '"상세 모델 선택"',
                } as React.CSSProperties
              }
            >
              <caption id={`${uid}-comp-cap`}>
                4가지 시뮬레이션 방법론별 최종 자산 분포·최대낙폭·목표 달성 확률 비교표
              </caption>
              <thead>
                <tr>
                  <th scope="col">시뮬레이션 모델</th>
                  <th scope="col" className="num">보수적 (P10)</th>
                  <th scope="col" className="num">기대 중앙값 (P50)</th>
                  <th scope="col" className="num">낙관적 (P90)</th>
                  <th scope="col" className="num">경로 중간/최악 MDD</th>
                  <th scope="col" className="num">목표 달성률</th>
                  {hasRetirement ? (
                    <th scope="col" className="num">은퇴 생존율 (90% 한도)</th>
                  ) : (
                    <th scope="col" className="num">유효 연수익률</th>
                  )}
                  <th scope="col">상세 기준</th>
                </tr>
              </thead>
              <tbody>
                {models.map((m) => {
                  const isSelected = m.key === activeModel.key;
                  const ms = m.summary;
                  return (
                    <tr
                      key={m.key}
                      style={isSelected ? { background: 'var(--accent-soft)' } : undefined}
                    >
                      <th scope="row" style={isSelected ? { background: 'var(--accent-soft)' } : undefined}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: '0.4rem' }}>
                          <span
                            aria-hidden="true"
                            style={{
                              inlineSize: '10px',
                              blockSize: '10px',
                              borderRadius: '999px',
                              background: MODEL_COLORS[m.key],
                              display: 'inline-block',
                              flex: 'none',
                            }}
                          />
                          <span>{m.short_label}</span>
                        </div>
                        <div style={{ fontSize: '0.75rem', fontWeight: 400, color: 'var(--text-muted)', whiteSpace: 'normal', maxInlineSize: '230px' }}>
                          {m.data_note}
                        </div>
                      </th>
                      <td className="num">{formatHumanAmount(ms.final_p10, cur)}</td>
                      <td className="num text-pos">
                        <strong>{formatHumanAmount(ms.final_p50, cur)}</strong>
                      </td>
                      <td className="num">{formatHumanAmount(ms.final_p90, cur)}</td>
                      <td className="num text-neg">
                        -{m.median_path_mdd_pct.toFixed(1)}%{' '}
                        <span style={{ fontSize: '0.75rem', color: 'var(--text-muted)' }}>
                          (-{m.p90_path_mdd_pct.toFixed(1)}%)
                        </span>
                      </td>
                      <td className="num">
                        <strong>{ms.goal_achievement_prob_pct.toFixed(1)}%</strong>
                      </td>
                      {hasRetirement && m.retirement ? (
                        <td className="num">
                          <strong className={m.retirement.survival_prob_pct >= 80 ? 'text-pos' : 'text-neg'}>
                            {m.retirement.survival_prob_pct.toFixed(1)}%
                          </strong>{' '}
                          <span style={{ fontSize: '0.75rem', color: 'var(--text-muted)' }}>
                            ({formatHumanAmount(m.retirement.safe_monthly_withdrawal_90pct, cur)}/월)
                          </span>
                        </td>
                      ) : (
                        <td className="num">
                          {ms.expected_annual_return_pct >= 0 ? '+' : ''}
                          {ms.expected_annual_return_pct.toFixed(2)}%
                        </td>
                      )}
                      <td>
                        <button
                          type="button"
                          className={`btn btn-sm ${isSelected ? 'btn-primary' : ''}`}
                          onClick={() => onSelectModel(m.key)}
                          aria-pressed={isSelected}
                        >
                          {isSelected ? '선택됨' : '상세 보기'}
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* Tabbed Charts & Detailed Tables (`modern-web-guidance: tabs`) */}
      <section className="card" style={{ marginBlockEnd: '1.15rem' }}>
        <div
          className="chart-tablist"
          aria-label="시뮬레이션 차트 및 분석 탭"
          {...({ focusgroup: 'tablist nomemory' } as Record<string, string>)}
        >
          <button
            ref={tabRefs.compare}
            type="button"
            id={`${uid}-tab-compare`}
            className="chart-tab"
            aria-selected={activeTab === 'compare'}
            onClick={() => setActiveTab('compare')}
          >
            모델별 경로 비교 (4종)
          </button>
          <button
            ref={tabRefs.detail}
            type="button"
            id={`${uid}-tab-detail`}
            className="chart-tab"
            aria-selected={activeTab === 'detail'}
            onClick={() => setActiveTab('detail')}
          >
            선택 모델 분포 상세 ({activeModel.short_label})
          </button>
          <button
            ref={tabRefs.retirement}
            type="button"
            id={`${uid}-tab-retirement`}
            className="chart-tab"
            aria-selected={activeTab === 'retirement'}
            onClick={() => setActiveTab('retirement')}
          >
            은퇴 인출(FIRE) 생애주기 {hasRetirement ? '●' : ''}
          </button>
        </div>

        {/* Panel 1: 4-Model Overlay Comparison */}
        <div
          ref={panelRefs.compare}
          role="tabpanel"
          aria-labelledby={`${uid}-tab-compare`}
          tabIndex={activeTab === 'compare' ? 0 : undefined}
        >
          <div className="tabpanel-inner">
            <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: '0.6rem', marginBlockEnd: '0.75rem' }}>
              <strong>
                {portfolioName} — 4대 시뮬레이션 모델 {compareMetricLabel} 비교
              </strong>
              <fieldset className="radio-fieldset" style={{ margin: 0, padding: '0.35rem 0.65rem' }}>
                <legend className="visually-hidden">비교할 자산 분위수 기준</legend>
                <div className="radio-group" style={{ margin: 0 }}>
                  <label className="radio-item">
                    <input
                      type="radio"
                      name={`${uid}-cmp-metric`}
                      value="p50"
                      checked={compareMetric === 'p50'}
                      onChange={() => setCompareMetric('p50')}
                    />
                    기대 중앙값 (P50)
                  </label>
                  <label className="radio-item">
                    <input
                      type="radio"
                      name={`${uid}-cmp-metric`}
                      value="p10"
                      checked={compareMetric === 'p10'}
                      onChange={() => setCompareMetric('p10')}
                    />
                    보수적 하위 10% (P10 · 위기 점검)
                  </label>
                  <label className="radio-item">
                    <input
                      type="radio"
                      name={`${uid}-cmp-metric`}
                      value="real_p50"
                      checked={compareMetric === 'real_p50'}
                      onChange={() => setCompareMetric('real_p50')}
                    />
                    물가반영 실질 중앙값
                  </label>
                </div>
              </fieldset>
            </div>

            <div style={{ blockSize: 380 }}>
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={compareChartData}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis dataKey="year" tickFormatter={(v: number) => `${v}년`} fontSize={12} />
                  <YAxis fontSize={12} width={88} tickFormatter={(v: number) => formatHumanAmount(v, cur)} />
                  <Tooltip
                    formatter={(val: number, name: string) => [
                      `${formatHumanAmount(val, cur)} (${formatMoneyExact(val, cur)})`,
                      name,
                    ]}
                    labelFormatter={(yr: number) => `${yr}년차`}
                  />
                  <Legend />
                  {s.goal_amount > 0 && (
                    <ReferenceLine
                      y={s.goal_amount}
                      stroke="#b45309"
                      strokeDasharray="6 4"
                      label={{
                        value: `목표 ${formatHumanAmount(s.goal_amount, cur)}`,
                        position: 'insideTopRight',
                        fill: '#b45309',
                        fontSize: 12,
                      }}
                    />
                  )}
                  {models.map((m) => (
                    <Line
                      key={m.key}
                      type="monotone"
                      dataKey={m.key}
                      name={m.short_label}
                      stroke={MODEL_COLORS[m.key]}
                      strokeWidth={m.key === activeModel.key ? 3 : 2}
                      dot={false}
                    />
                  ))}
                  <Line
                    type="monotone"
                    dataKey="invested"
                    name="누적 투입 원금"
                    stroke="#334155"
                    strokeDasharray="5 4"
                    strokeWidth={1.8}
                    dot={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>

            {/* Methodology explanation cards */}
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(auto-fit, minmax(230px, 1fr))',
                gap: '0.65rem',
                marginBlockStart: '0.9rem',
              }}
            >
              {models.map((m) => (
                <div
                  key={`desc-${m.key}`}
                  style={{
                    border: `1px solid ${m.key === activeModel.key ? MODEL_COLORS[m.key] : 'var(--border)'}`,
                    borderRadius: '0.55rem',
                    padding: '0.65rem 0.75rem',
                    background: m.key === activeModel.key ? 'var(--surface)' : 'var(--surface-muted)',
                    fontSize: '0.8rem',
                  }}
                >
                  <div style={{ fontWeight: 700, color: MODEL_COLORS[m.key], marginBlockEnd: '0.2rem' }}>
                    ● {m.label}
                  </div>
                  <p style={{ margin: 0, color: 'var(--text)' }}>{m.methodology}</p>
                </div>
              ))}
            </div>
          </div>
        </div>

        {/* Panel 2: Active Model P10-P50-P90 Fan Chart & Yearly Table */}
        <div
          ref={panelRefs.detail}
          role="tabpanel"
          aria-labelledby={`${uid}-tab-detail`}
          hidden={activeTab !== 'detail' ? ('until-found' as unknown as boolean) : undefined}
        >
          <div className="tabpanel-inner">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.5rem', marginBlockEnd: '0.65rem', flexWrap: 'wrap' }}>
              <strong>
                {portfolioName} — [{activeModel.label}] 연차별 자산 분포
              </strong>
              <span className="badge">{activeModel.data_note}</span>
            </div>

            <div style={{ blockSize: 360, marginBlockEnd: '1rem' }}>
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={activeModel.yearly_projections}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis dataKey="year" tickFormatter={(v: number) => `${v}년`} fontSize={12} />
                  <YAxis fontSize={12} width={88} tickFormatter={(v: number) => formatHumanAmount(v, cur)} />
                  <Tooltip
                    formatter={(val: number, name: string) => [
                      `${formatHumanAmount(val, cur)} (${formatMoneyExact(val, cur)})`,
                      name,
                    ]}
                    labelFormatter={(yr: number) => `${yr}년차`}
                  />
                  <Legend />
                  {s.goal_amount > 0 && (
                    <ReferenceLine
                      y={s.goal_amount}
                      stroke="#b45309"
                      strokeDasharray="6 4"
                      label={{
                        value: `목표 ${formatHumanAmount(s.goal_amount, cur)}`,
                        position: 'insideTopRight',
                        fill: '#b45309',
                        fontSize: 12,
                      }}
                    />
                  )}
                  <Area
                    type="monotone"
                    dataKey="p90"
                    name="낙관적 상위 10% (P90)"
                    stroke="#10b981"
                    fill="#ecfdf5"
                    strokeWidth={1.6}
                  />
                  <Area
                    type="monotone"
                    dataKey="p50"
                    name="기대 중앙값 (P50)"
                    stroke={MODEL_COLORS[activeModel.key]}
                    fill="#dbeafe"
                    strokeWidth={2.6}
                  />
                  <Area
                    type="monotone"
                    dataKey="p10"
                    name="보수적 하위 10% (P10)"
                    stroke="#64748b"
                    fill="#f1f5f9"
                    strokeWidth={1.6}
                  />
                  <Area
                    type="monotone"
                    dataKey="invested"
                    name="누적 투입 원금"
                    stroke="#334155"
                    fill="transparent"
                    strokeDasharray="5 4"
                    strokeWidth={2}
                  />
                </AreaChart>
              </ResponsiveContainer>
            </div>

            <div tabIndex={0} role="region" aria-labelledby={`${uid}-detail-table-cap`} className="table-wrapper">
              <table
                className="data-table"
                style={
                  {
                    '--label-2': '"누적 원금"',
                    '--label-3': '"보수적 (하위 10%)"',
                    '--label-4': '"기대 자산 (중앙값)"',
                    '--label-5': '"낙관적 (상위 10%)"',
                    '--label-6': '"물가반영 실질가치"',
                    '--label-7': '"예상 월 배당금"',
                  } as React.CSSProperties
                }
              >
                <caption id={`${uid}-detail-table-cap`}>
                  [{activeModel.short_label}] 연차별 예상 자산 및 월 배당 현금흐름 상세표
                </caption>
                <thead>
                  <tr>
                    <th scope="col">시점</th>
                    <th scope="col" className="num">누적 원금</th>
                    <th scope="col" className="num">보수적 (P10)</th>
                    <th scope="col" className="num">기대 중앙값 (P50)</th>
                    <th scope="col" className="num">낙관적 (P90)</th>
                    <th scope="col" className="num">실질가치 (P50)</th>
                    <th scope="col" className="num">예상 월 배당</th>
                  </tr>
                </thead>
                <tbody>
                  {activeModel.yearly_projections.map((pt) => (
                    <tr key={pt.year}>
                      <th scope="row">{pt.year === 0 ? '현재 (0년)' : `${pt.year}년 후`}</th>
                      <td className="num">{formatHumanAmount(pt.invested, cur)}</td>
                      <td className="num">{formatHumanAmount(pt.p10, cur)}</td>
                      <td className="num text-pos">
                        <strong>{formatHumanAmount(pt.p50, cur)}</strong>
                      </td>
                      <td className="num">{formatHumanAmount(pt.p90, cur)}</td>
                      <td className="num">{formatHumanAmount(pt.real_p50, cur)}</td>
                      <td className="num">{formatHumanAmount(pt.est_monthly_dividend_p50, cur)}/월</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>

        {/* Panel 3: Retirement / FIRE Lifecycle Comparison */}
        <div
          ref={panelRefs.retirement}
          role="tabpanel"
          aria-labelledby={`${uid}-tab-retirement`}
          hidden={activeTab !== 'retirement' ? ('until-found' as unknown as boolean) : undefined}
        >
          <div className="tabpanel-inner">
            {!activeModel.retirement ? (
              <div style={{ padding: '1.25rem', textAlign: 'center', background: 'var(--surface-muted)', borderRadius: '0.6rem' }}>
                <h4 style={{ margin: '0 0 0.4rem', fontSize: '1rem' }}>
                  적립 종료 후 은퇴 인출(FIRE) 생존 확률 시뮬레이션
                </h4>
                <p style={{ margin: '0 0 0.9rem', fontSize: '0.86rem', color: 'var(--text-muted)' }}>
                  {s.horizon_years}년 동안 자산을 모은 뒤 매월 원하는 생활비를 인출할 때, 정규분포·블록 부트스트랩·팻테일 국면전환·초반 폭락
                  각 모델에서 자산이 고갈되지 않고 끝까지 버티는 성공 확률을 비교합니다.
                </p>
                <button type="button" className="btn btn-primary" onClick={onQuickEnableRetirement}>
                  은퇴 인출(FIRE) 시뮬레이션 켜고 바로 비교하기
                </button>
              </div>
            ) : (
              <>
                <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: '0.6rem', marginBlockEnd: '0.75rem' }}>
                  <div>
                    <strong>
                      적립 {s.horizon_years}년 + 은퇴 인출 {activeModel.retirement.retirement_years}년 (총{' '}
                      {s.horizon_years + activeModel.retirement.retirement_years}년 생애주기)
                    </strong>
                    <div style={{ fontSize: '0.8rem', color: 'var(--text-muted)' }}>
                      현재가치 월 <strong>{formatHumanAmount(activeModel.retirement.monthly_withdrawal_real, cur)}</strong> 인출 (은퇴 첫해 명목{' '}
                      {formatHumanAmount(activeModel.retirement.first_year_monthly_withdrawal_nominal, cur)}/월)
                    </div>
                  </div>
                  <fieldset className="radio-fieldset" style={{ margin: 0, padding: '0.35rem 0.65rem' }}>
                    <legend className="visually-hidden">생애주기 비교 분위수</legend>
                    <div className="radio-group" style={{ margin: 0 }}>
                      <label className="radio-item">
                        <input
                          type="radio"
                          name={`${uid}-life-metric`}
                          value="p50"
                          checked={lifecycleMetric === 'p50'}
                          onChange={() => setLifecycleMetric('p50')}
                        />
                        중앙값 (P50) 경로
                      </label>
                      <label className="radio-item">
                        <input
                          type="radio"
                          name={`${uid}-life-metric`}
                          value="p10"
                          checked={lifecycleMetric === 'p10'}
                          onChange={() => setLifecycleMetric('p10')}
                        />
                        하위 10% (P10 · 고갈 위험 점검)
                      </label>
                    </div>
                  </fieldset>
                </div>

                <div style={{ blockSize: 360, marginBlockEnd: '1rem' }}>
                  <ResponsiveContainer width="100%" height="100%">
                    <LineChart data={lifecycleChartData}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                      <XAxis dataKey="year" tickFormatter={(v: number) => `${v}년`} fontSize={12} />
                      <YAxis fontSize={12} width={88} tickFormatter={(v: number) => formatHumanAmount(v, cur)} />
                      <Tooltip
                        formatter={(val: number, name: string) => [
                          `${formatHumanAmount(val, cur)} (${formatMoneyExact(val, cur)})`,
                          name,
                        ]}
                        labelFormatter={(yr: number) =>
                          yr <= s.horizon_years ? `${yr}년차 (적립기)` : `${yr}년차 (은퇴 ${yr - s.horizon_years}년차)`
                        }
                      />
                      <Legend />
                      <ReferenceLine
                        x={s.horizon_years}
                        stroke="#0f172a"
                        strokeDasharray="4 3"
                        label={{
                          value: `은퇴·인출 시작 (${s.horizon_years}년)`,
                          position: 'insideTopLeft',
                          fill: '#0f172a',
                          fontSize: 12,
                        }}
                      />
                      {models.map((m) => (
                        <Line
                          key={`life-${m.key}`}
                          type="monotone"
                          dataKey={m.key}
                          name={m.short_label}
                          stroke={MODEL_COLORS[m.key]}
                          strokeWidth={m.key === activeModel.key ? 3 : 2}
                          dot={false}
                        />
                      ))}
                    </LineChart>
                  </ResponsiveContainer>
                </div>

                <div tabIndex={0} role="region" aria-labelledby={`${uid}-fire-table-cap`} className="table-wrapper">
                  <table
                    className="data-table"
                    style={
                      {
                        '--label-2': '"은퇴 생존 성공률"',
                        '--label-3': '"고갈 확률"',
                        '--label-4': '"90% 생존 안전 월 인출"',
                        '--label-5': '"은퇴 종료 잔여(P50)"',
                        '--label-6': '"잔여 실질가치"',
                        '--label-7': '"고갈 시 중앙 연차"',
                      } as React.CSSProperties
                    }
                  >
                    <caption id={`${uid}-fire-table-cap`}>
                      4대 모델별 은퇴 인출({activeModel.retirement.retirement_years}년) 생존 확률 및 90% 안전 월 인출 한도 비교
                    </caption>
                    <thead>
                      <tr>
                        <th scope="col">시뮬레이션 모델</th>
                        <th scope="col" className="num">자산 비고갈 생존율</th>
                        <th scope="col" className="num">중도 고갈 확률</th>
                        <th scope="col" className="num">90% 생존 안전 월 인출(현재가치)</th>
                        <th scope="col" className="num">은퇴 종료 잔여(P50)</th>
                        <th scope="col" className="num">잔여 실질가치(P50)</th>
                        <th scope="col" className="num">고갈 시 중앙 시점</th>
                      </tr>
                    </thead>
                    <tbody>
                      {models.map((m) => {
                        const r = m.retirement;
                        if (!r) return null;
                        return (
                          <tr key={`fire-${m.key}`}>
                            <th scope="row">{m.short_label}</th>
                            <td className={`num ${r.survival_prob_pct >= 80 ? 'text-pos' : 'text-neg'}`}>
                              <strong>{r.survival_prob_pct.toFixed(1)}%</strong>
                            </td>
                            <td className="num">{r.depletion_prob_pct.toFixed(1)}%</td>
                            <td className="num">
                              <strong>{formatHumanAmount(r.safe_monthly_withdrawal_90pct, cur)}/월</strong>
                            </td>
                            <td className="num">{formatHumanAmount(r.final_p50, cur)}</td>
                            <td className="num">{formatHumanAmount(r.real_final_p50, cur)}</td>
                            <td className="num">
                              {r.median_depletion_years != null ? `은퇴 후 ${r.median_depletion_years}년차` : '고갈 없음'}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </div>
        </div>
      </section>

      {/* Transparent Quantitative Basis Card */}
      <SimulationBasisCard res={res} />
    </div>
  );
}
