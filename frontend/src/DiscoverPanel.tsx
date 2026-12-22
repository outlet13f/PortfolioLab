import React, { useEffect, useId, useState } from 'react';
import { Award, BookmarkPlus, Compass, PieChart, Search, TrendingUp } from 'lucide-react';
import { api } from './api';
import { MddLabel, ReturnCautionBadge, SuitabilityBlock, returnCaution } from './PresetEvidence';
import type {
  AccountType,
  DiscoverPortfolioItem,
  DiscoverResponse,
  HoldingItem,
  InvestorProfile,
  PortfolioRecord,
  PresetEvidence,
} from './types';

const QUICK_TAGS = [
  '수익률위주',
  '단일ETF올인',
  '순수개별주',
  '연금저축',
  'IRP필수규정',
  'ISA',
  '월배당',
  '올웨더',
  '워런버핏',
  '보글헤드',
  'SCHD',
  '360750',
  'QQQ',
];

const ACCOUNT_LABEL: Record<AccountType, string> = {
  GENERAL: '일반계좌',
  PENSION: '연금저축',
  ISA: 'ISA',
  IRP: '퇴직연금 IRP',
};

const RISK_LABEL: Record<string, string> = {
  CONSERVATIVE: '안정형',
  MODERATE: '균형형',
  AGGRESSIVE: '공격성장형',
  MAX_RETURN: '수익률위주(초고수익)',
};

interface DiscoverPanelProps {
  profile: InvestorProfile;
  holdings: HoldingItem[];
  savedPortfolios: PortfolioRecord[];
  onUpdateProfile: (next: InvestorProfile) => void;
  onOpenInEditor: (rec: PortfolioRecord) => void;
  onOpenInSimulation: (rec: PortfolioRecord) => void;
  onCloneToSaved: (rec: PortfolioRecord) => void;
  evidenceByKey?: Map<string, PresetEvidence>;
}

function toPortfolioRecord(item: DiscoverPortfolioItem): PortfolioRecord {
  return {
    id: item.source === 'SAVED' ? item.saved_id ?? null : null,
    name: item.name,
    description: item.description,
    base_currency: item.base_currency,
    benchmark: item.benchmark,
    rebalance_freq: item.rebalance_freq,
    allocations: item.allocations,
  };
}

export function DiscoverPanel({
  profile,
  holdings,
  savedPortfolios,
  onUpdateProfile,
  onOpenInEditor,
  onOpenInSimulation,
  onCloneToSaved,
  evidenceByKey,
}: DiscoverPanelProps) {
  const id = useId();
  const [query, setQuery] = useState('');
  const [marketFilter, setMarketFilter] = useState<'ALL' | 'KR' | 'US' | 'MIXED'>('ALL');
  const [accountFilter, setAccountFilter] = useState<'ALL' | 'GENERAL' | 'PENSION' | 'ISA' | 'IRP'>('ALL');
  const [riskFilter, setRiskFilter] = useState<'ALL' | 'CONSERVATIVE' | 'MODERATE' | 'AGGRESSIVE' | 'MAX_RETURN'>('ALL');
  const [goalFilter, setGoalFilter] = useState<'ALL' | 'GROWTH' | 'BALANCED' | 'RETIREMENT' | 'DIVIDEND'>('ALL');
  const [sourceFilter, setSourceFilter] = useState<'ALL' | 'CATALOG' | 'SAVED'>('ALL');
  const [sortBy, setSortBy] = useState<'MATCH' | 'DIVIDEND' | 'LOW_RISK' | 'EQUITY_HIGH'>('MATCH');

  const [data, setData] = useState<DiscoverResponse | null>(null);
  const [loading, setLoading] = useState(false);

  const evidenceCount = evidenceByKey?.size ?? 0;

  useEffect(() => {
    const timer = setTimeout(() => {
      setLoading(true);
      api
        .discoverPortfolios({
          query,
          market_filter: marketFilter,
          account_filter: accountFilter,
          risk_filter: riskFilter,
          goal_filter: goalFilter,
          source_filter: sourceFilter,
          sort_by: sortBy,
          profile,
          holdings,
          saved_portfolios: savedPortfolios,
        })
        .then(setData)
        .catch(() => {})
        .finally(() => setLoading(false));
    }, 120);
    return () => clearTimeout(timer);
    // evidenceCount: re-score once backtested MDDs arrive (the server matches on them instead of estimates)
  }, [query, marketFilter, accountFilter, riskFilter, goalFilter, sourceFilter, sortBy, profile, holdings, savedPortfolios, evidenceCount]);

  const renderCard = (item: DiscoverPortfolioItem, highlightTopRank?: number) => {
    const rec = toPortfolioRecord(item);
    return (
      <article
        key={item.key}
        className="proposal-card"
        style={
          highlightTopRank
            ? { borderColor: 'var(--accent)', borderWidth: '2px', background: '#f8fbff' }
            : undefined
        }
      >
        <div>
          <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', gap: '0.35rem' }}>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.3rem', alignItems: 'center' }}>
              {highlightTopRank && (
                <span className="badge" style={{ background: 'var(--accent)', color: '#fff', borderColor: 'var(--accent)' }}>
                  <Award size={12} /> 추천 #{highlightTopRank}
                </span>
              )}
              <span className="badge badge-ok">매칭도 {item.match_score}%</span>
              <span className="badge">{item.guru_or_theme}</span>
            </div>
            <span className="badge">
              {item.market_focus} · {RISK_LABEL[item.risk_level] || item.risk_level}
            </span>
          </div>

          <h3 style={{ margin: '0.55rem 0 0.3rem', fontSize: '1.04rem' }}>{item.name}</h3>
          <p style={{ margin: '0 0 0.65rem', fontSize: '0.84rem', color: 'var(--text-muted)' }}>{item.description}</p>

          {/* Personalized match reasons */}
          {item.match_reasons.length > 0 && (
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.3rem', marginBlockEnd: '0.6rem' }}>
              {item.match_reasons.map((rsn, idx) => (
                <span
                  key={idx}
                  style={{
                    fontSize: '0.75rem',
                    fontWeight: 600,
                    background: 'var(--accent-soft)',
                    color: 'var(--accent-hover)',
                    padding: '0.15rem 0.45rem',
                    borderRadius: '0.35rem',
                  }}
                >
                  ✓ {rsn}
                </span>
              ))}
            </div>
          )}

          {/* Key profile summary metrics */}
          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(2, 1fr)',
              gap: '0.35rem',
              background: 'var(--surface-muted)',
              padding: '0.5rem 0.6rem',
              borderRadius: '0.45rem',
              fontSize: '0.8rem',
              marginBlockEnd: '0.6rem',
            }}
          >
            <div>
              주식/위험: <strong>{item.equity_weight_pct}%</strong>
            </div>
            <div>
              예상배당: <strong className="text-pos">{item.est_dividend_yield_pct.toFixed(2)}%</strong>
            </div>
            <div style={{ gridColumn: '1 / -1' }}>
              <MddLabel ev={evidenceByKey?.get(item.key)} hint={item.expected_mdd_hint_pct} />
            </div>
            {returnCaution(evidenceByKey?.get(item.key)) && (
              <div style={{ gridColumn: '1 / -1' }}>
                <ReturnCautionBadge ev={evidenceByKey?.get(item.key)} />
              </div>
            )}
          </div>

          {evidenceByKey?.get(item.key)?.suitability && (
            <div style={{ marginBlockEnd: '0.55rem' }}>
              <SuitabilityBlock ev={evidenceByKey.get(item.key)} compact />
            </div>
          )}

          {/* Compatible account badges */}
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.28rem', marginBlockEnd: '0.55rem' }}>
            {item.compatible_accounts.map((acc) => (
              <span key={acc} className="badge" style={{ fontSize: '0.72rem' }}>
                {ACCOUNT_LABEL[acc]} 가능
              </span>
            ))}
          </div>

          {/* Constituent allocations */}
          <ul style={{ listStyle: 'none', padding: 0, margin: '0 0 0.6rem', fontSize: '0.82rem' }}>
            {item.allocations.map((a) => (
              <li
                key={a.ticker}
                style={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  paddingBlock: '0.18rem',
                  borderBlockEnd: '1px dashed var(--border)',
                }}
              >
                <span>
                  <strong>{a.ticker}</strong> {a.name}
                </span>
                <strong>{a.weight}%</strong>
              </li>
            ))}
          </ul>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr auto', gap: '0.4rem' }}>
          <button type="button" className="btn btn-primary btn-sm" onClick={() => onOpenInEditor(rec)}>
            <PieChart size={13} /> 편집·백테스트
          </button>
          <button type="button" className="btn btn-sm" onClick={() => onOpenInSimulation(rec)}>
            <TrendingUp size={13} /> 미래 시뮬레이션
          </button>
          {item.source === 'CATALOG' && (
            <button
              type="button"
              className="btn btn-sm"
              title="내 저장 포트폴리오 목록에 복제 저장"
              onClick={() => onCloneToSaved(rec)}
            >
              <BookmarkPlus size={14} />
            </button>
          )}
        </div>
      </article>
    );
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '1.25rem' }}>
      {/* Section 1: Personalized Recommendation Banner */}
      <section className="card" aria-labelledby={`${id}-rec-heading`}>
        <div className="card-title" style={{ flexWrap: 'wrap' }}>
          <span id={`${id}-rec-heading`} style={{ display: 'inline-flex', alignItems: 'center', gap: '0.45rem' }}>
            <Compass size={20} color="#1d4ed8" /> 내 성향 맞춤 TOP 3 추천 포트폴리오
          </span>
          <span style={{ fontSize: '0.82rem', fontWeight: 500, color: 'var(--text-muted)' }}>
            아래 조건을 바꾸면 추천 순위와 매칭 점수가 실시간으로 재계산됩니다
          </span>
        </div>

        {/* Quick Recommendation Criteria Controls */}
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))',
            gap: '0.75rem',
            background: 'var(--surface-muted)',
            padding: '0.85rem',
            borderRadius: '0.55rem',
            marginBlockEnd: '0.5rem',
          }}
        >
          <div>
            <label htmlFor={`${id}-rec-acc`} style={{ fontSize: '0.8rem', fontWeight: 600, display: 'block', marginBlockEnd: '0.2rem' }}>
              내 투자 계좌
            </label>
            <select
              id={`${id}-rec-acc`}
              value={profile.account_type}
              onChange={(e) => onUpdateProfile({ ...profile, account_type: e.target.value as AccountType })}
            >
              <option value="GENERAL">일반 위탁계좌 (한·미 전체)</option>
              <option value="PENSION">연금저축 (국내상장 ETF)</option>
              <option value="ISA">ISA 절세계좌 (국내상장)</option>
              <option value="IRP">퇴직연금 IRP (안전자산 30% 필수)</option>
            </select>
          </div>

          <div>
            <label htmlFor={`${id}-rec-goal`} style={{ fontSize: '0.8rem', fontWeight: 600, display: 'block', marginBlockEnd: '0.2rem' }}>
              투자 목적
            </label>
            <select
              id={`${id}-rec-goal`}
              value={profile.goal}
              onChange={(e) =>
                onUpdateProfile({ ...profile, goal: e.target.value as InvestorProfile['goal'] })
              }
            >
              <option value="BALANCED">균형 자산배분</option>
              <option value="GROWTH">장기 자본성장</option>
              <option value="DIVIDEND">월배당·현금흐름</option>
              <option value="RETIREMENT">노후·은퇴 준비</option>
            </select>
          </div>

          <div>
            <label htmlFor={`${id}-rec-risk`} style={{ fontSize: '0.8rem', fontWeight: 600, display: 'block', marginBlockEnd: '0.2rem' }}>
              위험 성향
            </label>
            <select
              id={`${id}-rec-risk`}
              value={profile.risk_tolerance}
              onChange={(e) => {
                const nextRisk = e.target.value as InvestorProfile['risk_tolerance'];
                onUpdateProfile({
                  ...profile,
                  risk_tolerance: nextRisk,
                  goal: nextRisk === 'MAX_RETURN' && profile.goal === 'BALANCED' ? 'GROWTH' : profile.goal,
                  max_drawdown_limit:
                    nextRisk === 'MAX_RETURN'
                      ? Math.max(profile.max_drawdown_limit, 40)
                      : profile.max_drawdown_limit,
                });
              }}
            >
              <option value="CONSERVATIVE">안정형 (방어 최우선)</option>
              <option value="MODERATE">중립·균형형</option>
              <option value="AGGRESSIVE">적극 성장형</option>
              <option value="MAX_RETURN">수익률 위주 (초고수익 집중)</option>
            </select>
          </div>

          <div>
            <label htmlFor={`${id}-rec-div`} style={{ fontSize: '0.8rem', fontWeight: 600, display: 'block', marginBlockEnd: '0.2rem' }}>
              배당 선호도
            </label>
            <select
              id={`${id}-rec-div`}
              value={profile.dividend_preference}
              onChange={(e) =>
                onUpdateProfile({
                  ...profile,
                  dividend_preference: e.target.value as InvestorProfile['dividend_preference'],
                })
              }
            >
              <option value="LOW">낮음 (성장 재투자 선호)</option>
              <option value="MEDIUM">보통</option>
              <option value="HIGH">높음 (고배당·월배당 선호)</option>
            </select>
          </div>
        </div>

        {data && (
          <div className="proposal-grid">
            {data.top_recommendations.map((item, idx) => renderCard(item, idx + 1))}
          </div>
        )}
      </section>

      {/* Section 2: Full Portfolio Search & Multi-Filter Explorer */}
      <section className="card" aria-labelledby={`${id}-search-heading`}>
        <div className="card-title">
          <span id={`${id}-search-heading`} style={{ display: 'inline-flex', alignItems: 'center', gap: '0.45rem' }}>
            <Search size={19} /> 전략·대가·종목 기반 포트폴리오 통합 검색
          </span>
          <span className="badge">
            {loading ? '검색 중...' : `검색 결과 ${data?.total_count ?? 0}건`}
          </span>
        </div>

        <search>
          <div className="field">
            <label htmlFor={`${id}-q`}>키워드 검색 (포트폴리오명, 투자 대가, 티커, 테마 태그)</label>
            <input
              id={`${id}-q`}
              name="portfolio_query"
              type="search"
              placeholder="예: 올웨더, 워런 버핏, 월배당, IRP, 연금저축, SCHD, 360750, 나스닥..."
              autoCorrect="off"
              autoCapitalize="none"
              spellCheck={false}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>

          <div className="btn-group" style={{ marginBlockEnd: '0.9rem' }}>
            {QUICK_TAGS.map((tag) => (
              <button
                key={tag}
                type="button"
                className="btn btn-sm"
                style={
                  query === tag
                    ? { background: 'var(--accent)', color: '#fff', borderColor: 'var(--accent)' }
                    : undefined
                }
                onClick={() => setQuery((prev) => (prev === tag ? '' : tag))}
              >
                #{tag}
              </button>
            ))}
            {(query ||
              marketFilter !== 'ALL' ||
              accountFilter !== 'ALL' ||
              riskFilter !== 'ALL' ||
              goalFilter !== 'ALL' ||
              sourceFilter !== 'ALL') && (
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => {
                  setQuery('');
                  setMarketFilter('ALL');
                  setAccountFilter('ALL');
                  setRiskFilter('ALL');
                  setGoalFilter('ALL');
                  setSourceFilter('ALL');
                }}
              >
                필터 초기화
              </button>
            )}
          </div>

          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fit, minmax(155px, 1fr))',
              gap: '0.65rem',
              marginBlockEnd: '0.5rem',
            }}
          >
            <div>
              <label htmlFor={`${id}-f-acc`} style={{ fontSize: '0.78rem', fontWeight: 600 }}>
                계좌 호환 필터
              </label>
              <select
                id={`${id}-f-acc`}
                value={accountFilter}
                onChange={(e) => setAccountFilter(e.target.value as typeof accountFilter)}
              >
                <option value="ALL">전체 계좌</option>
                <option value="PENSION">연금저축 가능</option>
                <option value="IRP">퇴직연금 IRP 규정 충족</option>
                <option value="ISA">ISA 가능</option>
              </select>
            </div>

            <div>
              <label htmlFor={`${id}-f-mkt`} style={{ fontSize: '0.78rem', fontWeight: 600 }}>
                상장 시장
              </label>
              <select
                id={`${id}-f-mkt`}
                value={marketFilter}
                onChange={(e) => setMarketFilter(e.target.value as typeof marketFilter)}
              >
                <option value="ALL">전체 시장</option>
                <option value="KR">국내 상장 (KRX)</option>
                <option value="US">미국 직투 (US)</option>
                <option value="MIXED">한·미 혼합</option>
              </select>
            </div>

            <div>
              <label htmlFor={`${id}-f-risk`} style={{ fontSize: '0.78rem', fontWeight: 600 }}>
                위험 수준
              </label>
              <select
                id={`${id}-f-risk`}
                value={riskFilter}
                onChange={(e) => setRiskFilter(e.target.value as typeof riskFilter)}
              >
                <option value="ALL">전체 위험도</option>
                <option value="CONSERVATIVE">안정형</option>
                <option value="MODERATE">균형형</option>
                <option value="AGGRESSIVE">공격성장형</option>
                <option value="MAX_RETURN">수익률 위주 (초고수익)</option>
              </select>
            </div>

            <div>
              <label htmlFor={`${id}-f-goal`} style={{ fontSize: '0.78rem', fontWeight: 600 }}>
                투자 목적
              </label>
              <select
                id={`${id}-f-goal`}
                value={goalFilter}
                onChange={(e) => setGoalFilter(e.target.value as typeof goalFilter)}
              >
                <option value="ALL">전체 목적</option>
                <option value="BALANCED">균형 배분</option>
                <option value="GROWTH">장기 성장</option>
                <option value="DIVIDEND">배당 현금흐름</option>
                <option value="RETIREMENT">노후·연금</option>
              </select>
            </div>

            <div>
              <label htmlFor={`${id}-f-src`} style={{ fontSize: '0.78rem', fontWeight: 600 }}>
                출처 구분
              </label>
              <select
                id={`${id}-f-src`}
                value={sourceFilter}
                onChange={(e) => setSourceFilter(e.target.value as typeof sourceFilter)}
              >
                <option value="ALL">추천 전략 + 내 저장 목록</option>
                <option value="CATALOG">추천 전략 라이브러리 (18종)</option>
                <option value="SAVED">내 저장 포트폴리오만</option>
              </select>
            </div>

            <div>
              <label htmlFor={`${id}-f-sort`} style={{ fontSize: '0.78rem', fontWeight: 600 }}>
                정렬 기준
              </label>
              <select
                id={`${id}-f-sort`}
                value={sortBy}
                onChange={(e) => setSortBy(e.target.value as typeof sortBy)}
              >
                <option value="MATCH">내 성향 매칭 점수순</option>
                <option value="DIVIDEND">예상 배당수익률 높은순</option>
                <option value="LOW_RISK">안정성 (예상 낙폭 낮은순)</option>
                <option value="EQUITY_HIGH">주식 성장 비중 높은순</option>
              </select>
            </div>
          </div>
        </search>

        {data && data.results.length === 0 ? (
          <p style={{ color: 'var(--text-muted)', paddingBlock: '1rem' }}>
            조건에 일치하는 포트폴리오가 없습니다. 검색어나 계좌/시장 필터를 완화해 보세요.
          </p>
        ) : (
          <div className="proposal-grid">
            {data?.results.map((item) => renderCard(item))}
          </div>
        )}
      </section>
    </div>
  );
}
