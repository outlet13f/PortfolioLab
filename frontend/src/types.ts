export type AssetClass =
  | 'US_EQUITY'
  | 'KR_EQUITY'
  | 'GLOBAL_EQUITY'
  | 'BOND'
  | 'GOLD_COMMODITY'
  | 'REIT'
  | 'CASH_SHORT';

export type MarketType = 'US' | 'KR';
export type CurrencyCode = 'USD' | 'KRW';
export type AccountType = 'GENERAL' | 'PENSION' | 'ISA' | 'IRP';
export type RebalanceFreq = 'NONE' | 'MONTHLY' | 'QUARTERLY' | 'YEARLY' | 'BAND_5';
export type AIProviderType = 'auto' | 'gemini' | 'claude' | 'rule';
export type AIExecutionTarget = 'auto' | 'server' | 'client_bridge';
export type SimulationModelKey = 'GBM' | 'BOOTSTRAP' | 'REGIME_FAT_TAIL' | 'EARLY_CRASH';

export interface InstrumentInfo {
  ticker: string;
  name: string;
  market: MarketType;
  currency: CurrencyCode;
  asset_class: AssetClass;
  expense_ratio?: number | null;
  dividend_yield_est?: number | null;
  description: string;
}

export interface AllocationItem {
  ticker: string;
  name: string;
  market: MarketType;
  currency: CurrencyCode;
  asset_class: AssetClass;
  weight: number;
  rationale: string;
}

export interface InvestorProfile {
  goal: 'GROWTH' | 'BALANCED' | 'RETIREMENT' | 'DIVIDEND';
  horizon_years: number;
  risk_tolerance: 'CONSERVATIVE' | 'MODERATE' | 'AGGRESSIVE' | 'MAX_RETURN';
  max_drawdown_limit: number;
  initial_capital: number;
  monthly_contribution: number;
  base_currency: CurrencyCode;
  market_preference: 'US_ONLY' | 'KR_ONLY' | 'MIXED';
  account_type: AccountType;
  dividend_preference: 'LOW' | 'MEDIUM' | 'HIGH';
  notes: string;
}

export interface PortfolioRecord {
  id?: number | null;
  name: string;
  description: string;
  base_currency: CurrencyCode;
  benchmark: string;
  rebalance_freq: RebalanceFreq;
  allocations: AllocationItem[];
  profile?: InvestorProfile | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export type PortfolioImportMode = 'merge' | 'append' | 'replace';

export interface PortfolioBackupBundle {
  format: string;
  version: number;
  exported_at: string;
  count: number;
  portfolios: PortfolioRecord[];
}

export interface PortfolioImportResponse {
  added_count: number;
  updated_count: number;
  total_count: number;
  portfolios: PortfolioRecord[];
}

export interface MarketRefreshResponse {
  refreshed_tickers: string[];
  latest_dates: Record<string, string>;
  fx_usdkrw: number;
  refreshed_at: string;
}

export interface HoldingItem {
  id?: number | null;
  ticker: string;
  name: string;
  market: MarketType;
  currency: CurrencyCode;
  account_type: AccountType;
  quantity: number;
  avg_cost: number;
  current_price?: number | null;
}

export interface BacktestMetrics {
  start_date: string;
  end_date: string;
  trading_days: number;
  initial_capital: number;
  total_invested: number;
  final_value: number;
  total_return_pct: number;
  cagr_pct: number;
  volatility_pct: number;
  max_drawdown_pct: number;
  sharpe_ratio: number;
  sortino_ratio: number;
  best_year_pct?: number | null;
  worst_year_pct?: number | null;
  est_dividend_yield_pct: number;
}

export interface BacktestResponse {
  base_currency: CurrencyCode;
  fx_rate_used: number;
  portfolio_metrics: BacktestMetrics;
  benchmark_ticker: string;
  benchmark_metrics?: BacktestMetrics | null;
  equity_curve: Array<Record<string, number | string>>;
  drawdown_curve: Array<Record<string, number | string>>;
  annual_returns: Array<Record<string, number>>;
  correlation_matrix: Record<string, Record<string, number>>;
  individual_stats: Array<Record<string, number | string>>;
  warnings: string[];
}

export interface RebalanceAction {
  ticker: string;
  name: string;
  market: MarketType;
  currency: CurrencyCode;
  current_qty: number;
  price_native: number;
  price_base: number;
  current_value_base: number;
  current_weight_pct: number;
  target_weight_pct: number;
  drift_pct: number;
  target_value_base: number;
  delta_shares: number;
  action: 'BUY' | 'SELL' | 'HOLD';
  trade_amount_native: number;
  trade_amount_base: number;
  post_value_base: number;
  post_weight_pct: number;
}

export interface RebalanceResponse {
  base_currency: CurrencyCode;
  fx_usdkrw: number;
  current_holdings_value: number;
  additional_cash: number;
  total_portfolio_budget: number;
  estimated_cash_remaining: number;
  buy_only: boolean;
  fractional_us: boolean;
  actions: RebalanceAction[];
  unmapped_holdings: RebalanceAction[];
}

export interface InterviewMessage {
  role: 'user' | 'assistant';
  content: string;
}

export interface PortfolioProposal {
  title: string;
  style_tag: string;
  summary: string;
  rebalance_freq: RebalanceFreq;
  benchmark: string;
  allocations: AllocationItem[];
  key_risks: string[];
  metrics?: BacktestMetrics | null;
}

export interface AIDesignResponse {
  provider_used: string;
  advisor_commentary: string;
  follow_up_questions: string[];
  proposals: PortfolioProposal[];
}

export interface AIPromptResponse {
  prompt: string;
  bash_gemini_cmd: string;
  bash_claude_cmd: string;
  ps_gemini_cmd: string;
  ps_claude_cmd: string;
}

export interface TossConfigStatus {
  configured: boolean;
  client_id_hint: string;
  default_account_seq?: number | null;
  source: string;
  config_path: string;
}

export interface TossAccountInfo {
  account_seq: number;
  account_no_masked: string;
  account_type: string;
  mapped_account_type: AccountType;
  label: string;
}

export interface TossSyncResponse {
  ok: boolean;
  accounts: TossAccountInfo[];
  selected_account_seq: number;
  holdings: HoldingItem[];
  cash_krw: number;
  cash_usd: number;
}

export interface TossOrderLineRequest {
  symbol: string;
  name: string;
  market: MarketType;
  currency: CurrencyCode;
  side: 'BUY' | 'SELL';
  order_type: 'LIMIT' | 'MARKET';
  /** Whole shares; 0 when one of the two fractional sizes is used instead */
  quantity: number;
  /** US market buy for this many dollars */
  order_amount: number;
  /** US market sell of a fractional number of shares */
  fractional_quantity: number;
  price: number;
  is_etf: boolean;
}

export interface TossOrderExecutionItem {
  symbol: string;
  name: string;
  side: 'BUY' | 'SELL';
  order_type: 'LIMIT' | 'MARKET';
  quantity: number;
  size_label?: string;
  price: string;
  currency: CurrencyCode;
  est_amount_native: number;
  status: 'DRY_RUN_OK' | 'SUBMITTED' | 'FAILED' | 'SKIPPED';
  order_id: string;
  client_order_id: string;
  message: string;
  toss_payload: Record<string, string>;
}

export interface TossExecuteOrdersResponse {
  ok: boolean;
  dry_run: boolean;
  selected_account_seq?: number | null;
  submitted_count: number;
  failed_count: number;
  skipped_count: number;
  gross_order_krw: number;
  cash_check_note: string;
  results: TossOrderExecutionItem[];
}

export interface TossOrderRecord {
  order_id: string;
  client_order_id: string;
  symbol: string;
  name: string;
  side: string;
  order_type: string;
  status: string;
  quantity: number;
  filled_quantity: number;
  average_filled_price?: number;
  order_amount?: number;
  price: number;
}

export interface TossOrdersListResponse {
  ok: boolean;
  selected_account_seq: number;
  accounts: TossAccountInfo[];
  status_filter: 'OPEN' | 'CLOSED';
  orders: TossOrderRecord[];
}

export interface TossCancelOrderResponse {
  ok: boolean;
  order_id: string;
  selected_account_seq: number;
  raw?: unknown;
}

export interface ClientCLIProviderMap {
  gemini?: { available: boolean };
  claude?: { available: boolean };
}

export interface BridgeStatusResponse {
  found: boolean;
  online: boolean;
  /** This browser was approved on the PC; otherwise the PC's details are empty */
  paired: boolean;
  code: string;
  platform: string;
  ai_providers: ClientCLIProviderMap;
  toss?: TossConfigStatus;
  last_seen_sec?: number | null;
}

/** A PC whose user approved this browser, with the token that proves it */
export interface PairedBridge extends BridgeStatusResponse {
  token: string;
}

export interface LocalhostBridgeHealth {
  status: string;
  mode: string;
  pairing_code?: string;
  relay_connected?: boolean;
  server_url?: string;
  platform: string;
  ai_providers: ClientCLIProviderMap;
  toss?: TossConfigStatus;
}

export interface ModelOption {
  value: string;
  label: string;
}

export interface SimulationYearPoint {
  year: number;
  invested: number;
  p10: number;
  p25: number;
  p50: number;
  p75: number;
  p90: number;
  real_p50: number;
  est_monthly_dividend_p50: number;
}

export interface SimulationSummary {
  horizon_years: number;
  num_paths: number;
  expected_annual_return_pct: number;
  expected_volatility_pct: number;
  est_dividend_yield_pct: number;
  total_invested: number;
  final_p10: number;
  final_p50: number;
  final_p90: number;
  real_final_p50: number;
  est_monthly_dividend_p50: number;
  est_safe_withdrawal_monthly_p50: number;
  goal_amount: number;
  goal_achievement_prob_pct: number;
  expected_goal_year?: number | null;
}

export interface SimulationScenario {
  key: 'BASE' | 'LOWER' | 'HISTORICAL';
  label: string;
  expected_annual_return_pct: number;
  final_p50: number;
  goal_achievement_prob_pct: number;
}

export interface SimulationBasis {
  data_start: string;
  data_end: string;
  data_years: number;
  lookback_years_requested: number;
  hist_cagr_pct: number;
  equilibrium_return_pct: number;
  hist_weight_pct: number;
  expected_annual_return_pct: number;
  volatility_pct: number;
  hist_max_drawdown_pct: number;
  hist_worst_12m_pct: number | null;
  hist_worst_month_pct: number;
  model_worst_month_prob_pct: number;
  num_paths: number;
  scenarios: SimulationScenario[];
  cautions: string[];
}

export interface RetirementYearPoint {
  year: number;
  retirement_year: number;
  p10: number;
  p25: number;
  p50: number;
  p75: number;
  p90: number;
  real_p50: number;
  survival_prob_pct: number;
  monthly_withdrawal_nominal: number;
}

export interface RetirementSimulationResult {
  retirement_years: number;
  monthly_withdrawal_real: number;
  first_year_monthly_withdrawal_nominal: number;
  withdrawal_inflation_adjusted: boolean;
  survival_prob_pct: number;
  depletion_prob_pct: number;
  median_depletion_years?: number | null;
  final_p10: number;
  final_p50: number;
  final_p90: number;
  real_final_p50: number;
  safe_monthly_withdrawal_90pct: number;
  yearly_projections: RetirementYearPoint[];
}

export interface SimulationModelResult {
  key: SimulationModelKey;
  label: string;
  short_label: string;
  methodology: string;
  data_note: string;
  summary: SimulationSummary;
  median_path_mdd_pct: number;
  p90_path_mdd_pct: number;
  yearly_projections: SimulationYearPoint[];
  retirement?: RetirementSimulationResult | null;
}

export interface SimulationResponse {
  base_currency: CurrencyCode;
  fx_rate_used: number;
  primary_model?: SimulationModelKey;
  summary: SimulationSummary;
  yearly_projections: SimulationYearPoint[];
  warnings: string[];
  basis?: SimulationBasis | null;
  model_comparisons?: SimulationModelResult[];
  retirement?: RetirementSimulationResult | null;
}

export interface DiscoverPortfolioItem {
  key: string;
  source: 'CATALOG' | 'SAVED';
  saved_id?: number | null;
  name: string;
  guru_or_theme: string;
  description: string;
  tags: string[];
  goal: 'GROWTH' | 'BALANCED' | 'RETIREMENT' | 'DIVIDEND';
  risk_level: 'CONSERVATIVE' | 'MODERATE' | 'AGGRESSIVE' | 'MAX_RETURN';
  market_focus: 'KR' | 'US' | 'MIXED';
  compatible_accounts: AccountType[];
  equity_weight_pct: number;
  safe_weight_pct: number;
  est_dividend_yield_pct: number;
  expected_mdd_hint_pct: number;
  mdd_pct: number;
  mdd_source: 'MEASURED' | 'EXTENDED' | 'ESTIMATE';
  mdd_years: number | null;
  base_currency: CurrencyCode;
  benchmark: string;
  rebalance_freq: RebalanceFreq;
  allocations: AllocationItem[];
  match_score: number;
  match_reasons: string[];
}

export interface DiscoverResponse {
  total_count: number;
  top_recommendations: DiscoverPortfolioItem[];
  results: DiscoverPortfolioItem[];
}

export interface HealthStatus {
  status: string;
  ai_providers: Record<
    string,
    {
      available: boolean;
      /** The CLI itself is installed, not only an API key */
      cli: boolean;
      api_key?: boolean;
      models?: ModelOption[];
      default_model?: string;
    }
  >;
  toss?: TossConfigStatus;
  fx_usdkrw: number;
}

export interface StressWindowResult {
  key: string;
  label: string;
  start: string;
  end: string;
  covered: boolean;
  portfolio_drawdown_pct: number | null;
  portfolio_return_pct: number | null;
  recovery_months: number | null;
  recovered: boolean | null;
  benchmark_drawdown_pct: number | null;
  benchmark_recovery_months: number | null;
  benchmark_recovered: boolean | null;
}

export interface HoldingPeriodStat {
  years: number;
  samples: number;
  loss_probability_pct: number;
  worst_return_pct: number;
  median_annual_return_pct: number;
}

export interface EvidenceRun {
  data_kind: 'MEASURED' | 'EXTENDED';
  start_date: string;
  end_date: string;
  years: number;
  cagr_pct: number;
  max_drawdown_pct: number;
  max_drawdown_date: string;
  max_drawdown_peak_date: string;
  max_drawdown_recovery_date: string | null;
  max_drawdown_recovery_months: number | null;
  volatility_pct: number;
  sharpe_ratio: number;
  worst_year_pct: number | null;
  benchmark_ticker: string;
  benchmark_cagr_pct: number | null;
  benchmark_max_drawdown_pct: number | null;
  stress: StressWindowResult[];
  holding_periods: HoldingPeriodStat[];
}

export interface ProxyNote {
  ticker: string;
  proxy: string;
  quality: 'SAME_INDEX' | 'SIMILAR';
  note: string;
}

export interface PresetEvidence {
  key: string;
  preset_id: number;
  name: string;
  base_currency: CurrencyCode;
  expected_mdd_hint_pct: number;
  measured: EvidenceRun | null;
  extended: EvidenceRun | null;
  limiting_ticker: string;
  proxies: ProxyNote[];
  suitability: Suitability | null;
  error: string | null;
}

export interface SuitabilityPoint {
  text: string;
  why: string;
}

export interface Suitability {
  basis: string;
  fits: SuitabilityPoint[];
  not_fits: SuitabilityPoint[];
}

export interface PresetEvidenceResponse {
  status: 'ready' | 'computing';
  computed_at: string | null;
  items: PresetEvidence[];
}
