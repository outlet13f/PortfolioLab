import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Pie,
  PieChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {
  BookOpen,
  Bot,
  Calculator,
  Compass,
  Download,
  FolderOpen,
  Laptop,
  Lock,
  PieChart as PieIcon,
  Plus,
  RefreshCw,
  Save,
  ShieldCheck,
  Sparkles,
  Terminal,
  Trash2,
  TrendingUp,
  Unlock,
  Upload,
  Wallet,
} from 'lucide-react';
import { api } from './api';
import { userData, type StorageMode } from './userData';
import { ClientCliModal, useDialogLightDismiss } from './ClientCliModal';
import { DiscoverPanel } from './DiscoverPanel';
import { PresetEvidencePanel } from './PresetEvidence';
import { SavedPortfoliosModal } from './SavedPortfoliosModal';
import { SimulationComparePanel } from './SimulationComparePanel';
import { TossBrokerModal } from './TossBrokerModal';
import { MoneyInput, formatHumanAmount } from './MoneyInput';
import type {
  AIDesignResponse,
  AIPromptResponse,
  AIProviderType,
  AccountType,
  AllocationItem,
  BacktestResponse,
  PairedBridge,
  CurrencyCode,
  HealthStatus,
  HoldingItem,
  InstrumentInfo,
  InterviewMessage,
  InvestorProfile,
  LocalhostBridgeHealth,
  PortfolioImportMode,
  PortfolioProposal,
  PortfolioRecord,
  PresetEvidence,
  RebalanceFreq,
  RebalanceResponse,
  SimulationModelKey,
  SimulationResponse,
} from './types';

const CHART_COLORS = ['#1d4ed8', '#047857', '#b45309', '#7c3aed', '#be123c', '#0e7490', '#4d7c0f', '#4338ca'];

const FALLBACK_GEMINI_MODELS = [
  { value: 'gemini-3-flash', label: 'gemini-3-flash (추천 · 빠름)' },
  { value: 'gemini-3-pro', label: 'gemini-3-pro (고성능 심층 설계)' },
  { value: 'gemini-3-flash-preview', label: 'gemini-3-flash-preview' },
  { value: 'gemini-3-pro-preview', label: 'gemini-3-pro-preview' },
  { value: 'gemini-2.5-pro', label: 'gemini-2.5-pro' },
  { value: 'gemini-2.5-flash', label: 'gemini-2.5-flash' },
  { value: 'gemini-2.5-flash-lite', label: 'gemini-2.5-flash-lite (초경량)' },
  { value: '', label: 'CLI 기본 모델 (자동)' },
];

const FALLBACK_CLAUDE_MODELS = [
  { value: 'sonnet', label: 'sonnet (추천 · 균형형)' },
  { value: 'opus', label: 'opus (고성능 심층 추론)' },
  { value: 'haiku', label: 'haiku (초고속 응답)' },
  { value: 'fable', label: 'fable (최신 별칭)' },
  { value: '', label: 'CLI 기본 모델 (자동)' },
];

const DEFAULT_PROFILE: InvestorProfile = {
  goal: 'BALANCED',
  horizon_years: 10,
  risk_tolerance: 'MODERATE',
  max_drawdown_limit: 18,
  initial_capital: 20_000_000,
  monthly_contribution: 1_000_000,
  base_currency: 'KRW',
  market_preference: 'MIXED',
  account_type: 'GENERAL',
  dividend_preference: 'MEDIUM',
  notes: '',
};

const INITIAL_ALLOCATIONS: AllocationItem[] = [
  {
    ticker: '360750',
    name: 'TIGER 미국S&P500',
    market: 'KR',
    currency: 'KRW',
    asset_class: 'US_EQUITY',
    weight: 35,
    rationale: '미국 대형주 장기 복리 성장 코어',
  },
  {
    ticker: '458730',
    name: 'TIGER 미국배당다우존스',
    market: 'KR',
    currency: 'KRW',
    asset_class: 'US_EQUITY',
    weight: 25,
    rationale: '배당성장 월배당 현금흐름',
  },
  {
    ticker: '305080',
    name: 'TIGER 미국채10년선물',
    market: 'KR',
    currency: 'KRW',
    asset_class: 'BOND',
    weight: 20,
    rationale: '증시 급락 시 달러+국채 이중 쿠션',
  },
  {
    ticker: '411060',
    name: 'ACE KRX금현물',
    market: 'KR',
    currency: 'KRW',
    asset_class: 'GOLD_COMMODITY',
    weight: 10,
    rationale: '인플레이션·통화가치 하락 방어',
  },
  {
    ticker: '459580',
    name: 'KODEX CD금리액티브(합성)',
    market: 'KR',
    currency: 'KRW',
    asset_class: 'CASH_SHORT',
    weight: 10,
    rationale: '파킹형 복리 금리 및 리밸런싱 실탄',
  },
];

const BRIDGE_STORAGE_KEY = 'portfoliolab.bridge.v1';

function formatMoney(val: number, currency: CurrencyCode): string {
  const sym = currency === 'KRW' ? '₩' : '$';
  const digits = currency === 'KRW' ? 0 : 2;
  return `${sym}${val.toLocaleString('ko-KR', { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
}

export default function App() {
  const baseId = useId();
  const [activePage, setActivePage] = useState<'discover' | 'ai' | 'dashboard' | 'rebalance' | 'simulate'>('dashboard');

  // Global status
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [statusMsg, setStatusMsg] = useState<{ type: 'info' | 'error'; text: string } | null>(null);

  // Portfolio state
  const [portfolioId, setPortfolioId] = useState<number | null>(null);
  const [portfolioName, setPortfolioName] = useState('나만의 올라운더 자산배분');
  const [portfolioDesc, setPortfolioDesc] = useState('S&P500·배당성장·미국채·금·단기금리 균형 포트폴리오');
  const [baseCurrency, setBaseCurrency] = useState<CurrencyCode>('KRW');
  const [benchmark, setBenchmark] = useState('360750');
  const [rebalanceFreq, setRebalanceFreq] = useState<RebalanceFreq>('QUARTERLY');
  const [lookbackYears, setLookbackYears] = useState(5);
  const [initialCapital, setInitialCapital] = useState(20_000_000);
  const [monthlyContribution, setMonthlyContribution] = useState(500_000);
  const [allocations, setAllocations] = useState<AllocationItem[]>(INITIAL_ALLOCATIONS);
  const [lockedTickers, setLockedTickers] = useState<Record<string, boolean>>({});

  // Backtest & Chart Tabs
  const [backtest, setBacktest] = useState<BacktestResponse | null>(null);
  const [btLoading, setBtLoading] = useState(false);
  const [activeChartTab, setActiveChartTab] = useState<'equity' | 'drawdown' | 'annual' | 'corr'>('equity');

  // Ticker search (Dashboard & Holdings)
  const [searchQuery, setSearchQuery] = useState('');
  const [searchResults, setSearchResults] = useState<InstrumentInfo[]>([]);
  const [holdingQuery, setHoldingQuery] = useState('');
  const [holdingSearchResults, setHoldingSearchResults] = useState<InstrumentInfo[]>([]);

  // AI Architect state
  const [profile, setProfile] = useState<InvestorProfile>(DEFAULT_PROFILE);
  const [aiProvider, setAiProvider] = useState<AIProviderType>('auto');
  const [geminiModelChoice, setGeminiModelChoice] = useState('gemini-3-flash');
  const [customGeminiModel, setCustomGeminiModel] = useState('');
  const [claudeModelChoice, setClaudeModelChoice] = useState('sonnet');
  const [customClaudeModel, setCustomClaudeModel] = useState('');
  const [chatInput, setChatInput] = useState('');
  const [messages, setMessages] = useState<InterviewMessage[]>([
    {
      role: 'assistant',
      content:
        '안녕하세요! 좌측 투자 성향 프로필을 설정하거나 원하시는 조건(예: "연금저축 계좌용 월배당 위주로 짜줘", "미국 직투로 하락장 -15% 이내 방어형 원해")을 입력해 주세요.',
    },
  ]);
  const [aiResult, setAiResult] = useState<AIDesignResponse | null>(null);
  const [aiLoading, setAiLoading] = useState(false);

  // Visitor PC CLI Bridge & Manual Terminal Paste state
  const [localBridge, setLocalBridge] = useState<LocalhostBridgeHealth | null>(null);
  const [pairedBridge, setPairedBridge] = useState<PairedBridge | null>(null);
  const [pairingNumber, setPairingNumber] = useState<string | null>(null);
  const [bridgeChecking, setBridgeChecking] = useState(false);
  const [cliModalTab, setCliModalTab] = useState<'bridge' | 'paste'>('bridge');
  const [promptBundle, setPromptBundle] = useState<AIPromptResponse | null>(null);
  const [promptLoading, setPromptLoading] = useState(false);

  // Holdings & Rebalance state
  const [holdings, setHoldings] = useState<HoldingItem[]>([]);
  const [additionalCash, setAdditionalCash] = useState(1_000_000);
  const [buyOnly, setBuyOnly] = useState(false);
  const [fractionalUs, setFractionalUs] = useState(false);
  const [rebalanceRes, setRebalanceRes] = useState<RebalanceResponse | null>(null);
  const [rebLoading, setRebLoading] = useState(false);

  // Future Monte Carlo & Multi-Model Simulation state
  const [simTargetKey, setSimTargetKey] = useState<string>('current');
  const [simHorizonYears, setSimHorizonYears] = useState(10);
  const [simContribGrowthPct, setSimContribGrowthPct] = useState(0);
  const [simInflationPct, setSimInflationPct] = useState(2.5);
  const [simGoalAmount, setSimGoalAmount] = useState(300_000_000);
  const [simPrimaryModel, setSimPrimaryModel] = useState<SimulationModelKey>('GBM');
  const [simEnableRetirement, setSimEnableRetirement] = useState(false);
  const [simRetirementYears, setSimRetirementYears] = useState(25);
  const [simMonthlyWithdrawal, setSimMonthlyWithdrawal] = useState(2_500_000);
  const [simWithdrawalInflAdj, setSimWithdrawalInflAdj] = useState(true);
  const [simulationRes, setSimulationRes] = useState<SimulationResponse | null>(null);
  const [simLoading, setSimLoading] = useState(false);
  const lastSimulatedSigRef = useRef<string>('');

  // Saved portfolios & presets & report modal
  const [presets, setPresets] = useState<PortfolioRecord[]>([]);
  const [presetEvidence, setPresetEvidence] = useState<PresetEvidence[]>([]);
  const [evidenceLoading, setEvidenceLoading] = useState(true);
  const [savedPortfolios, setSavedPortfolios] = useState<PortfolioRecord[]>([]);
  const [storageMode, setStorageMode] = useState<StorageMode | null>(null);
  const [reportMarkdown, setReportMarkdown] = useState('');
  const [reportHtml, setReportHtml] = useState('');
  const reportFrameRef = useRef<HTMLIFrameElement | null>(null);

  const presetDialogRef = useRef<HTMLDialogElement | null>(null);
  const savedDialogRef = useRef<HTMLDialogElement | null>(null);
  const reportDialogRef = useRef<HTMLDialogElement | null>(null);
  const cliDialogRef = useRef<HTMLDialogElement | null>(null);
  const tossDialogRef = useRef<HTMLDialogElement | null>(null);
  const [tossModalTab, setTossModalTab] = useState<'execute' | 'sync' | 'orders'>('execute');
  useDialogLightDismiss(presetDialogRef);
  useDialogLightDismiss(reportDialogRef);

  const panelRefs = {
    equity: useRef<HTMLDivElement | null>(null),
    drawdown: useRef<HTMLDivElement | null>(null),
    annual: useRef<HTMLDivElement | null>(null),
    corr: useRef<HTMLDivElement | null>(null),
  };

  // Sync `hidden="until-found"` and `beforematch` per `modern-web-guidance: tabs`
  useEffect(() => {
    const keys: Array<'equity' | 'drawdown' | 'annual' | 'corr'> = ['equity', 'drawdown', 'annual', 'corr'];
    const cleanups: Array<() => void> = [];
    for (const key of keys) {
      const el = panelRefs[key].current;
      if (!el) continue;
      if (key === activeChartTab) {
        el.removeAttribute('hidden');
      } else {
        el.setAttribute('hidden', 'until-found');
      }
      const onMatch = () => setActiveChartTab(key);
      el.addEventListener('beforematch', onMatch);
      cleanups.push(() => el.removeEventListener('beforematch', onMatch));
    }
    return () => cleanups.forEach((fn) => fn());
  }, [activeChartTab]);

  const probeLocalhostCli = useCallback(async () => {
    setBridgeChecking(true);
    try {
      const detected = await api.probeLocalhostBridge();
      setLocalBridge(detected);
    } finally {
      setBridgeChecking(false);
    }
  }, []);

  const forgetPairing = useCallback(() => {
    setPairedBridge(null);
    try {
      window.localStorage.removeItem(BRIDGE_STORAGE_KEY);
    } catch {
      // ignore
    }
  }, []);

  /** Update the state of a PC that already approved this browser */
  const refreshPairing = useCallback(
    async (code: string, token: string) => {
      setBridgeChecking(true);
      try {
        const status = await api.getBridgeStatus(code, token);
        if (status.paired) {
          setPairedBridge({ ...status, token });
        } else {
          forgetPairing();
          setStatusMsg({ type: 'info', text: '내 PC 연결이 만료되었습니다. 필요하면 터미널의 연결 코드로 다시 연결해 주세요.' });
        }
      } catch {
        // e.g. the server is waking up: keep the pairing for next time
      } finally {
        setBridgeChecking(false);
      }
    },
    [forgetPairing],
  );

  /** Ask the person at the PC to approve this browser */
  const connectPairingCode = useCallback(async (code: string) => {
    const confirmNumber = String(1000 + (window.crypto.getRandomValues(new Uint32Array(1))[0] % 9000));
    setBridgeChecking(true);
    try {
      const { found, online } = await api.getBridgeStatus(code);
      if (!online) {
        throw new Error(
          found
            ? '내 PC 브리지 응답이 끊어졌습니다. 터미널에서 브리지가 실행 중인지 확인해 주세요.'
            : '연결 코드를 찾을 수 없습니다. 내 PC 터미널에 표시된 코드를 확인해 주세요.',
        );
      }
      setPairingNumber(confirmNumber);
      const token = await api.pairBridge(code, confirmNumber);
      const status = await api.getBridgeStatus(code, token);
      setPairedBridge({ ...status, token });
      try {
        window.localStorage.setItem(BRIDGE_STORAGE_KEY, JSON.stringify({ code: status.code, token }));
      } catch {
        // ignore storage quota/privacy errors
      }
      setStatusMsg({ type: 'info', text: `내 PC 브리지(${status.platform})가 연결되었습니다.` });
    } finally {
      setPairingNumber(null);
      setBridgeChecking(false);
    }
  }, []);

  const disconnectPairing = useCallback(() => {
    if (pairedBridge) void api.unpairBridge(pairedBridge.code, pairedBridge.token).catch(() => {});
    forgetPairing();
    setStatusMsg({ type: 'info', text: '내 PC 페어링 연결을 해제했습니다.' });
  }, [pairedBridge, forgetPairing]);

  // Measured preset evidence is computed in the background on the server: poll until ready.
  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let attempts = 0;
    const load = () => {
      api
        .getPresetEvidence()
        .then((res) => {
          if (cancelled) return;
          if (res.items.length > 0) setPresetEvidence(res.items);
          if (res.status === 'computing' && attempts++ < 40) {
            timer = setTimeout(load, 4000);
          } else {
            setEvidenceLoading(false);
          }
        })
        .catch(() => {
          if (!cancelled) setEvidenceLoading(false);
        });
    };
    load();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, []);

  const evidenceByPresetId = useMemo(() => new Map(presetEvidence.map((e) => [e.preset_id, e])), [presetEvidence]);
  const evidenceByKey = useMemo(() => new Map(presetEvidence.map((e) => [`preset:${e.key}`, e])), [presetEvidence]);

  const fxRate = health?.fx_usdkrw || 1380;

  const switchWorkspaceCurrency = useCallback(
    (nextCur: CurrencyCode) => {
      setBaseCurrency((prevCur) => {
        if (nextCur === prevCur) return prevCur;
        setInitialCapital((prev) =>
          nextCur === 'USD'
            ? Math.max(100, Math.round(prev / fxRate))
            : Math.round((prev * fxRate) / 10000) * 10000,
        );
        setMonthlyContribution((prev) =>
          nextCur === 'USD'
            ? Math.round(prev / fxRate)
            : Math.round((prev * fxRate) / 10000) * 10000,
        );
        setAdditionalCash((prev) =>
          nextCur === 'USD'
            ? Math.round(prev / fxRate)
            : Math.round((prev * fxRate) / 10000) * 10000,
        );
        setSimGoalAmount((prev) =>
          nextCur === 'USD'
            ? Math.max(1000, Math.round(prev / fxRate))
            : Math.round((prev * fxRate) / 10000) * 10000,
        );
        setSimMonthlyWithdrawal((prev) =>
          nextCur === 'USD'
            ? Math.max(100, Math.round(prev / fxRate))
            : Math.round((prev * fxRate) / 10000) * 10000,
        );
        return nextCur;
      });
    },
    [fxRate],
  );

  const switchProfileCurrency = useCallback(
    (nextCur: CurrencyCode) => {
      setProfile((prev) => {
        if (prev.base_currency === nextCur) return prev;
        return {
          ...prev,
          base_currency: nextCur,
          initial_capital:
            nextCur === 'USD'
              ? Math.round(prev.initial_capital / fxRate)
              : Math.round((prev.initial_capital * fxRate) / 10000) * 10000,
          monthly_contribution:
            nextCur === 'USD'
              ? Math.round(prev.monthly_contribution / fxRate)
              : Math.round((prev.monthly_contribution * fxRate) / 10000) * 10000,
        };
      });
    },
    [fxRate],
  );

  const executeBacktest = useCallback(
    async (targetAllocs = allocations, overrideCurrency?: CurrencyCode, forceRefresh = false) => {
      if (targetAllocs.length === 0) return;
      setBtLoading(true);
      setStatusMsg(null);
      try {
        const res = await api.runBacktest({
          allocations: targetAllocs,
          lookback_years: lookbackYears,
          initial_capital: initialCapital,
          monthly_contribution: monthlyContribution,
          base_currency: overrideCurrency ?? baseCurrency,
          rebalance_freq: rebalanceFreq,
          benchmark,
          force_refresh: forceRefresh,
        });
        setBacktest(res);
        if (forceRefresh) {
          setHealth((prev) => (prev ? { ...prev, fx_usdkrw: res.fx_rate_used } : prev));
          setStatusMsg({
            type: 'info',
            text: `12시간 캐시를 건너뛰고 최신 증시 시세(기준일 ${res.portfolio_metrics.end_date}) 및 환율(${res.fx_rate_used.toLocaleString()}원)을 새로 받아와 백테스트를 갱신했습니다.`,
          });
        }
      } catch (err) {
        setStatusMsg({ type: 'error', text: err instanceof Error ? err.message : '백테스트 오류' });
      } finally {
        setBtLoading(false);
      }
    },
    [allocations, lookbackYears, initialCapital, monthlyContribution, baseCurrency, rebalanceFreq, benchmark],
  );

  // Run initial backtest on first mount
  useEffect(() => {
    executeBacktest(INITIAL_ALLOCATIONS);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Initial load + visitor PC CLI auto-discovery. Comes after the initial backtest, which clears the status message.
  useEffect(() => {
    api.getHealth().then(setHealth).catch(() => {});
    api.getPresets().then(setPresets).catch(() => {});
    const showLoadError = (err: unknown) =>
      setStatusMsg({ type: 'error', text: err instanceof Error ? err.message : '저장된 데이터를 불러오지 못했습니다.' });
    userData.mode().then(setStorageMode).catch(() => {});
    userData.listPortfolios().then(setSavedPortfolios).catch(showLoadError);
    userData.getHoldings().then(setHoldings).catch(showLoadError);

    void api.probeLocalhostBridge().then((detected) => {
      if (detected) setLocalBridge(detected);
    });

    const params = new URLSearchParams(window.location.search);
    if (params.has('bridge')) {
      // Never use a code from a link: it could be someone else's PC, which would then receive this visitor's data
      setActivePage('ai');
      setStatusMsg({ type: 'info', text: '안전을 위해 링크로는 연결하지 않습니다. 내 PC 터미널에 표시된 연결 코드를 직접 입력해 주세요.' });
      params.delete('bridge');
      const nextSearch = params.toString();
      const nextUrl = `${window.location.pathname}${nextSearch ? `?${nextSearch}` : ''}${window.location.hash}`;
      window.history.replaceState({}, '', nextUrl);
    }
    try {
      window.localStorage.removeItem('portfoliolab_bridge_code'); // from before browsers needed approval
      const saved = JSON.parse(window.localStorage.getItem(BRIDGE_STORAGE_KEY) ?? 'null');
      if (saved?.code && saved?.token) void refreshPairing(String(saved.code), String(saved.token));
    } catch {
      // ignore
    }
  }, [refreshPairing]);

  // Debounced instrument search
  useEffect(() => {
    if (!searchQuery.trim()) {
      setSearchResults([]);
      return;
    }
    const timer = setTimeout(() => {
      api.searchInstruments(searchQuery).then(setSearchResults).catch(() => setSearchResults([]));
    }, 180);
    return () => clearTimeout(timer);
  }, [searchQuery]);

  useEffect(() => {
    if (!holdingQuery.trim()) {
      setHoldingSearchResults([]);
      return;
    }
    const timer = setTimeout(() => {
      api.searchInstruments(holdingQuery).then(setHoldingSearchResults).catch(() => setHoldingSearchResults([]));
    }, 180);
    return () => clearTimeout(timer);
  }, [holdingQuery]);

  const totalWeight = useMemo(
    () => Math.round(allocations.reduce((acc, item) => acc + item.weight, 0) * 100) / 100,
    [allocations],
  );

  const handleWeightChange = (ticker: string, newWeight: number) => {
    const clamped = Math.max(0, Math.min(100, Number.isFinite(newWeight) ? newWeight : 0));
    setAllocations((prev) => prev.map((a) => (a.ticker === ticker ? { ...a, weight: clamped } : a)));
  };

  const normalizeWeights = () => {
    setAllocations((prev) => {
      if (prev.length === 0) return prev;
      let lockedSum = 0;
      const unlocked: AllocationItem[] = [];
      for (const a of prev) {
        if (lockedTickers[a.ticker]) lockedSum += a.weight;
        else unlocked.push(a);
      }
      const rem = Math.max(0, 100 - lockedSum);
      const unlockedSum = unlocked.reduce((s, a) => s + a.weight, 0);
      const next = prev.map((a) => {
        if (lockedTickers[a.ticker]) return a;
        const w = unlockedSum > 0 ? (a.weight / unlockedSum) * rem : rem / Math.max(1, unlocked.length);
        return { ...a, weight: Math.round(w * 100) / 100 };
      });
      const sumAll = next.reduce((s, a) => s + a.weight, 0);
      const diff = Math.round((100 - sumAll) * 100) / 100;
      if (Math.abs(diff) > 0) {
        const targetIdx = next.findIndex((a) => !lockedTickers[a.ticker]);
        if (targetIdx >= 0) {
          next[targetIdx] = { ...next[targetIdx], weight: Math.round((next[targetIdx].weight + diff) * 100) / 100 };
        }
      }
      return next;
    });
  };

  const handleOptimize = async (method: 'EQUAL' | 'INVERSE_VOL' | 'MAX_SHARPE' | 'MIN_VOL' | 'MAX_RETURN') => {
    if (allocations.length === 0) return;
    setBtLoading(true);
    try {
      const lockedMap: Record<string, number> = {};
      for (const a of allocations) {
        if (lockedTickers[a.ticker]) lockedMap[a.ticker] = a.weight;
      }
      const optimized = await api.optimizeWeights({
        allocations,
        method,
        lookback_years: lookbackYears,
        base_currency: baseCurrency,
        locked_tickers: lockedMap,
      });
      setAllocations(optimized);
      await executeBacktest(optimized);
      setStatusMsg({ type: 'info', text: `정량 비중 최적화(${method}) 및 백테스트가 반영되었습니다.` });
    } catch (err) {
      setStatusMsg({ type: 'error', text: err instanceof Error ? err.message : '최적화 실패' });
      setBtLoading(false);
    }
  };

  const addInstrumentToPortfolio = (inst: InstrumentInfo) => {
    setSearchQuery('');
    setSearchResults([]);
    if (allocations.some((a) => a.ticker === inst.ticker)) {
      setStatusMsg({ type: 'info', text: `${inst.ticker} 종목은 이미 포트폴리오에 포함되어 있습니다.` });
      return;
    }
    setAllocations((prev) => [
      ...prev,
      {
        ticker: inst.ticker,
        name: inst.name,
        market: inst.market,
        currency: inst.currency,
        asset_class: inst.asset_class,
        weight: 10,
        rationale: inst.description,
      },
    ]);
  };

  const removeAllocation = (ticker: string) => {
    setAllocations((prev) => prev.filter((a) => a.ticker !== ticker));
  };

  const loadPortfolioRecord = (rec: PortfolioRecord) => {
    const isSavedUserPortfolio = Boolean(rec.id && rec.id > 0);
    setPortfolioId(isSavedUserPortfolio ? rec.id! : null);
    setPortfolioName(rec.name);
    setPortfolioDesc(rec.description);
    // Keep user's current currency (KRW by default) for presets/catalog so KRW units never disappear unexpectedly
    const nextCur = isSavedUserPortfolio ? rec.base_currency : baseCurrency;
    if (nextCur !== baseCurrency) {
      switchWorkspaceCurrency(nextCur);
    }
    setBenchmark(rec.benchmark);
    setRebalanceFreq(rec.rebalance_freq);
    setAllocations(rec.allocations);
    setLockedTickers({});
    presetDialogRef.current?.close();
    savedDialogRef.current?.close();
    setSimTargetKey('current');
    setActivePage('dashboard');
    executeBacktest(rec.allocations, nextCur);
  };

  const loadProposalIntoEditor = (prop: PortfolioProposal) => {
    setPortfolioId(null);
    setPortfolioName(prop.title);
    setPortfolioDesc(prop.summary);
    setBaseCurrency(profile.base_currency);
    setBenchmark(prop.benchmark);
    setRebalanceFreq(prop.rebalance_freq);
    setInitialCapital(profile.initial_capital);
    setMonthlyContribution(profile.monthly_contribution);
    setAllocations(prop.allocations);
    setLockedTickers({});
    setSimTargetKey('current');
    setActivePage('dashboard');
    executeBacktest(prop.allocations);
    setStatusMsg({ type: 'info', text: `'${prop.title}' 초안을 편집기로 불러왔습니다.` });
  };

  const handleSavePortfolio = async () => {
    try {
      const saved = await userData.savePortfolio({
        id: portfolioId,
        name: portfolioName,
        description: portfolioDesc,
        base_currency: baseCurrency,
        benchmark,
        rebalance_freq: rebalanceFreq,
        allocations,
        profile,
      });
      setPortfolioId(saved.id ?? null);
      const list = await userData.listPortfolios();
      setSavedPortfolios(list);
      setStatusMsg({ type: 'info', text: `'${saved.name}' 포트폴리오가 ${storageMode === 'browser' ? '이 브라우저' : '로컬 DB'}에 저장되었습니다.` });
    } catch (err) {
      setStatusMsg({ type: 'error', text: err instanceof Error ? err.message : '저장 실패' });
    }
  };

  const handleOpenReport = async () => {
    try {
      const activeSimModel = simulationRes?.model_comparisons?.find((m) => m.key === simPrimaryModel);
      const simForReport =
        simulationRes && activeSimModel
          ? {
              ...simulationRes,
              primary_model: activeSimModel.key,
              summary: activeSimModel.summary,
              yearly_projections: activeSimModel.yearly_projections,
              retirement: activeSimModel.retirement ?? null,
            }
          : simulationRes;
      const payload = {
        portfolio: {
          id: portfolioId,
          name: portfolioName,
          description: portfolioDesc,
          base_currency: baseCurrency,
          benchmark,
          rebalance_freq: rebalanceFreq,
          allocations,
        },
        backtest,
        rebalance: rebalanceRes,
        simulation: simForReport,
      };
      const [md, html] = await Promise.all([api.exportMarkdown(payload), api.exportHtml(payload)]);
      setReportMarkdown(md);
      setReportHtml(html);
      reportDialogRef.current?.showModal();
    } catch (err) {
      setStatusMsg({ type: 'error', text: err instanceof Error ? err.message : '리포트 생성 실패' });
    }
  };

  const reportFileBase = `${portfolioName.trim().replace(/[\\/:*?"<>|\s]+/g, '_') || 'portfolio'}_계획서`;

  const downloadHtmlFile = () => {
    const blob = new Blob([reportHtml], { type: 'text/html;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${reportFileBase}.html`;
    a.click();
    URL.revokeObjectURL(url);
  };

  // Prints only the plan (not the app) — the browser's print dialog offers "Save as PDF".
  const printReportAsPdf = () => {
    const win = reportFrameRef.current?.contentWindow;
    if (!win) return;
    win.focus();
    win.print();
  };

  const downloadMarkdownFile = () => {
    const blob = new Blob([reportMarkdown], { type: 'text/markdown;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${reportFileBase}.md`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const resolvedGeminiModel =
    geminiModelChoice === '__custom__' ? customGeminiModel.trim() : geminiModelChoice;
  const resolvedClaudeModel =
    claudeModelChoice === '__custom__' ? customClaudeModel.trim() : claudeModelChoice;

  const refreshPromptBundle = useCallback(async () => {
    setPromptLoading(true);
    try {
      const bundle = await api.buildAIPrompt({
        profile,
        messages,
        holdings,
        provider: aiProvider,
        gemini_model: resolvedGeminiModel,
        claude_model: resolvedClaudeModel,
      });
      setPromptBundle(bundle);
    } catch (err) {
      setStatusMsg({ type: 'error', text: err instanceof Error ? err.message : '프롬프트 생성 실패' });
    } finally {
      setPromptLoading(false);
    }
  }, [profile, messages, holdings, aiProvider, resolvedGeminiModel, resolvedClaudeModel]);

  const openCliModal = useCallback(
    (mode: 'bridge' | 'paste') => {
      setCliModalTab(mode);
      if (mode === 'paste') {
        void refreshPromptBundle();
      } else {
        void probeLocalhostCli();
        if (pairedBridge) {
          void refreshPairing(pairedBridge.code, pairedBridge.token);
        }
      }
      cliDialogRef.current?.showModal();
    },
    [refreshPromptBundle, probeLocalhostCli, pairedBridge, refreshPairing],
  );

  const handleApplyRawCliOutput = useCallback(
    async (rawOutput: string, providerLabel: string): Promise<AIDesignResponse> => {
      const res = await api.parseAIRawOutput({
        profile,
        raw_output: rawOutput,
        provider_used: providerLabel,
      });
      setAiResult(res);
      setMessages((prev) => [
        ...prev,
        {
          role: 'assistant',
          content: `[${res.provider_used}] ${res.advisor_commentary}`,
        },
      ]);
      setStatusMsg({ type: 'info', text: '내 PC CLI 출력 결과를 검증하고 과거 시세 백테스트를 완료했습니다.' });
      return res;
    },
    [profile],
  );

  // AI Interview & Design (automatically uses visitor's PC CLI when connected)
  const runAIDesign = async (extraUserMessage?: string) => {
    let nextMessages = messages;
    if (extraUserMessage && extraUserMessage.trim()) {
      nextMessages = [...messages, { role: 'user', content: extraUserMessage.trim() }];
      setMessages(nextMessages);
      setChatInput('');
    }
    setAiLoading(true);
    setStatusMsg(null);
    try {
      let res: AIDesignResponse;
      const canUseLocalhost =
        aiProvider !== 'rule' &&
        localBridge !== null &&
        (aiProvider === 'gemini'
          ? Boolean(localBridge.ai_providers.gemini?.available)
          : aiProvider === 'claude'
            ? Boolean(localBridge.ai_providers.claude?.available)
            : Boolean(localBridge.ai_providers.gemini?.available || localBridge.ai_providers.claude?.available));

      if (canUseLocalhost) {
        const { prompt } = await api.buildAIPrompt({
          profile,
          messages: nextMessages,
          holdings,
          provider: aiProvider,
          gemini_model: resolvedGeminiModel,
          claude_model: resolvedClaudeModel,
        });
        const localOut = await api.invokeLocalhostBridge({
          provider: aiProvider,
          prompt,
          gemini_model: resolvedGeminiModel,
          claude_model: resolvedClaudeModel,
        });
        res = await api.parseAIRawOutput({
          profile,
          raw_output: localOut.raw_output,
          provider_used: localOut.provider_used,
        });
      } else if (aiProvider !== 'rule' && pairedBridge?.online) {
        res = await api.designWithAI({
          profile,
          messages: nextMessages,
          holdings,
          provider: aiProvider,
          gemini_model: resolvedGeminiModel,
          claude_model: resolvedClaudeModel,
          execution_target: 'client_bridge',
          bridge_code: pairedBridge.code,
          bridge_token: pairedBridge.token,
        });
      } else {
        res = await api.designWithAI({
          profile,
          messages: nextMessages,
          holdings,
          provider: aiProvider,
          gemini_model: resolvedGeminiModel,
          claude_model: resolvedClaudeModel,
        });
      }

      setAiResult(res);
      setMessages([
        ...nextMessages,
        {
          role: 'assistant',
          content: `[${res.provider_used}] ${res.advisor_commentary}`,
        },
      ]);
    } catch (err) {
      setStatusMsg({ type: 'error', text: err instanceof Error ? err.message : 'AI 설계 요청 실패' });
    } finally {
      setAiLoading(false);
    }
  };

  // Holdings & Rebalancing
  const addHoldingInstrument = (inst: InstrumentInfo) => {
    setHoldingQuery('');
    setHoldingSearchResults([]);
    setHoldings((prev) => [
      ...prev,
      {
        ticker: inst.ticker,
        name: inst.name,
        market: inst.market,
        currency: inst.currency,
        account_type: 'GENERAL',
        quantity: 10,
        avg_cost: 0,
      },
    ]);
  };

  const handleSaveHoldingsAndRebalance = async () => {
    setRebLoading(true);
    setStatusMsg(null);
    try {
      const saved = await userData.saveHoldings(holdings);
      setHoldings(saved);
      const reb = await api.calculateRebalance({
        allocations,
        holdings: saved,
        additional_cash: additionalCash,
        base_currency: baseCurrency,
        buy_only: buyOnly,
        fractional_us: fractionalUs,
      });
      setRebalanceRes(reb);
      setStatusMsg({ type: 'info', text: '보유 자산 저장 및 리밸런싱 주문 수량 계산이 완료되었습니다.' });
    } catch (err) {
      setStatusMsg({ type: 'error', text: err instanceof Error ? err.message : '리밸런싱 계산 오류' });
    } finally {
      setRebLoading(false);
    }
  };

  const openTossModal = useCallback(
    (mode: 'execute' | 'sync' | 'orders') => {
      setTossModalTab(mode);
      void probeLocalhostCli();
      if (pairedBridge) {
        void refreshPairing(pairedBridge.code, pairedBridge.token);
      }
      tossDialogRef.current?.showModal();
    },
    [probeLocalhostCli, pairedBridge, refreshPairing],
  );

  const handleApplySyncedTossHoldings = useCallback(
    async (syncedHoldings: HoldingItem[], additionalCashInBase: number | null) => {
      const nextCash = additionalCashInBase !== null ? additionalCashInBase : additionalCash;
      if (additionalCashInBase !== null) {
        setAdditionalCash(additionalCashInBase);
      }
      const saved = await userData.saveHoldings(syncedHoldings);
      setHoldings(saved);
      const reb = await api.calculateRebalance({
        allocations,
        holdings: saved,
        additional_cash: nextCash,
        base_currency: baseCurrency,
        buy_only: buyOnly,
        fractional_us: fractionalUs,
      });
      setRebalanceRes(reb);
      setStatusMsg({
        type: 'info',
        text: `토스증권 계좌에서 ${saved.length}개 보유 종목을 동기화하고 리밸런싱 주문표를 계산했습니다.`,
      });
    },
    [additionalCash, allocations, baseCurrency, buyOnly, fractionalUs],
  );

  const handleCsvUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setRebLoading(true);
    try {
      const uploaded = await userData.uploadHoldingsCsv(file);
      setHoldings(uploaded);
      const reb = await api.calculateRebalance({
        allocations,
        holdings: uploaded,
        additional_cash: additionalCash,
        base_currency: baseCurrency,
        buy_only: buyOnly,
        fractional_us: fractionalUs,
      });
      setRebalanceRes(reb);
      setStatusMsg({ type: 'info', text: `CSV에서 ${uploaded.length}개 보유 종목을 불러와 리밸런싱을 계산했습니다.` });
    } catch (err) {
      setStatusMsg({ type: 'error', text: err instanceof Error ? err.message : 'CSV 업로드 오류' });
    } finally {
      setRebLoading(false);
      e.target.value = '';
    }
  };

  const selectedSimPortfolio = useMemo(() => {
    if (simTargetKey.startsWith('saved:')) {
      const id = Number(simTargetKey.slice(6));
      const found = savedPortfolios.find((sp) => sp.id === id);
      if (found) {
        return {
          key: simTargetKey,
          name: found.name,
          tag: '저장된 포트폴리오',
          allocations: found.allocations,
          applyToEditor: () => loadPortfolioRecord(found),
        };
      }
    } else if (simTargetKey.startsWith('ai:')) {
      const idx = Number(simTargetKey.slice(3));
      const prop = aiResult?.proposals[idx];
      if (prop) {
        return {
          key: simTargetKey,
          name: prop.title,
          tag: `AI 제안 · ${prop.style_tag}`,
          allocations: prop.allocations,
          applyToEditor: () => loadProposalIntoEditor(prop),
        };
      }
    } else if (simTargetKey.startsWith('preset:')) {
      const idx = Number(simTargetKey.slice(7));
      const pre = presets[idx];
      if (pre) {
        return {
          key: simTargetKey,
          name: pre.name,
          tag: '프리셋 템플릿',
          allocations: pre.allocations,
          applyToEditor: () => loadPortfolioRecord(pre),
        };
      }
    }
    return {
      key: 'current',
      name: portfolioName,
      tag: '현재 편집 중',
      allocations,
      applyToEditor: null,
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [simTargetKey, savedPortfolios, aiResult, presets, portfolioName, allocations]);

  const simPortfolioSig = useMemo(
    () =>
      `${selectedSimPortfolio.key}::${baseCurrency}::${selectedSimPortfolio.allocations
        .map((a) => `${a.ticker}:${a.weight}`)
        .join(',')}`,
    [selectedSimPortfolio, baseCurrency],
  );

  const executeSimulation = useCallback(
    async (
      overrideAllocs?: AllocationItem[],
      sigToRecord?: string,
      overrideRetirementEnabled?: boolean,
      forceRefresh = false,
    ) => {
      const targetAllocs = overrideAllocs ?? selectedSimPortfolio.allocations;
      if (targetAllocs.length === 0) return;
      const retOn = overrideRetirementEnabled ?? simEnableRetirement;
      setSimLoading(true);
      setStatusMsg(null);
      try {
        const res = await api.runSimulation({
          allocations: targetAllocs,
          horizon_years: simHorizonYears,
          lookback_years: lookbackYears,
          initial_capital: initialCapital,
          monthly_contribution: monthlyContribution,
          annual_contribution_growth_pct: simContribGrowthPct,
          inflation_pct: simInflationPct,
          goal_amount: simGoalAmount,
          base_currency: baseCurrency,
          primary_model: simPrimaryModel,
          retirement_years: retOn ? simRetirementYears : 0,
          monthly_withdrawal: retOn ? simMonthlyWithdrawal : 0,
          withdrawal_inflation_adjusted: simWithdrawalInflAdj,
          force_refresh: forceRefresh,
        });
        setSimulationRes(res);
        lastSimulatedSigRef.current = sigToRecord ?? simPortfolioSig;
        if (forceRefresh) {
          setHealth((prev) => (prev ? { ...prev, fx_usdkrw: res.fx_rate_used } : prev));
          setStatusMsg({
            type: 'info',
            text: `12시간 캐시를 건너뛰고 최신 증시 시세(기준일 ${res.basis?.data_end ?? '최신'}) 및 환율(${res.fx_rate_used.toLocaleString()}원)을 새로 받아와 시뮬레이션을 갱신했습니다.`,
          });
        }
      } catch (err) {
        setStatusMsg({ type: 'error', text: err instanceof Error ? err.message : '시뮬레이션 오류' });
      } finally {
        setSimLoading(false);
      }
    },
    [
      selectedSimPortfolio,
      simPortfolioSig,
      simHorizonYears,
      lookbackYears,
      initialCapital,
      monthlyContribution,
      simContribGrowthPct,
      simInflationPct,
      simGoalAmount,
      baseCurrency,
      simPrimaryModel,
      simEnableRetirement,
      simRetirementYears,
      simMonthlyWithdrawal,
      simWithdrawalInflAdj,
    ],
  );

  useEffect(() => {
    if (activePage === 'simulate' && !simLoading && lastSimulatedSigRef.current !== simPortfolioSig) {
      executeSimulation(selectedSimPortfolio.allocations, simPortfolioSig);
    }
  }, [activePage, simLoading, simPortfolioSig, selectedSimPortfolio, executeSimulation]);

  const jumpToSimulateTarget = (targetKey: string) => {
    presetDialogRef.current?.close();
    savedDialogRef.current?.close();
    lastSimulatedSigRef.current = '';
    setSimTargetKey(targetKey);
    setActivePage('simulate');
  };

  const handleOpenRecordInSimulation = (rec: PortfolioRecord) => {
    setPortfolioId(rec.id && rec.id > 0 ? rec.id : null);
    setPortfolioName(rec.name);
    setPortfolioDesc(rec.description);
    setAllocations(rec.allocations);
    setLockedTickers({});
    lastSimulatedSigRef.current = '';
    setSimTargetKey('current');
    setActivePage('simulate');
  };

  const handleClonePortfolioToSaved = async (rec: PortfolioRecord) => {
    try {
      const saved = await userData.savePortfolio({
        ...rec,
        id: null,
        name: `${rec.name} (내 보관함)`,
        profile,
      });
      setSavedPortfolios(await userData.listPortfolios());
      setStatusMsg({ type: 'info', text: `'${saved.name}' 포트폴리오가 내 목록에 복제·저장되었습니다.` });
    } catch (err) {
      setStatusMsg({ type: 'error', text: err instanceof Error ? err.message : '복제 저장 실패' });
    }
  };

  const downloadSampleCsv = () => {
    const sample = '\ufeff종목코드,종목명,보유수량,평균단가,계좌유형\n360750,TIGER 미국S&P500,250,18500,연금저축\n458730,TIGER 미국배당다우존스,300,11800,ISA\n305080,TIGER 미국채10년선물,150,11900,연금저축\n';
    const blob = new Blob([sample], { type: 'text/csv;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'sample_holdings.csv';
    a.click();
    URL.revokeObjectURL(url);
  };

  const pm = backtest?.portfolio_metrics;
  const bm = backtest?.benchmark_metrics;
  const corrTickers = backtest ? Object.keys(backtest.correlation_matrix) : [];
  const activeClientProviders = localBridge?.ai_providers ?? (pairedBridge?.online ? pairedBridge.ai_providers : null);
  const isClientCliConnected = Boolean(localBridge || pairedBridge?.online);

  return (
    <div>
      {/* Sticky Header */}
      <header className="app-header">
        <div className="header-inner">
          <div className="brand-group" style={{ flexWrap: 'wrap' }}>
            <h1 className="brand-title">
              <PieIcon size={22} color="#1d4ed8" />
              PortfolioLab
            </h1>
            {health && (
              <>
                <span className="badge">USD/KRW {health.fx_usdkrw.toLocaleString('ko-KR')}원</span>
                {activeClientProviders ? (
                  <>
                    <span className={`badge ${activeClientProviders.gemini?.available ? 'badge-ok' : ''}`}>
                      내 PC Gemini CLI {activeClientProviders.gemini?.available ? '연결됨' : '미감지'}
                    </span>
                    <span className={`badge ${activeClientProviders.claude?.available ? 'badge-ok' : ''}`}>
                      내 PC Claude CLI {activeClientProviders.claude?.available ? '연결됨' : '미감지'}
                    </span>
                  </>
                ) : (
                  <>
                    <span className={`badge ${health.ai_providers.gemini?.available ? 'badge-ok' : ''}`}>
                      {health.ai_providers.gemini?.api_key && !health.ai_providers.gemini?.cli
                        ? '서버 Gemini API 연결됨'
                        : `Gemini CLI ${health.ai_providers.gemini?.available ? '연결됨' : '미감지'}`}
                    </span>
                    <span className={`badge ${health.ai_providers.claude?.available ? 'badge-ok' : ''}`}>
                      Claude CLI {health.ai_providers.claude?.available ? '연결됨' : '미감지'}
                    </span>
                  </>
                )}
                <button
                  type="button"
                  className={`btn btn-sm no-print ${isClientCliConnected ? 'badge-ok' : ''}`}
                  onClick={() => openCliModal('bridge')}
                >
                  <Laptop size={14} aria-hidden="true" />
                  {isClientCliConnected ? '내 PC CLI 설정' : '내 PC CLI 연결'}
                </button>
              </>
            )}
          </div>

          <div className="btn-group no-print">
            <button type="button" className="btn btn-sm" onClick={() => setActivePage('discover')}>
              <Compass size={15} /> 포트폴리오 검색·추천
            </button>
            <button type="button" className="btn btn-sm" onClick={() => presetDialogRef.current?.showModal()}>
              <BookOpen size={15} /> 빠른 프리셋 ({presets.length})
            </button>
            <button type="button" className="btn btn-sm" onClick={() => savedDialogRef.current?.showModal()}>
              <FolderOpen size={15} /> 저장 목록 ({savedPortfolios.length})
            </button>
            <button type="button" className="btn btn-sm" onClick={handleOpenReport}>
              <Download size={15} /> 계획서·내보내기
            </button>
            <button type="button" className="btn btn-sm btn-primary" onClick={handleSavePortfolio}>
              <Save size={15} /> 현재 포트폴리오 저장
            </button>
          </div>
        </div>

        <nav className="nav-bar no-print" aria-label="주요 워크스페이스">
          <button
            type="button"
            className="nav-btn"
            aria-current={activePage === 'discover' ? 'page' : undefined}
            onClick={() => setActivePage('discover')}
          >
            <Compass size={16} /> 포트폴리오 검색 & 추천
          </button>
          <button
            type="button"
            className="nav-btn"
            aria-current={activePage === 'ai' ? 'page' : undefined}
            onClick={() => setActivePage('ai')}
          >
            <Sparkles size={16} /> 1. AI 맞춤 설계 & 인터뷰
          </button>
          <button
            type="button"
            className="nav-btn"
            aria-current={activePage === 'dashboard' ? 'page' : undefined}
            onClick={() => setActivePage('dashboard')}
          >
            <PieIcon size={16} /> 2. 실시간 비중 편집 & 백테스트
          </button>
          <button
            type="button"
            className="nav-btn"
            aria-current={activePage === 'rebalance' ? 'page' : undefined}
            onClick={() => setActivePage('rebalance')}
          >
            <Calculator size={16} /> 3. 보유 자산 & 리밸런싱 주문표
          </button>
          <button
            type="button"
            className="nav-btn"
            aria-current={activePage === 'simulate' ? 'page' : undefined}
            onClick={() => setActivePage('simulate')}
          >
            <TrendingUp size={16} /> 4. 미래 예상 시뮬레이션
          </button>
        </nav>
      </header>

      <main className="main-container">
        <div role="status" aria-live="polite">
          {statusMsg && (
            <div className={`status-banner ${statusMsg.type === 'error' ? 'status-error' : 'status-info'}`}>
              <span>{statusMsg.text}</span>
              <button type="button" className="btn btn-sm" onClick={() => setStatusMsg(null)}>
                닫기
              </button>
            </div>
          )}
        </div>

        {/* ==================== PAGE 0: PORTFOLIO SEARCH & RECOMMENDATION ==================== */}
        {activePage === 'discover' && (
          <DiscoverPanel
            profile={profile}
            holdings={holdings}
            savedPortfolios={savedPortfolios}
            onUpdateProfile={setProfile}
            onOpenInEditor={loadPortfolioRecord}
            onOpenInSimulation={handleOpenRecordInSimulation}
            onCloneToSaved={handleClonePortfolioToSaved}
            evidenceByKey={evidenceByKey}
          />
        )}

        {/* ==================== PAGE 1: AI ARCHITECT & INTERVIEW ==================== */}
        {activePage === 'ai' && (
          <div className="grid-2col">
            <section className="card" aria-labelledby={`${baseId}-profile-heading`}>
              <h2 id={`${baseId}-profile-heading`} className="card-title">
                <span>투자 성향 & 제약 조건 설정</span>
              </h2>
              <form
                aria-labelledby={`${baseId}-profile-heading`}
                onSubmit={(e) => {
                  e.preventDefault();
                  runAIDesign();
                }}
              >
                <fieldset className="radio-fieldset">
                  <legend>투자 목적</legend>
                  <div className="radio-group">
                    {(
                      [
                        ['BALANCED', '균형 자산배분'],
                        ['GROWTH', '장기 자본성장'],
                        ['DIVIDEND', '배당 현금흐름'],
                        ['RETIREMENT', '노후·연금 준비'],
                      ] as const
                    ).map(([val, label]) => (
                      <label key={val} className="radio-item">
                        <input
                          type="radio"
                          name="goal"
                          value={val}
                          checked={profile.goal === val}
                          onChange={() => setProfile({ ...profile, goal: val })}
                        />
                        {label}
                      </label>
                    ))}
                  </div>
                </fieldset>

                <fieldset className="radio-fieldset">
                  <legend>위험 성향</legend>
                  <div className="radio-group">
                    {(
                      [
                        ['CONSERVATIVE', '안정형'],
                        ['MODERATE', '중립·균형형'],
                        ['AGGRESSIVE', '적극 성장형'],
                        ['MAX_RETURN', '수익률 위주 (초고수익)'],
                      ] as const
                    ).map(([val, label]) => (
                      <label key={val} className="radio-item">
                        <input
                          type="radio"
                          name="risk_tolerance"
                          value={val}
                          checked={profile.risk_tolerance === val}
                          onChange={() =>
                            setProfile({
                              ...profile,
                              risk_tolerance: val,
                              goal: val === 'MAX_RETURN' && profile.goal === 'BALANCED' ? 'GROWTH' : profile.goal,
                              max_drawdown_limit:
                                val === 'MAX_RETURN'
                                  ? Math.max(profile.max_drawdown_limit, 40)
                                  : profile.max_drawdown_limit,
                            })
                          }
                        />
                        {label}
                      </label>
                    ))}
                  </div>
                </fieldset>

                <fieldset className="radio-fieldset">
                  <legend>계좌 유형 (연금·ISA 선택 시 국내 상장 ETF 전용 설계)</legend>
                  <div className="radio-group">
                    {(
                      [
                        ['GENERAL', '일반 위탁계좌'],
                        ['PENSION', '연금저축'],
                        ['ISA', 'ISA 절세계좌'],
                        ['IRP', '퇴직연금 IRP'],
                      ] as const
                    ).map(([val, label]) => (
                      <label key={val} className="radio-item">
                        <input
                          type="radio"
                          name="account_type"
                          value={val}
                          checked={profile.account_type === val}
                          onChange={() => setProfile({ ...profile, account_type: val })}
                        />
                        {label}
                      </label>
                    ))}
                  </div>
                </fieldset>

                <fieldset className="radio-fieldset">
                  <legend>선호 투자 시장</legend>
                  <div className="radio-group">
                    {(
                      [
                        ['MIXED', '한·미 혼합'],
                        ['US_ONLY', '미국 직투 전용'],
                        ['KR_ONLY', '국내 상장 전용'],
                      ] as const
                    ).map(([val, label]) => (
                      <label key={val} className="radio-item">
                        <input
                          type="radio"
                          name="market_preference"
                          value={val}
                          checked={profile.market_preference === val}
                          onChange={() => setProfile({ ...profile, market_preference: val })}
                        />
                        {label}
                      </label>
                    ))}
                  </div>
                </fieldset>

                <div className="field-row">
                  <div className="field">
                    <label htmlFor={`${baseId}-horizon`}>투자 기간 (년)</label>
                    <input
                      id={`${baseId}-horizon`}
                      name="horizon_years"
                      type="number"
                      min={1}
                      max={50}
                      value={profile.horizon_years}
                      onChange={(e) => setProfile({ ...profile, horizon_years: Number(e.target.value) || 5 })}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor={`${baseId}-mdd`}>허용 최대낙폭 MDD (-%)</label>
                    <input
                      id={`${baseId}-mdd`}
                      name="max_drawdown_limit"
                      type="number"
                      min={5}
                      max={60}
                      value={profile.max_drawdown_limit}
                      onChange={(e) => setProfile({ ...profile, max_drawdown_limit: Number(e.target.value) || 15 })}
                    />
                  </div>
                </div>

                <fieldset className="radio-fieldset">
                  <legend>기준 통화</legend>
                  <div className="radio-group">
                    {(
                      [
                        ['KRW', '원화 (KRW · 원/만원/억원)'],
                        ['USD', '미국 달러 (USD · $/$K)'],
                      ] as const
                    ).map(([cur, label]) => (
                      <label key={cur} className="radio-item">
                        <input
                          type="radio"
                          name="profile_base_currency"
                          value={cur}
                          checked={profile.base_currency === cur}
                          onChange={() => switchProfileCurrency(cur)}
                        />
                        {label}
                      </label>
                    ))}
                  </div>
                </fieldset>

                <div className="field-row">
                  <MoneyInput
                    label="초기 투자금"
                    name="initial_capital"
                    currency={profile.base_currency}
                    fxRate={fxRate}
                    value={profile.initial_capital}
                    onChange={(val) => setProfile({ ...profile, initial_capital: val })}
                    onCurrencyChange={switchProfileCurrency}
                  />
                  <MoneyInput
                    label="월 적립금"
                    name="monthly_contribution"
                    currency={profile.base_currency}
                    fxRate={fxRate}
                    value={profile.monthly_contribution}
                    onChange={(val) => setProfile({ ...profile, monthly_contribution: val })}
                    onCurrencyChange={switchProfileCurrency}
                  />
                </div>

                <div className={`cli-connect-box ${isClientCliConnected ? 'is-connected' : ''}`}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.5rem', flexWrap: 'wrap' }}>
                    <strong style={{ fontSize: '0.86rem', display: 'inline-flex', alignItems: 'center', gap: '0.35rem' }}>
                      <Laptop size={16} color={isClientCliConnected ? '#047857' : '#1d4ed8'} aria-hidden="true" />
                      {localBridge
                        ? `내 PC 로컬 CLI 브리지 자동 연결됨 (${localBridge.platform})`
                        : pairedBridge?.online
                          ? `내 PC CLI 페어링 연결됨 (${pairedBridge.platform} · 코드 ${pairedBridge.code})`
                          : '내 PC의 Gemini · Claude CLI 사용하기'}
                    </strong>
                    <div className="btn-group">
                      <button type="button" className="btn btn-sm" onClick={() => openCliModal('bridge')}>
                        <Laptop size={13} aria-hidden="true" /> {isClientCliConnected ? '연결 관리' : '브리지 연결'}
                      </button>
                      <button type="button" className="btn btn-sm" onClick={() => openCliModal('paste')}>
                        <Terminal size={13} aria-hidden="true" /> 명령어 복사·붙여넣기
                      </button>
                    </div>
                  </div>
                  <p style={{ margin: '0.35rem 0 0', fontSize: '0.79rem', color: 'var(--text-muted)' }}>
                    {isClientCliConnected
                      ? '아래 생성 버튼이나 인터뷰 채팅 전송 시 접속하신 본인 PC의 CLI가 자동으로 호출됩니다.'
                      : '원격 서버에 배포된 상태에서도 브리지 한 줄 실행 또는 터미널 복사·붙여넣기로 본인 PC의 무료 CLI를 바로 쓸 수 있습니다.'}
                  </p>
                </div>

                <div className="field">
                  <label htmlFor={`${baseId}-provider`}>AI 설계 엔진</label>
                  <select
                    id={`${baseId}-provider`}
                    name="provider"
                    value={aiProvider}
                    onChange={(e) => setAiProvider(e.target.value as AIProviderType)}
                  >
                    <option value="auto">
                      {isClientCliConnected
                        ? '자동 선택 (내 PC Gemini CLI → 내 PC Claude CLI → 정량 규칙)'
                        : '자동 선택 (Gemini CLI → Claude CLI → 정량 규칙)'}
                    </option>
                    <option value="gemini">{isClientCliConnected ? '내 PC Gemini CLI 직접 호출' : 'Gemini CLI 직접 호출'}</option>
                    <option value="claude">{isClientCliConnected ? '내 PC Claude CLI 직접 호출' : 'Claude CLI 직접 호출'}</option>
                    <option value="rule">정량 규칙 아키텍트 (초고속 오프라인)</option>
                  </select>
                </div>

                {aiProvider !== 'rule' && (
                  <div className={aiProvider === 'auto' ? 'field-row' : undefined}>
                    {(aiProvider === 'gemini' || aiProvider === 'auto') && (
                      <div className="field">
                        <label htmlFor={`${baseId}-gem-model`}>Gemini 모델 선택</label>
                        <select
                          id={`${baseId}-gem-model`}
                          name="gemini_model"
                          value={geminiModelChoice}
                          onChange={(e) => setGeminiModelChoice(e.target.value)}
                        >
                          {(health?.ai_providers.gemini?.models ?? FALLBACK_GEMINI_MODELS).map((opt) => (
                            <option key={`gem-${opt.value || 'default'}`} value={opt.value}>
                              {opt.label}
                            </option>
                          ))}
                          <option value="__custom__">직접 입력...</option>
                        </select>
                        {geminiModelChoice === '__custom__' && (
                          <input
                            id={`${baseId}-gem-model-custom`}
                            name="gemini_model_custom"
                            type="text"
                            placeholder="예: gemini-3-flash"
                            aria-label="사용자 지정 Gemini 모델명"
                            autoCorrect="off"
                            autoCapitalize="none"
                            spellCheck={false}
                            style={{ marginBlockStart: '0.35rem' }}
                            value={customGeminiModel}
                            onChange={(e) => setCustomGeminiModel(e.target.value)}
                          />
                        )}
                      </div>
                    )}

                    {(aiProvider === 'claude' || aiProvider === 'auto') && (
                      <div className="field">
                        <label htmlFor={`${baseId}-cld-model`}>
                          {aiProvider === 'auto' ? 'Claude 모델 (폴백)' : 'Claude 모델 선택'}
                        </label>
                        <select
                          id={`${baseId}-cld-model`}
                          name="claude_model"
                          value={claudeModelChoice}
                          onChange={(e) => setClaudeModelChoice(e.target.value)}
                        >
                          {(health?.ai_providers.claude?.models ?? FALLBACK_CLAUDE_MODELS).map((opt) => (
                            <option key={`cld-${opt.value || 'default'}`} value={opt.value}>
                              {opt.label}
                            </option>
                          ))}
                          <option value="__custom__">직접 입력...</option>
                        </select>
                        {claudeModelChoice === '__custom__' && (
                          <input
                            id={`${baseId}-cld-model-custom`}
                            name="claude_model_custom"
                            type="text"
                            placeholder="예: sonnet 또는 claude-sonnet-4-6"
                            aria-label="사용자 지정 Claude 모델명"
                            autoCorrect="off"
                            autoCapitalize="none"
                            spellCheck={false}
                            style={{ marginBlockStart: '0.35rem' }}
                            value={customClaudeModel}
                            onChange={(e) => setCustomClaudeModel(e.target.value)}
                          />
                        )}
                      </div>
                    )}
                  </div>
                )}

                <div className="field">
                  <label htmlFor={`${baseId}-notes`}>특별 요청사항 (선택)</label>
                  <textarea
                    id={`${baseId}-notes`}
                    name="notes"
                    rows={2}
                    placeholder="예: SCHD나 미국배당다우존스를 꼭 포함하고, 기술주 비중은 30% 이하로 제한해 주세요."
                    value={profile.notes}
                    onChange={(e) => setProfile({ ...profile, notes: e.target.value })}
                  />
                </div>

                <button type="submit" className="btn btn-primary" style={{ inlineSize: '100%' }} disabled={aiLoading}>
                  <Bot size={17} />
                  {aiLoading ? 'AI CLI 설계 및 과거 시세 백테스트 검증 중...' : '맞춤 포트폴리오 3안 생성하기'}
                </button>
              </form>
            </section>

            <section className="card" aria-labelledby={`${baseId}-interview-heading`}>
              <h2 id={`${baseId}-interview-heading`} className="card-title">
                <span>대화형 인터뷰 & AI 설계 제안</span>
                {aiResult && <span className="badge badge-ok">{aiResult.provider_used}</span>}
              </h2>

              <div className="chat-log" aria-label="AI 포트폴리오 설계 대화 내역">
                {messages.map((m, idx) => (
                  <div key={idx} className={`chat-bubble ${m.role === 'user' ? 'chat-user' : 'chat-assistant'}`}>
                    {m.content}
                  </div>
                ))}
              </div>

              {aiResult && aiResult.follow_up_questions.length > 0 && (
                <div style={{ marginBlockEnd: '0.75rem', display: 'flex', flexWrap: 'wrap', gap: '0.4rem' }}>
                  {aiResult.follow_up_questions.map((q, idx) => (
                    <button
                      key={idx}
                      type="button"
                      className="btn btn-sm"
                      onClick={() => setChatInput(q)}
                      title="클릭하여 답변 작성"
                    >
                      💬 {q}
                    </button>
                  ))}
                </div>
              )}

              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  if (chatInput.trim()) runAIDesign(chatInput);
                }}
                style={{ display: 'flex', gap: '0.5rem' }}
              >
                <label htmlFor={`${baseId}-chat-input`} className="visually-hidden">
                  추가 요구사항 또는 인터뷰 답변 입력
                </label>
                <input
                  id={`${baseId}-chat-input`}
                  name="chat_message"
                  type="text"
                  placeholder="인터뷰 답변이나 수정 요청을 입력하고 Enter (예: 배당 비중을 더 높여줘)"
                  value={chatInput}
                  onChange={(e) => setChatInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && e.nativeEvent.isComposing) {
                      e.stopPropagation();
                    }
                  }}
                />
                <button type="submit" className="btn btn-primary" disabled={aiLoading || !chatInput.trim()}>
                  전송
                </button>
              </form>

              {aiResult && (
                <div className="proposal-grid">
                  {aiResult.proposals.map((prop, idx) => (
                    <article key={idx} className="proposal-card">
                      <div>
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.4rem' }}>
                          <span className="badge badge-ok">{prop.style_tag}</span>
                          <span className="badge">리밸런싱: {prop.rebalance_freq}</span>
                        </div>
                        <h3 style={{ margin: '0.55rem 0 0.35rem', fontSize: '1.05rem' }}>{prop.title}</h3>
                        <p style={{ margin: '0 0 0.7rem', fontSize: '0.85rem', color: 'var(--text-muted)' }}>
                          {prop.summary}
                        </p>

                        {prop.metrics && (
                          <div
                            style={{
                              display: 'grid',
                              gridTemplateColumns: 'repeat(2, 1fr)',
                              gap: '0.4rem',
                              background: 'var(--surface-muted)',
                              padding: '0.55rem',
                              borderRadius: '0.45rem',
                              fontSize: '0.82rem',
                              marginBlockEnd: '0.7rem',
                            }}
                          >
                            <div>
                              CAGR: <strong className="text-pos">{prop.metrics.cagr_pct.toFixed(2)}%</strong>
                            </div>
                            <div>
                              MDD: <strong className="text-neg">-{prop.metrics.max_drawdown_pct.toFixed(2)}%</strong>
                            </div>
                            <div>
                              Sharpe: <strong>{prop.metrics.sharpe_ratio.toFixed(2)}</strong>
                            </div>
                            <div>
                              예상배당: <strong>{prop.metrics.est_dividend_yield_pct.toFixed(2)}%</strong>
                            </div>
                          </div>
                        )}

                        <ul style={{ listStyle: 'none', padding: 0, margin: '0 0 0.6rem', fontSize: '0.84rem' }}>
                          {prop.allocations.map((a) => (
                            <li
                              key={a.ticker}
                              style={{
                                display: 'flex',
                                justifyContent: 'space-between',
                                paddingBlock: '0.2rem',
                                borderBlockEnd: '1px dashed var(--border)',
                              }}
                            >
                              <span>
                                <strong>{a.ticker}</strong> {a.name}
                              </span>
                              <strong>{a.weight.toFixed(1)}%</strong>
                            </li>
                          ))}
                        </ul>

                        {prop.key_risks.length > 0 && (
                          <div style={{ fontSize: '0.78rem', color: 'var(--warn-text)', background: 'var(--warn-bg)', padding: '0.45rem 0.6rem', borderRadius: '0.4rem' }}>
                            ⚠️ {prop.key_risks.join(' / ')}
                          </div>
                        )}
                      </div>

                      <div className="btn-group" style={{ display: 'grid', gridTemplateColumns: '1fr 1fr' }}>
                        <button
                          type="button"
                          className="btn btn-primary btn-sm"
                          onClick={() => loadProposalIntoEditor(prop)}
                        >
                          편집기로 불러오기
                        </button>
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => jumpToSimulateTarget(`ai:${idx}`)}
                        >
                          <TrendingUp size={14} /> 미래 시뮬레이션
                        </button>
                      </div>
                    </article>
                  ))}
                </div>
              )}
            </section>
          </div>
        )}

        {/* ==================== PAGE 2: INTERACTIVE EDITOR & BACKTEST ==================== */}
        {activePage === 'dashboard' && (
          <div className="grid-2col">
            {/* Left Column: Portfolio Editor */}
            <section className="card" aria-labelledby={`${baseId}-editor-heading`}>
              <h2 id={`${baseId}-editor-heading`} className="card-title">
                <span>포트폴리오 비중 편집기</span>
                <span className={`badge ${Math.abs(totalWeight - 100) < 0.05 ? 'badge-ok' : ''}`}>
                  합계 {totalWeight.toFixed(2)}%
                </span>
              </h2>

              <div className="field">
                <label htmlFor={`${baseId}-pf-name`}>포트폴리오 이름</label>
                <input
                  id={`${baseId}-pf-name`}
                  name="portfolio_name"
                  type="text"
                  value={portfolioName}
                  onChange={(e) => setPortfolioName(e.target.value)}
                />
              </div>

              <div className="field-row">
                <div className="field">
                  <label htmlFor={`${baseId}-base-cur`}>기준 통화 (환율 자동반영)</label>
                  <select
                    id={`${baseId}-base-cur`}
                    name="base_currency"
                    value={baseCurrency}
                    onChange={(e) => switchWorkspaceCurrency(e.target.value as CurrencyCode)}
                  >
                    <option value="KRW">원화 (KRW ₩)</option>
                    <option value="USD">달러 (USD $)</option>
                  </select>
                </div>
                <div className="field">
                  <label htmlFor={`${baseId}-bench`}>비교 벤치마크</label>
                  <select
                    id={`${baseId}-bench`}
                    name="benchmark"
                    value={benchmark}
                    onChange={(e) => setBenchmark(e.target.value)}
                  >
                    <option value="SPY">SPY (미국 S&P 500)</option>
                    <option value="QQQ">QQQ (미국 나스닥 100)</option>
                    <option value="360750">360750 (TIGER 미국S&P500)</option>
                    <option value="069500">069500 (KODEX 200 코스피)</option>
                  </select>
                </div>
              </div>

              <div className="field-row">
                <div className="field">
                  <label htmlFor={`${baseId}-lookback`}>백테스트 기간</label>
                  <select
                    id={`${baseId}-lookback`}
                    name="lookback_years"
                    value={lookbackYears}
                    onChange={(e) => setLookbackYears(Number(e.target.value))}
                  >
                    <option value={3}>최근 3년</option>
                    <option value={5}>최근 5년</option>
                    <option value={10}>최근 10년</option>
                    <option value={15}>최근 15년</option>
                  </select>
                </div>
                <div className="field">
                  <label htmlFor={`${baseId}-rebfreq`}>리밸런싱 주기</label>
                  <select
                    id={`${baseId}-rebfreq`}
                    name="rebalance_freq"
                    value={rebalanceFreq}
                    onChange={(e) => setRebalanceFreq(e.target.value as RebalanceFreq)}
                  >
                    <option value="QUARTERLY">분기별 (Quarterly)</option>
                    <option value="YEARLY">연 1회 (Yearly)</option>
                    <option value="MONTHLY">월간 (Monthly)</option>
                    <option value="BAND_5">±5%p 이탈 시 (Band)</option>
                    <option value="NONE">미실시 (Buy & Hold)</option>
                  </select>
                </div>
              </div>

              <div className="field-row">
                <MoneyInput
                  label="초기 자금"
                  name="bt_initial_capital"
                  currency={baseCurrency}
                  fxRate={fxRate}
                  value={initialCapital}
                  onChange={(val) => setInitialCapital(Math.max(val, baseCurrency === 'KRW' ? 10000 : 10))}
                  onCurrencyChange={switchWorkspaceCurrency}
                />
                <MoneyInput
                  label="월 적립금"
                  name="bt_monthly_contribution"
                  currency={baseCurrency}
                  fxRate={fxRate}
                  value={monthlyContribution}
                  onChange={setMonthlyContribution}
                  onCurrencyChange={switchWorkspaceCurrency}
                />
              </div>

              {/* Semantic <search> for adding instruments */}
              <search className="search-box">
                <label htmlFor={`${baseId}-ticker-search`} style={{ fontSize: '0.85rem', fontWeight: 600, display: 'block', marginBlockEnd: '0.25rem' }}>
                  종목 검색 및 추가 (미국 티커 또는 한국 6자리 코드·이름)
                </label>
                <input
                  id={`${baseId}-ticker-search`}
                  name="ticker_search"
                  type="search"
                  placeholder="예: SCHD, QQQ, TLT, 360750, 미국배당, 삼성전자..."
                  autoCorrect="off"
                  autoCapitalize="none"
                  spellCheck={false}
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                />
                {searchResults.length > 0 && (
                  <ul className="search-results">
                    {searchResults.map((inst) => (
                      <li key={inst.ticker}>
                        <button
                          type="button"
                          className="search-item-btn"
                          onClick={() => addInstrumentToPortfolio(inst)}
                        >
                          <span>
                            <strong>{inst.ticker}</strong> · {inst.name}
                          </span>
                          <span className="badge">
                            {inst.market} · {inst.currency}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </search>

              {/* Quant optimization toolbar */}
              <div className="btn-group" style={{ marginBlockEnd: '0.85rem' }}>
                <button type="button" className="btn btn-sm" onClick={normalizeWeights}>
                  100% 정규화
                </button>
                <button type="button" className="btn btn-sm" onClick={() => handleOptimize('EQUAL')}>
                  동일 비중
                </button>
                <button type="button" className="btn btn-sm" onClick={() => handleOptimize('INVERSE_VOL')}>
                  변동성 역가중
                </button>
                <button type="button" className="btn btn-sm" onClick={() => handleOptimize('MIN_VOL')}>
                  최소 변동성
                </button>
                <button type="button" className="btn btn-sm" onClick={() => handleOptimize('MAX_SHARPE')}>
                  최대 샤프
                </button>
                <button type="button" className="btn btn-sm" onClick={() => handleOptimize('MAX_RETURN')}>
                  최대 수익률
                </button>
              </div>

              {/* Allocation items */}
              <div className="alloc-list">
                {allocations.map((item, idx) => {
                  const locked = !!lockedTickers[item.ticker];
                  return (
                    <div key={item.ticker} className="alloc-row">
                      <div className="alloc-top">
                        <span style={{ fontSize: '0.88rem', fontWeight: 700 }}>
                          <span
                            style={{
                              display: 'inline-block',
                              inlineSize: 10,
                              blockSize: 10,
                              borderRadius: '50%',
                              background: CHART_COLORS[idx % CHART_COLORS.length],
                              marginInlineEnd: 6,
                            }}
                          />
                          {item.ticker} · {item.name}
                        </span>
                        <span className="badge">{item.market}</span>
                      </div>
                      <div className="alloc-controls">
                        <input
                          type="range"
                          min={0}
                          max={100}
                          step={0.5}
                          disabled={locked}
                          aria-label={`${item.name} 비중 슬라이더`}
                          value={item.weight}
                          onChange={(e) => handleWeightChange(item.ticker, Number(e.target.value))}
                        />
                        <input
                          type="number"
                          min={0}
                          max={100}
                          step={0.5}
                          disabled={locked}
                          aria-label={`${item.name} 비중 퍼센트`}
                          value={item.weight}
                          onChange={(e) => handleWeightChange(item.ticker, Number(e.target.value))}
                        />
                        <button
                          type="button"
                          className="btn btn-sm"
                          aria-pressed={locked}
                          title={locked ? '비중 잠금 해제' : '비중 잠금'}
                          onClick={() => setLockedTickers((p) => ({ ...p, [item.ticker]: !locked }))}
                        >
                          {locked ? <Lock size={14} /> : <Unlock size={14} />}
                        </button>
                        <button
                          type="button"
                          className="btn btn-sm"
                          title="종목 제거"
                          onClick={() => removeAllocation(item.ticker)}
                        >
                          <Trash2 size={14} />
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>

              <div style={{ display: 'grid', gridTemplateColumns: '1fr auto', gap: '0.45rem', marginBlockStart: '0.9rem' }}>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={btLoading || allocations.length === 0}
                  onClick={() => void executeBacktest()}
                >
                  <RefreshCw size={16} aria-hidden="true" />
                  {btLoading ? '시세 조회 및 백테스트 계산 중...' : '백테스트 다시 실행'}
                </button>
                <button
                  type="button"
                  className="btn"
                  disabled={btLoading || allocations.length === 0}
                  onClick={() => void executeBacktest(allocations, undefined, true)}
                >
                  <RefreshCw size={15} aria-hidden="true" /> 최신 시세 강제 새로고침
                </button>
              </div>

              {allocations.length > 0 && (
                <div style={{ blockSize: 220, marginBlockStart: '0.75rem' }}>
                  <ResponsiveContainer width="100%" height="100%">
                    <PieChart>
                      <Pie
                        data={allocations}
                        dataKey="weight"
                        nameKey="ticker"
                        innerRadius={52}
                        outerRadius={82}
                        paddingAngle={2}
                        label={({ ticker, weight }) => `${ticker} ${weight}%`}
                      >
                        {allocations.map((entry, idx) => (
                          <Cell key={entry.ticker} fill={CHART_COLORS[idx % CHART_COLORS.length]} />
                        ))}
                      </Pie>
                      <Tooltip formatter={(val: number) => `${val.toFixed(2)}%`} />
                    </PieChart>
                  </ResponsiveContainer>
                </div>
              )}
            </section>

            {/* Right Column: Quantitative Backtest Metrics & Charts */}
            <section>
              {backtest?.warnings.map((w, i) => (
                <div
                  key={i}
                  style={{
                    background: 'var(--warn-bg)',
                    color: 'var(--warn-text)',
                    padding: '0.65rem 0.9rem',
                    borderRadius: '0.55rem',
                    marginBlockEnd: '0.85rem',
                    fontSize: '0.86rem',
                  }}
                >
                  ℹ️ {w}
                </div>
              ))}

              {pm && (
                <div className="kpi-grid">
                  <div className="kpi-card">
                    <div className="kpi-label">연평균 복리수익률 (CAGR)</div>
                    <div className={`kpi-val ${pm.cagr_pct >= 0 ? 'text-pos' : 'text-neg'}`}>
                      {pm.cagr_pct >= 0 ? '+' : ''}
                      {pm.cagr_pct.toFixed(2)}%
                    </div>
                    <div className="kpi-sub">
                      벤치마크({backtest?.benchmark_ticker}): {bm ? `${bm.cagr_pct.toFixed(2)}%` : '-'}
                    </div>
                  </div>

                  <div className="kpi-card">
                    <div className="kpi-label">최대 낙폭 (MDD)</div>
                    <div className="kpi-val text-neg">-{pm.max_drawdown_pct.toFixed(2)}%</div>
                    <div className="kpi-sub">
                      벤치마크 MDD: {bm ? `-${bm.max_drawdown_pct.toFixed(2)}%` : '-'}
                    </div>
                  </div>

                  <div className="kpi-card">
                    <div className="kpi-label">샤프 지수 (Sharpe)</div>
                    <div className="kpi-val">{pm.sharpe_ratio.toFixed(2)}</div>
                    <div className="kpi-sub">
                      소르티노 {pm.sortino_ratio.toFixed(2)} · 벤치마크 {bm ? bm.sharpe_ratio.toFixed(2) : '-'}
                    </div>
                  </div>

                  <div className="kpi-card">
                    <div className="kpi-label">연환산 변동성</div>
                    <div className="kpi-val">{pm.volatility_pct.toFixed(2)}%</div>
                    <div className="kpi-sub">
                      예상 배당수익률 ≈ {pm.est_dividend_yield_pct.toFixed(2)}%
                    </div>
                  </div>

                  <div className="kpi-card">
                    <div className="kpi-label">최종 평가 금액</div>
                    <div className="kpi-val">{formatHumanAmount(pm.final_value, baseCurrency)}</div>
                    <div className="kpi-sub">
                      {formatMoney(pm.final_value, baseCurrency)} · 원금 {formatHumanAmount(pm.total_invested, baseCurrency)}
                    </div>
                  </div>

                  <div className="kpi-card">
                    <div className="kpi-label">검증 구간 ({pm.trading_days}거래일)</div>
                    <div className="kpi-val" style={{ fontSize: '1.02rem' }}>
                      {pm.start_date} ~ {pm.end_date}
                    </div>
                    <div className="kpi-sub">적용 환율 {backtest?.fx_rate_used.toLocaleString()}원/USD</div>
                  </div>
                </div>
              )}

              {/* Chart Tabs (`modern-web-guidance: tabs`) */}
              <div className="card">
                <div
                  className="chart-tablist"
                  aria-label="백테스트 분석 차트"
                  {...({ focusgroup: 'tablist nomemory' } as Record<string, string>)}
                >
                  {(
                    [
                      ['equity', '누적 수익률 & 자산 성장'],
                      ['drawdown', '언더워터 낙폭 (Drawdown)'],
                      ['annual', '연도별 수익률 비교'],
                      ['corr', '상관관계 & 종목별 성과'],
                    ] as const
                  ).map(([key, label]) => {
                    const selected = activeChartTab === key;
                    return (
                      <button
                        key={key}
                        type="button"
                        id={`${baseId}-tab-${key}`}
                        role="tab"
                        className="chart-tab"
                        aria-selected={selected}
                        {...(selected ? ({ focusgroupstart: '' } as Record<string, string>) : {})}
                        onClick={(e) => {
                          setActiveChartTab(key);
                          e.currentTarget.scrollIntoView({ block: 'nearest', inline: 'nearest' });
                        }}
                      >
                        {label}
                      </button>
                    );
                  })}
                </div>

                {/* Tab Panel 1: Equity & TWR */}
                <div
                  ref={panelRefs.equity}
                  role="tabpanel"
                  aria-labelledby={`${baseId}-tab-equity`}
                  tabIndex={activeChartTab === 'equity' ? 0 : undefined}
                >
                  <div className="tabpanel-inner">
                    {backtest && (
                      <div style={{ blockSize: 370 }}>
                        <ResponsiveContainer width="100%" height="100%">
                          <AreaChart data={backtest.equity_curve}>
                            <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                            <XAxis dataKey="date" minTickGap={36} fontSize={12} />
                            <YAxis
                              fontSize={12}
                              tickFormatter={(v: number) => `${v >= 0 ? '+' : ''}${v}%`}
                            />
                            <Tooltip formatter={(val: number) => `${val.toFixed(2)}%`} />
                            <Legend />
                            <Area
                              type="monotone"
                              dataKey="portfolio_twr"
                              name="내 포트폴리오 누적수익률(%)"
                              stroke="#1d4ed8"
                              fill="#dbeafe"
                              strokeWidth={2.3}
                            />
                            {backtest.benchmark_ticker && (
                              <Area
                                type="monotone"
                                dataKey="benchmark_twr"
                                name={`벤치마크 (${backtest.benchmark_ticker})`}
                                stroke="#64748b"
                                fill="transparent"
                                strokeDasharray="5 4"
                                strokeWidth={1.8}
                              />
                            )}
                          </AreaChart>
                        </ResponsiveContainer>
                      </div>
                    )}
                  </div>
                </div>

                {/* Tab Panel 2: Drawdown */}
                <div
                  ref={panelRefs.drawdown}
                  role="tabpanel"
                  aria-labelledby={`${baseId}-tab-drawdown`}
                  tabIndex={activeChartTab === 'drawdown' ? 0 : undefined}
                >
                  <div className="tabpanel-inner">
                    {backtest && (
                      <div style={{ blockSize: 370 }}>
                        <ResponsiveContainer width="100%" height="100%">
                          <AreaChart data={backtest.drawdown_curve}>
                            <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                            <XAxis dataKey="date" minTickGap={36} fontSize={12} />
                            <YAxis fontSize={12} tickFormatter={(v: number) => `${v}%`} />
                            <Tooltip formatter={(val: number) => `${val.toFixed(2)}%`} />
                            <Legend />
                            <Area
                              type="monotone"
                              dataKey="portfolio"
                              name="내 포트폴리오 낙폭(%)"
                              stroke="#b91c1c"
                              fill="#fee2e2"
                              strokeWidth={2}
                            />
                            {backtest.benchmark_ticker && (
                              <Area
                                type="monotone"
                                dataKey="benchmark"
                                name={`벤치마크 (${backtest.benchmark_ticker}) 낙폭`}
                                stroke="#64748b"
                                fill="transparent"
                                strokeDasharray="4 4"
                              />
                            )}
                          </AreaChart>
                        </ResponsiveContainer>
                      </div>
                    )}
                  </div>
                </div>

                {/* Tab Panel 3: Annual Returns */}
                <div
                  ref={panelRefs.annual}
                  role="tabpanel"
                  aria-labelledby={`${baseId}-tab-annual`}
                  tabIndex={activeChartTab === 'annual' ? 0 : undefined}
                >
                  <div className="tabpanel-inner">
                    {backtest && (
                      <div style={{ blockSize: 370 }}>
                        <ResponsiveContainer width="100%" height="100%">
                          <BarChart data={backtest.annual_returns}>
                            <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                            <XAxis dataKey="year" fontSize={12} />
                            <YAxis fontSize={12} tickFormatter={(v: number) => `${v}%`} />
                            <Tooltip formatter={(val: number) => `${val.toFixed(2)}%`} />
                            <Legend />
                            <Bar dataKey="portfolio_pct" name="내 포트폴리오(%)" fill="#1d4ed8" radius={[4, 4, 0, 0]} />
                            {backtest.benchmark_ticker && (
                              <Bar
                                dataKey="benchmark_pct"
                                name={`벤치마크 (${backtest.benchmark_ticker})`}
                                fill="#94a3b8"
                                radius={[4, 4, 0, 0]}
                              />
                            )}
                          </BarChart>
                        </ResponsiveContainer>
                      </div>
                    )}
                  </div>
                </div>

                {/* Tab Panel 4: Correlation & Asset Metrics Table */}
                <div
                  ref={panelRefs.corr}
                  role="tabpanel"
                  aria-labelledby={`${baseId}-tab-corr`}
                  tabIndex={activeChartTab === 'corr' ? 0 : undefined}
                >
                  <div className="tabpanel-inner">
                    {backtest && (
                      <>
                        <div
                          tabIndex={0}
                          role="region"
                          aria-labelledby={`${baseId}-indiv-caption`}
                          className="table-wrapper"
                          style={{ marginBlockEnd: '1.1rem' }}
                        >
                          <table
                            className="data-table"
                            style={
                              {
                                '--label-2': '"종목명"',
                                '--label-3': '"목표 비중"',
                                '--label-4': '"연평균 수익률(CAGR)"',
                                '--label-5': '"연환산 변동성"',
                                '--label-6': '"최대 낙폭(MDD)"',
                              } as React.CSSProperties
                            }
                          >
                            <caption id={`${baseId}-indiv-caption`}>개별 구성 종목 과거 성과 ({baseCurrency} 환산 기준)</caption>
                            <thead>
                              <tr>
                                <th scope="col">티커</th>
                                <th scope="col">종목명</th>
                                <th scope="col" className="num">목표 비중</th>
                                <th scope="col" className="num">CAGR</th>
                                <th scope="col" className="num">변동성</th>
                                <th scope="col" className="num">MDD</th>
                              </tr>
                            </thead>
                            <tbody>
                              {backtest.individual_stats.map((row) => (
                                <tr key={String(row.ticker)}>
                                  <th scope="row">{row.ticker}</th>
                                  <td>{row.name}</td>
                                  <td className="num">{Number(row.weight_pct).toFixed(2)}%</td>
                                  <td className={`num ${Number(row.cagr_pct) >= 0 ? 'text-pos' : 'text-neg'}`}>
                                    {Number(row.cagr_pct).toFixed(2)}%
                                  </td>
                                  <td className="num">{Number(row.volatility_pct).toFixed(2)}%</td>
                                  <td className="num text-neg">-{Number(row.max_drawdown_pct).toFixed(2)}%</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>

                        {corrTickers.length > 1 && (
                          <div tabIndex={0} role="region" aria-labelledby={`${baseId}-corr-caption`} className="table-wrapper">
                            <table className="data-table">
                              <caption id={`${baseId}-corr-caption`}>일간 수익률 상관계수 히트맵 (-1 역상관 ~ +1 동조)</caption>
                              <thead>
                                <tr>
                                  <th scope="col">종목</th>
                                  {corrTickers.map((tk) => (
                                    <th key={tk} scope="col" className="num">
                                      {tk}
                                    </th>
                                  ))}
                                </tr>
                              </thead>
                              <tbody>
                                {corrTickers.map((rTk) => (
                                  <tr key={rTk}>
                                    <th scope="row">{rTk}</th>
                                    {corrTickers.map((cTk) => {
                                      const val = backtest.correlation_matrix[rTk]?.[cTk] ?? 0;
                                      const bg =
                                        val >= 0.7
                                          ? '#dbeafe'
                                          : val <= -0.1
                                            ? '#d1fae5'
                                            : '#f8fafc';
                                      return (
                                        <td key={cTk} className="num" style={{ background: bg }}>
                                          {val.toFixed(2)}
                                        </td>
                                      );
                                    })}
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        )}
                      </>
                    )}
                  </div>
                </div>
              </div>
            </section>
          </div>
        )}

        {/* ==================== PAGE 3: HOLDINGS & REBALANCING ==================== */}
        {activePage === 'rebalance' && (
          <div className="grid-2col">
            <section className="card" aria-labelledby={`${baseId}-holdings-heading`}>
              <h2 id={`${baseId}-holdings-heading`} className="card-title">
                <span>현재 보유 자산 입력 & CSV 연동</span>
              </h2>

              <div className="btn-group" style={{ marginBlockEnd: '0.9rem' }}>
                <button
                  type="button"
                  className="btn btn-sm btn-primary"
                  onClick={() => openTossModal('sync')}
                >
                  <Wallet size={14} aria-hidden="true" /> 토스증권 잔고·예수금 동기화
                </button>
                <label className="btn btn-sm" style={{ cursor: 'pointer' }}>
                  <Upload size={14} /> 증권사 잔고 CSV 업로드
                  <input
                    type="file"
                    accept=".csv,text/csv"
                    className="visually-hidden"
                    onChange={handleCsvUpload}
                  />
                </label>
                <button type="button" className="btn btn-sm" onClick={downloadSampleCsv}>
                  샘플 CSV 양식 다운로드
                </button>
              </div>

              <search className="search-box">
                <label htmlFor={`${baseId}-holding-search`} style={{ fontSize: '0.85rem', fontWeight: 600, display: 'block', marginBlockEnd: '0.25rem' }}>
                  보유 종목 검색 추가
                </label>
                <input
                  id={`${baseId}-holding-search`}
                  name="holding_search"
                  type="search"
                  placeholder="보유 중인 티커 또는 종목명 입력..."
                  autoCorrect="off"
                  autoCapitalize="none"
                  spellCheck={false}
                  value={holdingQuery}
                  onChange={(e) => setHoldingQuery(e.target.value)}
                />
                {holdingSearchResults.length > 0 && (
                  <ul className="search-results">
                    {holdingSearchResults.map((inst) => (
                      <li key={inst.ticker}>
                        <button
                          type="button"
                          className="search-item-btn"
                          onClick={() => addHoldingInstrument(inst)}
                        >
                          <span>
                            <Plus size={13} /> <strong>{inst.ticker}</strong> · {inst.name}
                          </span>
                          <span className="badge">{inst.currency}</span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </search>

              {holdings.length === 0 ? (
                <p style={{ fontSize: '0.88rem', color: 'var(--text-muted)' }}>
                  등록된 보유 자산이 없습니다. 위에서 보유 종목을 추가하거나, 보유 자산 없이 아래 &lsquo;추가 납입 현금&rsquo;만으로 신규 매수 주문표를 계산할 수 있습니다.
                </p>
              ) : (
                <div className="alloc-list" style={{ marginBlockEnd: '1rem' }}>
                  {holdings.map((h, idx) => (
                    <div key={`${h.ticker}-${idx}`} className="alloc-row">
                      <div className="alloc-top">
                        <strong>
                          {h.ticker} · {h.name}
                        </strong>
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => setHoldings((prev) => prev.filter((_, i) => i !== idx))}
                        >
                          <Trash2 size={13} />
                        </button>
                      </div>
                      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: '0.45rem' }}>
                        <div>
                          <label htmlFor={`${baseId}-hq-${idx}`} style={{ fontSize: '0.76rem' }}>
                            보유 수량(주)
                          </label>
                          <input
                            id={`${baseId}-hq-${idx}`}
                            type="number"
                            min={0}
                            step="any"
                            value={h.quantity}
                            onChange={(e) =>
                              setHoldings((prev) =>
                                prev.map((row, i) => (i === idx ? { ...row, quantity: Number(e.target.value) || 0 } : row)),
                              )
                            }
                          />
                        </div>
                        <div>
                          <label htmlFor={`${baseId}-hc-${idx}`} style={{ fontSize: '0.76rem' }}>
                            평단가 ({h.currency === 'KRW' ? '원 ₩' : '달러 $'})
                          </label>
                          <input
                            id={`${baseId}-hc-${idx}`}
                            type="number"
                            min={0}
                            step="any"
                            value={h.avg_cost}
                            onChange={(e) =>
                              setHoldings((prev) =>
                                prev.map((row, i) => (i === idx ? { ...row, avg_cost: Number(e.target.value) || 0 } : row)),
                              )
                            }
                          />
                        </div>
                        <div>
                          <label htmlFor={`${baseId}-ha-${idx}`} style={{ fontSize: '0.76rem' }}>
                            계좌
                          </label>
                          <select
                            id={`${baseId}-ha-${idx}`}
                            value={h.account_type}
                            onChange={(e) =>
                              setHoldings((prev) =>
                                prev.map((row, i) =>
                                  i === idx ? { ...row, account_type: e.target.value as AccountType } : row,
                                ),
                              )
                            }
                          >
                            <option value="GENERAL">일반</option>
                            <option value="PENSION">연금저축</option>
                            <option value="ISA">ISA</option>
                            <option value="IRP">IRP</option>
                          </select>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              )}

              <MoneyInput
                label="추가 납입 현금"
                name="additional_cash"
                currency={baseCurrency}
                fxRate={fxRate}
                value={additionalCash}
                onChange={setAdditionalCash}
                onCurrencyChange={switchWorkspaceCurrency}
              />

              <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', marginBlockEnd: '1rem' }}>
                <input
                  id={`${baseId}-buy-only`}
                  name="buy_only"
                  type="checkbox"
                  checked={buyOnly}
                  onChange={(e) => setBuyOnly(e.target.checked)}
                />
                <label htmlFor={`${baseId}-buy-only`} style={{ fontSize: '0.88rem', fontWeight: 600 }}>
                  무매도 리밸런싱 (기존 종목 매도 없이 신규 입금액만으로 부족 비중 매수)
                </label>
              </div>

              <div style={{ display: 'flex', alignItems: 'flex-start', gap: '0.5rem', marginBlockEnd: '1rem' }}>
                <input
                  id={`${baseId}-fractional-us`}
                  name="fractional_us"
                  type="checkbox"
                  checked={fractionalUs}
                  aria-describedby={`${baseId}-fractional-us-help`}
                  onChange={(e) => setFractionalUs(e.target.checked)}
                />
                <div>
                  <label htmlFor={`${baseId}-fractional-us`} style={{ fontSize: '0.88rem', fontWeight: 600 }}>
                    미국 주식 소수점 단위로 계산
                  </label>
                  <div id={`${baseId}-fractional-us-help`} style={{ fontSize: '0.78rem', color: 'var(--text-muted)' }}>
                    토스 주문은 시장가로, 미국 정규장 시작부터 종료 1시간 전까지만 접수됩니다. 수수료와 가격 변동에 대비해 매수액의 0.5%는 남깁니다.
                  </div>
                </div>
              </div>

              <button
                type="button"
                className="btn btn-primary"
                style={{ inlineSize: '100%' }}
                disabled={rebLoading}
                onClick={handleSaveHoldingsAndRebalance}
              >
                <Calculator size={16} />
                {rebLoading ? '현재가 조회 및 주문 수량 산출 중...' : '보유 자산 저장 & 리밸런싱 주문표 계산'}
              </button>
            </section>

            <section className="card" aria-labelledby={`${baseId}-reb-result-heading`}>
              <div className="card-title" style={{ flexWrap: 'wrap' }}>
                <span id={`${baseId}-reb-result-heading`}>실전 리밸런싱 실행 주문표 ({portfolioName})</span>
                <div className="btn-group">
                  <button
                    type="button"
                    className="btn btn-sm btn-primary"
                    onClick={() => openTossModal(rebalanceRes ? 'execute' : 'sync')}
                  >
                    <ShieldCheck size={14} aria-hidden="true" />
                    {rebalanceRes ? '토스증권 주문 연동 (가상검증 · 실전전송)' : '토스증권 Open API 연동'}
                  </button>
                  {rebalanceRes && (
                    <button
                      type="button"
                      className="btn btn-sm"
                      onClick={() => api.downloadRebalanceCsv(rebalanceRes)}
                    >
                      <Download size={14} /> 주문표 CSV 다운로드
                    </button>
                  )}
                </div>
              </div>

              {!rebalanceRes ? (
                <p style={{ color: 'var(--text-muted)', fontSize: '0.92rem' }}>
                  좌측에서 보유 수량 또는 추가 납입금을 입력하고 <strong>&lsquo;보유 자산 저장 &amp; 리밸런싱 주문표 계산&rsquo;</strong>을 누르면 실시간 환율과 종가를 반영한 매수·매도 수량이 표시됩니다.
                </p>
              ) : (
                <>
                  <div className="kpi-grid">
                    <div className="kpi-card">
                      <div className="kpi-label">현재 보유 평가액</div>
                      <div className="kpi-val">{formatHumanAmount(rebalanceRes.current_holdings_value, rebalanceRes.base_currency)}</div>
                      <div className="kpi-sub">
                        {formatMoney(rebalanceRes.current_holdings_value, rebalanceRes.base_currency)} · 환율 {rebalanceRes.fx_usdkrw.toLocaleString()}원
                      </div>
                    </div>
                    <div className="kpi-card">
                      <div className="kpi-label">총 포트폴리오 예산</div>
                      <div className="kpi-val">{formatHumanAmount(rebalanceRes.total_portfolio_budget, rebalanceRes.base_currency)}</div>
                      <div className="kpi-sub">
                        추가 현금 +{formatHumanAmount(rebalanceRes.additional_cash, rebalanceRes.base_currency)}
                      </div>
                    </div>
                    <div className="kpi-card">
                      <div className="kpi-label">실행 후 예상 잔여 현금</div>
                      <div className="kpi-val">{formatHumanAmount(rebalanceRes.estimated_cash_remaining, rebalanceRes.base_currency)}</div>
                      <div className="kpi-sub">
                        {formatMoney(rebalanceRes.estimated_cash_remaining, rebalanceRes.base_currency)} ({rebalanceRes.buy_only ? '무매도 적립' : '표준 리밸런싱'})
                      </div>
                    </div>
                  </div>

                  <div tabIndex={0} role="region" aria-labelledby={`${baseId}-reb-table-cap`} className="table-wrapper">
                    <table
                      className="data-table"
                      style={
                        {
                          '--label-2': '"종목명"',
                          '--label-3': '"현재가"',
                          '--label-4': '"현재/목표 비중"',
                          '--label-5': '"주문 구분"',
                          '--label-6': '"주문 수량"',
                          '--label-7': '"예상 체결금액"',
                          '--label-8': '"실행 후 비중"',
                        } as React.CSSProperties
                      }
                    >
                      <caption id={`${baseId}-reb-table-cap`}>종목별 목표 비중 대비 매수·매도 실행 수량</caption>
                      <thead>
                        <tr>
                          <th scope="col">티커</th>
                          <th scope="col">종목명</th>
                          <th scope="col" className="num">현재가</th>
                          <th scope="col" className="num">현재 → 목표</th>
                          <th scope="col">구분</th>
                          <th scope="col" className="num">주문 수량</th>
                          <th scope="col" className="num">체결 금액({rebalanceRes.base_currency})</th>
                          <th scope="col" className="num">실행 후 비중</th>
                        </tr>
                      </thead>
                      <tbody>
                        {[...rebalanceRes.actions, ...rebalanceRes.unmapped_holdings].map((act) => (
                          <tr key={act.ticker}>
                            <th scope="row">{act.ticker}</th>
                            <td>{act.name}</td>
                            <td className="num">
                              {act.currency === 'KRW'
                                ? `₩${act.price_native.toLocaleString()}`
                                : `$${act.price_native.toLocaleString()}`}
                            </td>
                            <td className="num">
                              {act.current_weight_pct.toFixed(1)}% → <strong>{act.target_weight_pct.toFixed(1)}%</strong>
                            </td>
                            <td>
                              <span
                                className={`badge ${
                                  act.action === 'BUY' ? 'badge-ok' : ''
                                }`}
                                style={
                                  act.action === 'SELL'
                                    ? { background: 'var(--negative-bg)', color: 'var(--negative)', borderColor: '#fca5a5' }
                                    : undefined
                                }
                              >
                                {act.action === 'BUY' ? '매수 BUY' : act.action === 'SELL' ? '매도 SELL' : '유지 HOLD'}
                              </span>
                            </td>
                            <td className={`num ${act.delta_shares > 0 ? 'text-pos' : act.delta_shares < 0 ? 'text-neg' : ''}`}>
                              <strong>
                                {act.delta_shares > 0 ? `+${act.delta_shares}` : act.delta_shares}주
                              </strong>{' '}
                              <span style={{ fontSize: '0.78rem', color: 'var(--text-muted)' }}>
                                (보유 {act.current_qty}주)
                              </span>
                            </td>
                            <td className="num">{formatMoney(act.trade_amount_base, rebalanceRes.base_currency)}</td>
                            <td className="num">{act.post_weight_pct.toFixed(2)}%</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>

                  <div
                    className="cli-connect-box"
                    style={{
                      marginBlockStart: '0.95rem',
                      marginBlockEnd: 0,
                      display: 'flex',
                      flexWrap: 'wrap',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                      gap: '0.65rem',
                    }}
                  >
                    <div>
                      <strong style={{ fontSize: '0.88rem', display: 'flex', alignItems: 'center', gap: '0.35rem' }}>
                        <ShieldCheck size={16} color="#1d4ed8" aria-hidden="true" />
                        토스증권 Open API 주문 실행기 (내 PC 로컬 키 보안 연동)
                      </strong>
                      <div style={{ fontSize: '0.8rem', color: 'var(--text-muted)', marginBlockStart: '0.15rem' }}>
                        매도 우선 정렬 · KRX 호가단위 자동 보정 · 1단계 가상 검증(Dry-Run) 통과 후 2단계 승인으로 실전 주문을 전송합니다.
                      </div>
                    </div>
                    <div className="btn-group">
                      <button
                        type="button"
                        className="btn btn-sm btn-primary"
                        onClick={() => openTossModal('execute')}
                      >
                        <ShieldCheck size={14} aria-hidden="true" /> 가상 검증 & 실전 주문창 열기
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => openTossModal('orders')}
                      >
                        미체결 조회 · 주문 취소
                      </button>
                    </div>
                  </div>
                </>
              )}
            </section>
          </div>
        )}

        {/* ==================== PAGE 4: MONTE CARLO FUTURE SIMULATION ==================== */}
        {activePage === 'simulate' && (
          <div className="grid-2col">
            <section className="card" aria-labelledby={`${baseId}-sim-form-heading`}>
              <h2 id={`${baseId}-sim-form-heading`} className="card-title">
                <span>미래 예상 시뮬레이션 조건</span>
                <span className="badge badge-ok">{selectedSimPortfolio.tag}</span>
              </h2>

              <form
                aria-labelledby={`${baseId}-sim-form-heading`}
                onSubmit={(e) => {
                  e.preventDefault();
                  executeSimulation();
                }}
              >
                <div className="field">
                  <label htmlFor={`${baseId}-sim-target`}>시뮬레이션 대상 포트폴리오 선택</label>
                  <select
                    id={`${baseId}-sim-target`}
                    name="sim_target_portfolio"
                    value={selectedSimPortfolio.key}
                    onChange={(e) => {
                      lastSimulatedSigRef.current = '';
                      setSimTargetKey(e.target.value);
                    }}
                  >
                    <optgroup label="현재 편집기 포트폴리오">
                      <option value="current">현재 편집 중: {portfolioName}</option>
                    </optgroup>
                    {savedPortfolios.length > 0 && (
                      <optgroup label="저장된 내 포트폴리오">
                        {savedPortfolios.map((sp) => (
                          <option key={`saved-${sp.id}`} value={`saved:${sp.id}`}>
                            [저장됨] {sp.name} ({sp.base_currency})
                          </option>
                        ))}
                      </optgroup>
                    )}
                    {aiResult && aiResult.proposals.length > 0 && (
                      <optgroup label="AI 맞춤 설계 제안">
                        {aiResult.proposals.map((prop, idx) => (
                          <option key={`ai-${idx}`} value={`ai:${idx}`}>
                            [AI 제안] {prop.title} ({prop.style_tag})
                          </option>
                        ))}
                      </optgroup>
                    )}
                    {presets.length > 0 && (
                      <optgroup label="검증된 자산배분 프리셋">
                        {presets.map((pre, idx) => (
                          <option key={`preset-${idx}`} value={`preset:${idx}`}>
                            [프리셋] {pre.name} ({pre.base_currency})
                          </option>
                        ))}
                      </optgroup>
                    )}
                  </select>
                </div>

                <div
                  style={{
                    background: 'var(--surface-muted)',
                    border: '1px solid var(--border)',
                    padding: '0.65rem 0.75rem',
                    borderRadius: '0.5rem',
                    fontSize: '0.82rem',
                    marginBlockEnd: '0.9rem',
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.5rem', marginBlockEnd: '0.35rem' }}>
                    <strong>선택된 구성: {selectedSimPortfolio.name}</strong>
                    {selectedSimPortfolio.applyToEditor && (
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => selectedSimPortfolio.applyToEditor?.()}
                      >
                        편집기에도 적용
                      </button>
                    )}
                  </div>
                  <div style={{ color: 'var(--text-muted)' }}>
                    {selectedSimPortfolio.allocations.map((a) => `${a.ticker}(${a.name}) ${a.weight}%`).join(' · ')}
                  </div>
                </div>
                <div className="field">
                  <label htmlFor={`${baseId}-sim-horizon`}>
                    향후 투자 기간: <strong>{simHorizonYears}년</strong>
                  </label>
                  <div style={{ display: 'grid', gridTemplateColumns: '1fr 84px', gap: '0.5rem', alignItems: 'center' }}>
                    <input
                      type="range"
                      min={1}
                      max={40}
                      step={1}
                      aria-label="향후 투자 기간 슬라이더"
                      value={simHorizonYears}
                      onChange={(e) => setSimHorizonYears(Number(e.target.value))}
                    />
                    <input
                      id={`${baseId}-sim-horizon`}
                      name="sim_horizon_years"
                      type="number"
                      min={1}
                      max={40}
                      value={simHorizonYears}
                      onChange={(e) => setSimHorizonYears(Math.max(1, Math.min(40, Number(e.target.value) || 10)))}
                    />
                  </div>
                </div>

                <MoneyInput
                  label="초기 투자금"
                  name="sim_initial_capital"
                  currency={baseCurrency}
                  fxRate={fxRate}
                  value={initialCapital}
                  onChange={setInitialCapital}
                  onCurrencyChange={switchWorkspaceCurrency}
                />

                <MoneyInput
                  label="매월 적립금"
                  name="sim_monthly_contribution"
                  currency={baseCurrency}
                  fxRate={fxRate}
                  value={monthlyContribution}
                  onChange={setMonthlyContribution}
                  onCurrencyChange={switchWorkspaceCurrency}
                />

                <MoneyInput
                  label="목표 자산 금액 (달성 확률 계산)"
                  name="sim_goal_amount"
                  currency={baseCurrency}
                  fxRate={fxRate}
                  defaultKrwUnit="EOK"
                  value={simGoalAmount}
                  onChange={setSimGoalAmount}
                  onCurrencyChange={switchWorkspaceCurrency}
                />

                <div className="field-row">
                  <div className="field">
                    <label htmlFor={`${baseId}-sim-growth`}>매년 적립금 증액률 (%)</label>
                    <input
                      id={`${baseId}-sim-growth`}
                      name="sim_contrib_growth"
                      type="number"
                      min={0}
                      max={30}
                      step={0.5}
                      value={simContribGrowthPct}
                      onChange={(e) => setSimContribGrowthPct(Math.max(0, Number(e.target.value) || 0))}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor={`${baseId}-sim-infl`}>예상 연 물가상승률 (%)</label>
                    <input
                      id={`${baseId}-sim-infl`}
                      name="sim_inflation"
                      type="number"
                      min={0}
                      max={15}
                      step={0.1}
                      value={simInflationPct}
                      onChange={(e) => setSimInflationPct(Math.max(0, Number(e.target.value) || 0))}
                    />
                  </div>
                </div>

                <fieldset className="radio-fieldset">
                  <legend>상세 기준 시뮬레이션 모델 (실행 시 4종 모두 동시 비교)</legend>
                  <div className="radio-group" style={{ display: 'grid', gridTemplateColumns: '1fr', gap: '0.4rem' }}>
                    {(
                      [
                        ['GBM', '정규분포 몬테카를로 (기본 · 평균회귀 보정)'],
                        ['BOOTSTRAP', '역사적 블록 부트스트랩 (실제 연속 등락·장기 프록시)'],
                        ['REGIME_FAT_TAIL', '팻테일 · 위기 국면전환 (블랙스완·하방 위험 반영)'],
                        ['EARLY_CRASH', '초반 대폭락 스트레스 (투자 직후 위기 순서 리스크)'],
                      ] as const
                    ).map(([key, label]) => (
                      <label key={key} className="radio-item">
                        <input
                          type="radio"
                          name="sim_primary_model"
                          value={key}
                          checked={simPrimaryModel === key}
                          onChange={() => setSimPrimaryModel(key)}
                        />
                        {label}
                      </label>
                    ))}
                  </div>
                </fieldset>

                <fieldset className="radio-fieldset">
                  <legend>은퇴 후 월 생활비 인출(FIRE) 시뮬레이션</legend>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', marginBlockStart: '0.2rem' }}>
                    <input
                      id={`${baseId}-sim-fire-toggle`}
                      name="sim_enable_retirement"
                      type="checkbox"
                      checked={simEnableRetirement}
                      onChange={(e) => setSimEnableRetirement(e.target.checked)}
                    />
                    <label htmlFor={`${baseId}-sim-fire-toggle`} style={{ fontSize: '0.86rem', fontWeight: 600 }}>
                      적립 종료 후 매월 생활비 인출 시 자산 생존 확률 계산
                    </label>
                  </div>

                  {simEnableRetirement && (
                    <div style={{ marginBlockStart: '0.75rem' }}>
                      <div className="field">
                        <label htmlFor={`${baseId}-sim-ret-yrs`}>은퇴 인출 기간 (년)</label>
                        <input
                          id={`${baseId}-sim-ret-yrs`}
                          name="sim_retirement_years"
                          type="number"
                          min={5}
                          max={50}
                          value={simRetirementYears}
                          onChange={(e) =>
                            setSimRetirementYears(Math.max(1, Math.min(50, Number(e.target.value) || 25)))
                          }
                        />
                      </div>

                      <MoneyInput
                        label="희망 월 생활비 인출액 (현재 물가 기준)"
                        name="sim_monthly_withdrawal"
                        currency={baseCurrency}
                        fxRate={fxRate}
                        value={simMonthlyWithdrawal}
                        onChange={setSimMonthlyWithdrawal}
                        onCurrencyChange={switchWorkspaceCurrency}
                      />

                      <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
                        <input
                          id={`${baseId}-sim-fire-infl`}
                          name="sim_withdrawal_inflation_adjusted"
                          type="checkbox"
                          checked={simWithdrawalInflAdj}
                          onChange={(e) => setSimWithdrawalInflAdj(e.target.checked)}
                        />
                        <label htmlFor={`${baseId}-sim-fire-infl`} style={{ fontSize: '0.82rem' }}>
                          매년 물가상승률({simInflationPct}%)만큼 인출액 증액 (실질 구매력 유지)
                        </label>
                      </div>
                    </div>
                  )}
                </fieldset>

                <div
                  style={{
                    background: 'var(--surface-muted)',
                    padding: '0.65rem 0.75rem',
                    borderRadius: '0.5rem',
                    fontSize: '0.82rem',
                    color: 'var(--text-muted)',
                    marginBlockEnd: '0.9rem',
                  }}
                >
                  선택한 <strong>{selectedSimPortfolio.name}</strong>에 대해 정규분포·블록 부트스트랩·팻테일 국면전환·초반 폭락{' '}
                  <strong>4종 시뮬레이션(각 1,000경로)</strong>을 동시 실행해 비교합니다.
                </div>

                <div style={{ display: 'grid', gap: '0.5rem' }}>
                  <button type="submit" className="btn btn-primary" style={{ inlineSize: '100%' }} disabled={simLoading}>
                    <TrendingUp size={16} aria-hidden="true" />
                    {simLoading ? '4종 시뮬레이션 × 1,000회 경로 계산 중...' : '다중 모델 미래 시뮬레이션 비교 실행'}
                  </button>
                  <button
                    type="button"
                    className="btn"
                    style={{ inlineSize: '100%' }}
                    disabled={simLoading}
                    onClick={() => void executeSimulation(undefined, undefined, undefined, true)}
                  >
                    <RefreshCw size={15} aria-hidden="true" />
                    {simLoading ? '최신 증시·환율 시세 불러오는 중...' : '최신 시세 강제 새로고침 후 시뮬레이션'}
                  </button>
                </div>
              </form>
            </section>

            <section>
              {simulationRes && (
                <SimulationComparePanel
                  portfolioName={selectedSimPortfolio.name}
                  res={simulationRes}
                  activeModelKey={simPrimaryModel}
                  onSelectModel={setSimPrimaryModel}
                  onQuickEnableRetirement={() => {
                    setSimEnableRetirement(true);
                    void executeSimulation(undefined, undefined, true);
                  }}
                />
              )}
            </section>
          </div>
        )}
      </main>

      {/* ==================== MODAL 1: PRESETS (`closedby="any"`) ==================== */}
      <dialog
        ref={presetDialogRef}
        className="app-dialog"
        aria-labelledby={`${baseId}-preset-dlg-title`}
        {...({ closedby: 'any' } as Record<string, string>)}
      >
        <div className="card-title">
          <span id={`${baseId}-preset-dlg-title`}>검증된 자산배분 프리셋 템플릿</span>
          <button type="button" className="btn btn-sm" onClick={() => presetDialogRef.current?.close()}>
            닫기
          </button>
        </div>
        <div className="proposal-grid">
          {presets.map((p) => (
            <article key={p.name} className="proposal-card">
              <div>
                <span className="badge">{p.base_currency} 기준</span>
                <h3 style={{ margin: '0.45rem 0 0.3rem', fontSize: '1rem' }}>{p.name}</h3>
                <p style={{ fontSize: '0.84rem', color: 'var(--text-muted)', margin: '0 0 0.6rem' }}>{p.description}</p>
                <ul style={{ listStyle: 'none', padding: 0, margin: 0, fontSize: '0.83rem' }}>
                  {p.allocations.map((a) => (
                    <li key={a.ticker} style={{ display: 'flex', justifyContent: 'space-between', paddingBlock: '0.15rem' }}>
                      <span>
                        <strong>{a.ticker}</strong> {a.name}
                      </span>
                      <strong>{a.weight}%</strong>
                    </li>
                  ))}
                </ul>
                <div style={{ marginBlockStart: '0.6rem' }}>
                  <PresetEvidencePanel ev={p.id != null ? evidenceByPresetId.get(p.id) : undefined} loading={evidenceLoading} />
                </div>
              </div>
              <div className="btn-group" style={{ display: 'grid', gridTemplateColumns: '1fr 1fr' }}>
                <button type="button" className="btn btn-primary btn-sm" onClick={() => loadPortfolioRecord(p)}>
                  편집기로 시작
                </button>
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => jumpToSimulateTarget(`preset:${presets.indexOf(p)}`)}
                >
                  <TrendingUp size={14} /> 시뮬레이션
                </button>
              </div>
            </article>
          ))}
        </div>
      </dialog>

      {/* ==================== MODAL 2: SAVED PORTFOLIOS EXPORT & IMPORT (`closedby="any"`) ==================== */}
      <SavedPortfoliosModal
        dialogRef={savedDialogRef}
        savedPortfolios={savedPortfolios}
        storedInBrowser={storageMode === 'browser'}
        onLoadPortfolio={loadPortfolioRecord}
        onSimulatePortfolio={(id) => jumpToSimulateTarget(`saved:${id}`)}
        onDeletePortfolio={async (id) => {
          await userData.deletePortfolio(id);
          setSavedPortfolios(await userData.listPortfolios());
        }}
        onImportPortfolios={async (rawJson: string, mode: PortfolioImportMode) => {
          const res = await userData.importPortfolios(rawJson, mode);
          setSavedPortfolios(res.portfolios);
          setStatusMsg({
            type: 'info',
            text: `저장 목록 반영 완료 (추가 ${res.added_count}개 · 업데이트 ${res.updated_count}개 · 총 ${res.total_count}개)`,
          });
          return res;
        }}
      />

      {/* ==================== MODAL 3: REPORT EXPORT (`closedby="any"`) ==================== */}
      <dialog
        ref={reportDialogRef}
        className="app-dialog"
        aria-labelledby={`${baseId}-report-dlg-title`}
        {...({ closedby: 'any' } as Record<string, string>)}
      >
        <div className="card-title">
          <span id={`${baseId}-report-dlg-title`}>포트폴리오 투자 계획서 미리보기 & 내보내기</span>
          <div className="btn-group">
            <button type="button" className="btn btn-sm btn-primary" onClick={printReportAsPdf} disabled={!reportHtml}>
              <Download size={14} /> PDF 저장 / 인쇄
            </button>
            <button type="button" className="btn btn-sm" onClick={downloadHtmlFile} disabled={!reportHtml}>
              HTML 저장
            </button>
            <button type="button" className="btn btn-sm" onClick={downloadMarkdownFile}>
              Markdown 저장
            </button>
            <button type="button" className="btn btn-sm" onClick={() => reportDialogRef.current?.close()}>
              닫기
            </button>
          </div>
        </div>
        <p style={{ margin: '0 0 0.5rem', fontSize: '0.8rem', color: 'var(--text-muted)' }}>
          PDF 저장: 인쇄 창에서 대상(프린터)을 <strong>PDF로 저장</strong>으로 고르세요. 백테스트·리밸런싱·시뮬레이션은 실행한 것만
          계획서에 들어갑니다.
        </p>
        <iframe
          ref={reportFrameRef}
          title="투자 계획서 미리보기"
          className="report-frame"
          sandbox="allow-same-origin allow-modals"
          srcDoc={reportHtml}
        />
      </dialog>

      {/* ==================== MODAL 4: VISITOR PC CLI BRIDGE & PASTE (`closedby="any"`) ==================== */}
      <ClientCliModal
        dialogRef={cliDialogRef}
        initialTab={cliModalTab}
        localBridge={localBridge}
        pairedBridge={pairedBridge}
        bridgeChecking={bridgeChecking}
        onProbeLocalhost={probeLocalhostCli}
        pairingNumber={pairingNumber}
        onConnectPairingCode={connectPairingCode}
        onRefreshPairing={() => void (pairedBridge && refreshPairing(pairedBridge.code, pairedBridge.token))}
        onDisconnectPairing={disconnectPairing}
        promptBundle={promptBundle}
        promptLoading={promptLoading}
        onRefreshPrompt={refreshPromptBundle}
        onSubmitRawCliOutput={handleApplyRawCliOutput}
      />

      {/* ==================== MODAL 5: TOSS SECURITIES OPEN API BROKER (`closedby="any"`) ==================== */}
      <TossBrokerModal
        dialogRef={tossDialogRef}
        initialTab={tossModalTab}
        rebalanceRes={rebalanceRes}
        baseCurrency={baseCurrency}
        fxRate={fxRate}
        serverTossStatus={health?.toss}
        localBridge={localBridge}
        pairedBridge={pairedBridge}
        onOpenCliBridgeModal={() => {
          tossDialogRef.current?.close();
          openCliModal('bridge');
        }}
        onProbeLocalhost={probeLocalhostCli}
        onApplySyncedHoldings={handleApplySyncedTossHoldings}
      />
    </div>
  );
}
