import type {
  AIDesignResponse,
  AIExecutionTarget,
  AIPromptResponse,
  AIProviderType,
  AllocationItem,
  BacktestResponse,
  BridgeStatusResponse,
  CurrencyCode,
  DiscoverResponse,
  HealthStatus,
  HoldingItem,
  InstrumentInfo,
  InterviewMessage,
  InvestorProfile,
  LocalhostBridgeHealth,
  MarketRefreshResponse,
  PortfolioBackupBundle,
  PortfolioImportMode,
  PortfolioImportResponse,
  PortfolioRecord,
  PresetEvidenceResponse,
  RebalanceFreq,
  RebalanceResponse,
  SimulationModelKey,
  SimulationResponse,
  TossCancelOrderResponse,
  TossConfigStatus,
  TossExecuteOrdersResponse,
  TossOrderLineRequest,
  TossOrdersListResponse,
  TossSyncResponse,
} from './types';

export interface TossRouteOptions {
  useLocalhostBridge?: boolean;
  localhostBaseUrl?: string;
  bridgeCode?: string;
  bridgeToken?: string;
}

function bridgeAuth(token?: string): Record<string, string> {
  return token ? { 'X-Bridge-Token': token } : {};
}

async function requestTossEndpoint<T>(
  localPath: string,
  serverPath: string,
  method: 'GET' | 'POST',
  payload: Record<string, unknown> | undefined,
  route?: TossRouteOptions,
): Promise<T> {
  if (route?.useLocalhostBridge) {
    const base = (route.localhostBaseUrl || 'http://127.0.0.1:8766').replace(/\/$/, '');
    let res: Response;
    try {
      res = await fetch(`${base}${localPath}`, {
        method,
        headers: method === 'POST' ? { 'Content-Type': 'application/json' } : undefined,
        body: method === 'POST' ? JSON.stringify(payload || {}) : undefined,
      });
    } catch {
      throw new Error('내 PC 로컬 브리지(127.0.0.1:8766)와 통신할 수 없습니다. 터미널에서 브리지가 실행 중인지 확인해 주세요.');
    }
    const body = (await res.json().catch(() => ({}))) as Record<string, unknown>;
    if (!res.ok || (!('results' in body) && body.ok === false)) {
      throw new Error(String(body.error || body.detail || `토스증권 로컬 브리지 요청 실패 (${res.status})`));
    }
    return body as T;
  }

  const code = route?.bridgeCode?.trim() || '';
  if (method === 'GET') {
    const qs = code ? `?bridge_code=${encodeURIComponent(code)}` : '';
    return requestJson<T>(`${serverPath}${qs}`, { headers: bridgeAuth(route?.bridgeToken) });
  }
  return requestJson<T>(serverPath, {
    method: 'POST',
    headers: bridgeAuth(route?.bridgeToken),
    body: JSON.stringify({ ...(payload || {}), bridge_code: code }),
  });
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
  });
  if (!res.ok) {
    let detail = `요청 실패 (${res.status})`;
    try {
      const body = await res.json();
      // 422 validation errors arrive as a list
      if (Array.isArray(body?.detail)) detail = body.detail.map((d: { msg?: string }) => d.msg).join(' / ');
      else if (body?.detail) detail = String(body.detail);
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export const api = {
  getHealth: () => requestJson<HealthStatus>('/api/health'),

  refreshMarketPrices: (tickers: string[], include_proxies = true) =>
    requestJson<MarketRefreshResponse>('/api/market/refresh', {
      method: 'POST',
      body: JSON.stringify({ tickers, include_proxies }),
    }),

  searchInstruments: (q: string) =>
    requestJson<InstrumentInfo[]>(`/api/instruments/search?q=${encodeURIComponent(q)}&limit=12`),

  getPresets: () => requestJson<PortfolioRecord[]>('/api/presets'),

  getPresetEvidence: () => requestJson<PresetEvidenceResponse>('/api/presets/evidence'),

  discoverPortfolios: (payload: {
    query: string;
    market_filter: 'ALL' | 'KR' | 'US' | 'MIXED';
    account_filter: 'ALL' | 'GENERAL' | 'PENSION' | 'ISA' | 'IRP';
    risk_filter: 'ALL' | 'CONSERVATIVE' | 'MODERATE' | 'AGGRESSIVE' | 'MAX_RETURN';
    goal_filter: 'ALL' | 'GROWTH' | 'BALANCED' | 'RETIREMENT' | 'DIVIDEND';
    source_filter: 'ALL' | 'CATALOG' | 'SAVED';
    sort_by: 'MATCH' | 'DIVIDEND' | 'LOW_RISK' | 'EQUITY_HIGH';
    profile: InvestorProfile;
    holdings: HoldingItem[];
    saved_portfolios: PortfolioRecord[];
  }) =>
    requestJson<DiscoverResponse>('/api/portfolios/discover', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  getStorageMode: () => requestJson<{ mode: 'server' | 'browser' }>('/api/storage-mode').then((res) => res.mode),

  listPortfolios: () => requestJson<PortfolioRecord[]>('/api/portfolios'),

  exportPortfolios: () => requestJson<PortfolioBackupBundle>('/api/portfolios/export'),

  importPortfolios: (payload: {
    raw_json?: string;
    portfolios?: PortfolioRecord[];
    mode: PortfolioImportMode;
  }) =>
    requestJson<PortfolioImportResponse>('/api/portfolios/import', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  parsePortfolios: (raw_json: string) =>
    requestJson<PortfolioRecord[]>('/api/portfolios/parse', {
      method: 'POST',
      body: JSON.stringify({ raw_json }),
    }),

  savePortfolio: (record: PortfolioRecord) =>
    requestJson<PortfolioRecord>('/api/portfolios', {
      method: 'POST',
      body: JSON.stringify(record),
    }),

  deletePortfolio: (id: number) =>
    requestJson<{ deleted: boolean }>(`/api/portfolios/${id}`, { method: 'DELETE' }),

  getHoldings: () => requestJson<HoldingItem[]>('/api/holdings'),

  saveHoldings: (items: HoldingItem[]) =>
    requestJson<HoldingItem[]>('/api/holdings', {
      method: 'PUT',
      body: JSON.stringify(items),
    }),

  priceHoldings: (items: HoldingItem[]) =>
    requestJson<HoldingItem[]>('/api/holdings/price', {
      method: 'POST',
      body: JSON.stringify(items),
    }),

  uploadHoldingsCsv: async (file: File, save: boolean): Promise<HoldingItem[]> => {
    const fd = new FormData();
    fd.append('file', file);
    const res = await fetch(`/api/holdings/upload-csv?save=${save}`, {
      method: 'POST',
      body: fd,
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body?.detail || 'CSV 업로드에 실패했습니다.');
    }
    return res.json();
  },

  runBacktest: (payload: {
    allocations: AllocationItem[];
    lookback_years: number;
    initial_capital: number;
    monthly_contribution: number;
    base_currency: CurrencyCode;
    rebalance_freq: RebalanceFreq;
    benchmark: string;
    force_refresh?: boolean;
  }) =>
    requestJson<BacktestResponse>('/api/backtest', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  optimizeWeights: (payload: {
    allocations: AllocationItem[];
    method: 'EQUAL' | 'INVERSE_VOL' | 'MAX_SHARPE' | 'MIN_VOL' | 'MAX_RETURN';
    lookback_years: number;
    base_currency: CurrencyCode;
    locked_tickers: Record<string, number>;
  }) =>
    requestJson<AllocationItem[]>('/api/optimize', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  calculateRebalance: (payload: {
    allocations: AllocationItem[];
    holdings: HoldingItem[];
    additional_cash: number;
    base_currency: CurrencyCode;
    buy_only: boolean;
    fractional_us: boolean;
  }) =>
    requestJson<RebalanceResponse>('/api/rebalance', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  runSimulation: (payload: {
    allocations: AllocationItem[];
    horizon_years: number;
    lookback_years: number;
    initial_capital: number;
    monthly_contribution: number;
    annual_contribution_growth_pct: number;
    inflation_pct: number;
    goal_amount: number;
    base_currency: CurrencyCode;
    primary_model?: SimulationModelKey;
    retirement_years?: number;
    monthly_withdrawal?: number;
    withdrawal_inflation_adjusted?: boolean;
    force_refresh?: boolean;
  }) =>
    requestJson<SimulationResponse>('/api/simulate', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  designWithAI: ({ bridge_token, ...payload }: {
    profile: InvestorProfile;
    messages: InterviewMessage[];
    holdings: HoldingItem[];
    provider: AIProviderType;
    gemini_model: string;
    claude_model: string;
    execution_target?: AIExecutionTarget;
    bridge_code?: string;
    bridge_token?: string;
  }) =>
    requestJson<AIDesignResponse>('/api/ai/design', {
      method: 'POST',
      headers: bridgeAuth(bridge_token),
      body: JSON.stringify(payload),
    }),

  buildAIPrompt: (payload: {
    profile: InvestorProfile;
    messages: InterviewMessage[];
    holdings: HoldingItem[];
    provider: AIProviderType;
    gemini_model: string;
    claude_model: string;
  }) =>
    requestJson<AIPromptResponse>('/api/ai/prompt', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  parseAIRawOutput: (payload: {
    profile: InvestorProfile;
    raw_output: string;
    provider_used?: string;
  }) =>
    requestJson<AIDesignResponse>('/api/ai/parse', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  getBridgeStatus: (code: string, token?: string) =>
    requestJson<BridgeStatusResponse>(`/api/cli-bridge/status/${encodeURIComponent(code.trim())}`, {
      headers: bridgeAuth(token),
    }),

  /** Resolves once the person at the PC has approved this browser in the terminal */
  pairBridge: (code: string, confirmNumber: string) =>
    requestJson<{ bridge_token: string }>('/api/cli-bridge/pair', {
      method: 'POST',
      body: JSON.stringify({ code, confirm_number: confirmNumber }),
    }).then((res) => res.bridge_token),

  unpairBridge: (code: string, token: string) =>
    requestJson<{ ok: boolean }>('/api/cli-bridge/unpair', {
      method: 'POST',
      headers: bridgeAuth(token),
      body: JSON.stringify({ code }),
    }),

  probeLocalhostBridge: async (baseUrl = 'http://127.0.0.1:8766'): Promise<LocalhostBridgeHealth | null> => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 1400);
    try {
      const res = await fetch(`${baseUrl.replace(/\/$/, '')}/health`, {
        method: 'GET',
        signal: controller.signal,
      });
      if (!res.ok) return null;
      const data = (await res.json()) as LocalhostBridgeHealth;
      return data?.status === 'ok' ? data : null;
    } catch {
      return null;
    } finally {
      window.clearTimeout(timer);
    }
  },

  invokeLocalhostBridge: async (
    payload: {
      provider: AIProviderType;
      prompt: string;
      gemini_model: string;
      claude_model: string;
    },
    baseUrl = 'http://127.0.0.1:8766',
  ): Promise<{ ok: boolean; provider_used: string; raw_output: string; error?: string }> => {
    let res: Response;
    try {
      res = await fetch(`${baseUrl.replace(/\/$/, '')}/invoke`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
    } catch {
      throw new Error('내 PC 로컬 브리지(127.0.0.1)와 통신할 수 없습니다. 터미널에서 브리지가 실행 중인지 확인해 주세요.');
    }
    const body = (await res.json().catch(() => ({}))) as {
      ok?: boolean;
      provider_used?: string;
      raw_output?: string;
      error?: string;
    };
    if (!res.ok || !body.ok || !body.raw_output) {
      throw new Error(body.error || `내 PC CLI 실행에 실패했습니다 (${res.status}).`);
    }
    return {
      ok: true,
      provider_used: body.provider_used || '내 PC CLI',
      raw_output: body.raw_output,
    };
  },

  exportMarkdown: async (payload: {
    portfolio: PortfolioRecord;
    backtest?: BacktestResponse | null;
    rebalance?: RebalanceResponse | null;
    simulation?: SimulationResponse | null;
  }): Promise<string> => {
    const res = await fetch('/api/export/markdown', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!res.ok) throw new Error('리포트 생성에 실패했습니다.');
    return res.text();
  },

  exportHtml: async (payload: {
    portfolio: PortfolioRecord;
    backtest?: BacktestResponse | null;
    rebalance?: RebalanceResponse | null;
    simulation?: SimulationResponse | null;
  }): Promise<string> => {
    const res = await fetch('/api/export/html', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!res.ok) throw new Error('HTML 계획서 생성에 실패했습니다.');
    return res.text();
  },

  downloadRebalanceCsv: async (rebalance: RebalanceResponse): Promise<void> => {
    const res = await fetch('/api/export/rebalance-csv', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(rebalance),
    });
    if (!res.ok) throw new Error('CSV 내보내기에 실패했습니다.');
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'portfoliolab_rebalance_orders.csv';
    a.click();
    URL.revokeObjectURL(url);
  },

  getTossStatus: (route?: TossRouteOptions) =>
    requestTossEndpoint<{ ok: boolean } & TossConfigStatus>(
      '/toss/status',
      '/api/toss/status',
      'GET',
      undefined,
      route,
    ),

  syncTossAccount: (accountSeq?: number | null, route?: TossRouteOptions) =>
    requestTossEndpoint<TossSyncResponse>(
      '/toss/sync',
      '/api/toss/sync',
      'POST',
      { account_seq: accountSeq ?? null },
      route,
    ),

  executeTossOrders: (
    payload: {
      account_seq?: number | null;
      dry_run: boolean;
      confirm_live: boolean;
      halt_buy_on_sell_error: boolean;
      request_id?: string;
      max_total_krw: number;
      fx_usdkrw: number;
      orders: TossOrderLineRequest[];
    },
    route?: TossRouteOptions,
  ) =>
    requestTossEndpoint<TossExecuteOrdersResponse>(
      '/toss/orders/execute',
      '/api/toss/orders/execute',
      'POST',
      payload,
      route,
    ),

  listTossOrders: (
    payload: {
      account_seq?: number | null;
      status_filter: 'OPEN' | 'CLOSED';
    },
    route?: TossRouteOptions,
  ) =>
    requestTossEndpoint<TossOrdersListResponse>(
      '/toss/orders/list',
      '/api/toss/orders/list',
      'POST',
      payload,
      route,
    ),

  cancelTossOrder: (
    payload: {
      order_id: string;
      account_seq?: number | null;
    },
    route?: TossRouteOptions,
  ) =>
    requestTossEndpoint<TossCancelOrderResponse>(
      '/toss/orders/cancel',
      '/api/toss/orders/cancel',
      'POST',
      payload,
      route,
    ),
};
