from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

AssetClass = Literal["US_EQUITY", "KR_EQUITY", "GLOBAL_EQUITY", "BOND", "GOLD_COMMODITY", "REIT", "CASH_SHORT"]
MarketType = Literal["US", "KR"]
CurrencyCode = Literal["USD", "KRW"]
AccountType = Literal["GENERAL", "PENSION", "ISA", "IRP"]
RebalanceFreq = Literal["NONE", "MONTHLY", "QUARTERLY", "YEARLY", "BAND_5"]
AIProviderType = Literal["auto", "gemini", "claude", "rule"]
AIExecutionTarget = Literal["auto", "server", "client_bridge"]
SimulationModelKey = Literal["GBM", "BOOTSTRAP", "REGIME_FAT_TAIL", "EARLY_CRASH"]


class InstrumentInfo(BaseModel):
    ticker: str = Field(..., description="Normalized ticker (e.g. SPY, 360750)")
    name: str
    market: MarketType
    currency: CurrencyCode
    asset_class: AssetClass = "US_EQUITY"
    expense_ratio: float | None = None
    dividend_yield_est: float | None = None
    description: str = ""


MAX_ALLOCATIONS = 200
MAX_HOLDINGS = 500


class AllocationItem(BaseModel):
    ticker: str = Field(..., max_length=40)
    name: str = ""
    market: MarketType = "US"
    currency: CurrencyCode = "USD"
    asset_class: AssetClass = "US_EQUITY"
    weight: float = Field(..., ge=0.0, le=100.0, description="Target percentage weight (0~100)")
    rationale: str = ""


class InvestorProfile(BaseModel):
    goal: Literal["GROWTH", "BALANCED", "RETIREMENT", "DIVIDEND"] = "BALANCED"
    horizon_years: int = Field(10, ge=1, le=50)
    risk_tolerance: Literal["CONSERVATIVE", "MODERATE", "AGGRESSIVE", "MAX_RETURN"] = "MODERATE"
    max_drawdown_limit: float = Field(20.0, ge=5.0, le=60.0, description="Acceptable MDD % (positive number)")
    initial_capital: float = Field(10_000_000, ge=0)
    monthly_contribution: float = Field(500_000, ge=0)
    base_currency: CurrencyCode = "KRW"
    market_preference: Literal["US_ONLY", "KR_ONLY", "MIXED"] = "MIXED"
    account_type: AccountType = "GENERAL"
    dividend_preference: Literal["LOW", "MEDIUM", "HIGH"] = "MEDIUM"
    notes: str = Field("", max_length=10_000)


class PortfolioRecord(BaseModel):
    id: int | None = None
    name: str
    description: str = ""
    base_currency: CurrencyCode = "KRW"
    benchmark: str = "SPY"
    rebalance_freq: RebalanceFreq = "QUARTERLY"
    allocations: list[AllocationItem] = Field(..., max_length=MAX_ALLOCATIONS)
    profile: InvestorProfile | None = None
    created_at: str | None = None
    updated_at: str | None = None


PortfolioImportMode = Literal["merge", "append", "replace"]


class PortfolioBackupBundle(BaseModel):
    format: str = "portfoliolab-saved-portfolios"
    version: int = 1
    exported_at: str
    count: int
    portfolios: list[PortfolioRecord]


class PortfolioImportRequest(BaseModel):
    raw_json: str = ""
    portfolios: list[PortfolioRecord] = Field(default_factory=list)
    mode: PortfolioImportMode = "merge"


class PortfolioImportResponse(BaseModel):
    added_count: int
    updated_count: int
    total_count: int
    portfolios: list[PortfolioRecord]


class MarketRefreshRequest(BaseModel):
    tickers: list[Annotated[str, Field(max_length=40)]] = Field(default_factory=list, max_length=200)
    include_proxies: bool = True


class MarketRefreshResponse(BaseModel):
    refreshed_tickers: list[str]
    latest_dates: dict[str, str]
    fx_usdkrw: float
    refreshed_at: str


class HoldingItem(BaseModel):
    id: int | None = None
    ticker: str = Field(..., max_length=40)
    name: str = ""
    market: MarketType = "US"
    currency: CurrencyCode = "USD"
    account_type: AccountType = "GENERAL"
    quantity: float = Field(..., ge=0)
    avg_cost: float = Field(0.0, ge=0)
    current_price: float | None = None


class BacktestRequest(BaseModel):
    allocations: list[AllocationItem] = Field(..., max_length=MAX_ALLOCATIONS)
    start_date: str | None = None
    end_date: str | None = None
    lookback_years: int = Field(5, ge=1, le=20)
    initial_capital: float = Field(10_000_000, gt=0)
    monthly_contribution: float = Field(0.0, ge=0)
    base_currency: CurrencyCode = "KRW"
    rebalance_freq: RebalanceFreq = "QUARTERLY"
    benchmark: str = "SPY"
    fee_bps: float = Field(10.0, ge=0.0, le=200.0, description="Transaction cost in basis points")
    force_refresh: bool = Field(False, description="Bypass 12-hour cache and fetch latest market prices & FX")


class BacktestMetrics(BaseModel):
    start_date: str
    end_date: str
    trading_days: int
    initial_capital: float
    total_invested: float
    final_value: float
    total_return_pct: float
    cagr_pct: float
    volatility_pct: float
    max_drawdown_pct: float
    sharpe_ratio: float
    sortino_ratio: float
    best_year_pct: float | None = None
    worst_year_pct: float | None = None
    est_dividend_yield_pct: float = 0.0


class BacktestResponse(BaseModel):
    base_currency: CurrencyCode
    fx_rate_used: float
    portfolio_metrics: BacktestMetrics
    benchmark_ticker: str
    benchmark_metrics: BacktestMetrics | None = None
    equity_curve: list[dict[str, float | str]]
    drawdown_curve: list[dict[str, float | str]]
    annual_returns: list[dict[str, float | int]]
    correlation_matrix: dict[str, dict[str, float]]
    individual_stats: list[dict[str, float | str]]
    warnings: list[str] = []


class OptimizeRequest(BaseModel):
    allocations: list[AllocationItem] = Field(..., max_length=MAX_ALLOCATIONS)
    method: Literal["EQUAL", "INVERSE_VOL", "MAX_SHARPE", "MIN_VOL", "MAX_RETURN"] = "MAX_SHARPE"
    lookback_years: int = Field(5, ge=1, le=15)
    base_currency: CurrencyCode = "KRW"
    locked_tickers: dict[str, float] = Field(default_factory=dict, description="Ticker -> locked % weight")
    min_weight: float = Field(2.0, ge=0.0, le=50.0)
    max_weight: float = Field(60.0, ge=10.0, le=100.0)


class RebalanceRequest(BaseModel):
    allocations: list[AllocationItem] = Field(..., max_length=MAX_ALLOCATIONS)
    holdings: list[HoldingItem] = Field(..., max_length=MAX_HOLDINGS)
    additional_cash: float = Field(0.0, ge=0.0, description="New cash added in base_currency")
    base_currency: CurrencyCode = "KRW"
    buy_only: bool = Field(False, description="If true, only allocate new cash / excess cash without selling")
    fractional_us: bool = Field(False, description="Trade US stocks in fractions of a share (regular-hours market orders)")


class RebalanceAction(BaseModel):
    ticker: str
    name: str
    market: MarketType
    currency: CurrencyCode
    current_qty: float
    price_native: float
    price_base: float
    current_value_base: float
    current_weight_pct: float
    target_weight_pct: float
    drift_pct: float
    target_value_base: float
    delta_shares: int | float
    action: Literal["BUY", "SELL", "HOLD"]
    trade_amount_native: float
    trade_amount_base: float
    post_value_base: float
    post_weight_pct: float


class RebalanceResponse(BaseModel):
    base_currency: CurrencyCode
    fx_usdkrw: float
    current_holdings_value: float
    additional_cash: float
    total_portfolio_budget: float
    estimated_cash_remaining: float
    buy_only: bool
    fractional_us: bool = False
    actions: list[RebalanceAction]
    unmapped_holdings: list[RebalanceAction] = []


class InterviewMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., max_length=20_000)


class AIDesignRequest(BaseModel):
    profile: InvestorProfile
    messages: list[InterviewMessage] = Field(default_factory=list, max_length=200)
    holdings: list[HoldingItem] = Field(default_factory=list, max_length=MAX_HOLDINGS)
    provider: AIProviderType = "auto"
    # Passed to a CLI as an argument: must not be able to look like an option or a shell operator
    gemini_model: str = Field("gemini-3-flash", pattern=r"^([A-Za-z0-9][A-Za-z0-9._-]{0,63})?$")
    claude_model: str = Field("sonnet", pattern=r"^([A-Za-z0-9][A-Za-z0-9._-]{0,63})?$")
    execution_target: AIExecutionTarget = "auto"
    bridge_code: str = ""


class AIPromptResponse(BaseModel):
    prompt: str
    bash_gemini_cmd: str
    bash_claude_cmd: str
    ps_gemini_cmd: str
    ps_claude_cmd: str


class AIParseRequest(BaseModel):
    profile: InvestorProfile
    raw_output: str
    provider_used: str = "내 PC CLI (직접 붙여넣기)"


class BridgeRegisterRequest(BaseModel):
    platform: str = "Local PC"
    ai_providers: dict[str, dict] = Field(default_factory=dict)
    toss: dict = Field(default_factory=dict)
    preferred_code: str = ""


class BridgeRegisterResponse(BaseModel):
    pairing_code: str
    bridge_secret: str


class BridgePairRequest(BaseModel):
    code: str = Field(..., max_length=20)
    confirm_number: str = Field(..., pattern=r"^[0-9]{4}$", description="Shown in the browser and on the PC")


class BridgePairResponse(BaseModel):
    bridge_token: str


class BridgeUnpairRequest(BaseModel):
    code: str = Field(..., max_length=20)


class BridgeStatusResponse(BaseModel):
    found: bool
    online: bool
    paired: bool = Field(False, description="This browser was approved on the PC; otherwise PC details are left out")
    code: str
    platform: str = ""
    ai_providers: dict[str, dict] = Field(default_factory=dict)
    toss: dict = Field(default_factory=dict)
    last_seen_sec: float | None = None


class BridgeResultRequest(BaseModel):
    code: str
    job_id: str
    ok: bool
    provider_used: str = ""
    raw_output: str = ""
    error: str = ""
    data: dict = Field(default_factory=dict)


class TossSyncRequest(BaseModel):
    account_seq: int | None = None
    bridge_code: str = ""


class TossOrderLineRequest(BaseModel):
    symbol: str
    name: str = ""
    market: MarketType = "KR"
    currency: CurrencyCode = "KRW"
    side: Literal["BUY", "SELL"]
    order_type: Literal["LIMIT", "MARKET"] = "LIMIT"
    # Fractional sizes have their own fields and leave quantity at 0, which bridges that do not know them refuse
    quantity: int = Field(0, ge=0)
    order_amount: float = Field(0.0, ge=0.0, description="US market buy for this many dollars")
    fractional_quantity: float = Field(0.0, ge=0.0, description="US market sell of a fractional number of shares")
    price: float = Field(0.0, ge=0.0)
    is_etf: bool = True

    @model_validator(mode="after")
    def _one_size(self) -> TossOrderLineRequest:
        if sum(size > 0 for size in (self.quantity, self.order_amount, self.fractional_quantity)) != 1:
            raise ValueError("주문 수량, 주문 금액, 소수점 수량 중 하나만 0보다 커야 합니다.")
        return self


class TossExecuteOrdersRequest(BaseModel):
    account_seq: int | None = None
    dry_run: bool = True
    confirm_live: bool = False
    halt_buy_on_sell_error: bool = True
    request_id: str = Field("", max_length=64, description="Required for live orders; the same ID is never sent twice")
    max_total_krw: float = Field(200_000_000.0, ge=100_000.0, description="Can only lower the limit set on the PC")
    fx_usdkrw: float = Field(1380.0, gt=0.0)
    orders: list[TossOrderLineRequest] = Field(..., max_length=200)
    bridge_code: str = ""


class TossOrdersQueryRequest(BaseModel):
    account_seq: int | None = None
    status_filter: Literal["OPEN", "CLOSED"] = "OPEN"
    bridge_code: str = ""


class TossCancelOrderRequest(BaseModel):
    order_id: str
    account_seq: int | None = None
    bridge_code: str = ""


class PortfolioProposal(BaseModel):
    title: str
    style_tag: str
    summary: str
    rebalance_freq: RebalanceFreq = "QUARTERLY"
    benchmark: str = "SPY"
    allocations: list[AllocationItem] = Field(..., max_length=MAX_ALLOCATIONS)
    key_risks: list[str] = Field(default_factory=list)
    metrics: BacktestMetrics | None = None


class AIDesignResponse(BaseModel):
    provider_used: str
    advisor_commentary: str
    follow_up_questions: list[str] = Field(default_factory=list)
    proposals: list[PortfolioProposal]


class SimulationRequest(BaseModel):
    allocations: list[AllocationItem] = Field(..., max_length=MAX_ALLOCATIONS)
    horizon_years: int = Field(10, ge=1, le=40)
    lookback_years: int = Field(5, ge=1, le=15)
    initial_capital: float = Field(20_000_000, ge=0)
    monthly_contribution: float = Field(1_000_000, ge=0)
    annual_contribution_growth_pct: float = Field(0.0, ge=0.0, le=30.0)
    inflation_pct: float = Field(2.5, ge=0.0, le=20.0)
    goal_amount: float = Field(300_000_000, ge=0)
    base_currency: CurrencyCode = "KRW"
    num_paths: int = Field(1000, ge=100, le=3000)
    primary_model: SimulationModelKey = "GBM"
    retirement_years: int = Field(0, ge=0, le=50, description="Years of post-accumulation retirement withdrawals (0 disables)")
    monthly_withdrawal: float = Field(0.0, ge=0.0, description="Target monthly retirement withdrawal in Year-0 purchasing power")
    withdrawal_inflation_adjusted: bool = True
    force_refresh: bool = Field(False, description="Bypass 12-hour cache and fetch latest market prices & FX")


class SimulationYearPoint(BaseModel):
    year: int
    invested: float
    p10: float
    p25: float
    p50: float
    p75: float
    p90: float
    real_p50: float
    est_monthly_dividend_p50: float


class SimulationSummary(BaseModel):
    horizon_years: int
    num_paths: int
    expected_annual_return_pct: float
    expected_volatility_pct: float
    est_dividend_yield_pct: float
    total_invested: float
    final_p10: float
    final_p50: float
    final_p90: float
    real_final_p50: float
    est_monthly_dividend_p50: float
    est_safe_withdrawal_monthly_p50: float
    goal_amount: float
    goal_achievement_prob_pct: float
    expected_goal_year: int | None = None


class SimulationScenario(BaseModel):
    key: Literal["BASE", "LOWER", "HISTORICAL"]
    label: str
    expected_annual_return_pct: float
    final_p50: float
    goal_achievement_prob_pct: float


class SimulationBasis(BaseModel):
    """What the simulation's numbers were derived from, so the result can be checked."""

    data_start: str
    data_end: str
    data_years: float
    lookback_years_requested: int
    hist_cagr_pct: float = Field(..., description="Annualized return of the portfolio over the data window")
    equilibrium_return_pct: float = Field(..., description="Long-term nominal return the history is shrunk toward")
    hist_weight_pct: float = Field(..., description="Weight of the history in the expected return (rest: equilibrium)")
    expected_annual_return_pct: float
    volatility_pct: float
    hist_max_drawdown_pct: float
    hist_worst_12m_pct: float | None = None
    hist_worst_month_pct: float
    model_worst_month_prob_pct: float = Field(
        ..., description="Chance per month that the model draws a month at least as bad as the worst historical one"
    )
    num_paths: int
    scenarios: list[SimulationScenario] = []
    cautions: list[str] = []


class RetirementYearPoint(BaseModel):
    year: int = Field(..., description="Total year index (horizon_years .. horizon_years + retirement_years)")
    retirement_year: int = Field(..., description="Years into retirement (0 .. retirement_years)")
    p10: float
    p25: float
    p50: float
    p75: float
    p90: float
    real_p50: float
    survival_prob_pct: float
    monthly_withdrawal_nominal: float


class RetirementSimulationResult(BaseModel):
    retirement_years: int
    monthly_withdrawal_real: float
    first_year_monthly_withdrawal_nominal: float
    withdrawal_inflation_adjusted: bool
    survival_prob_pct: float
    depletion_prob_pct: float
    median_depletion_years: int | None = None
    final_p10: float
    final_p50: float
    final_p90: float
    real_final_p50: float
    safe_monthly_withdrawal_90pct: float = Field(
        ..., description="Estimated max monthly withdrawal (in today's purchasing power) for >=90% survival"
    )
    yearly_projections: list[RetirementYearPoint] = []


class SimulationModelResult(BaseModel):
    key: SimulationModelKey
    label: str
    short_label: str
    methodology: str
    data_note: str
    summary: SimulationSummary
    median_path_mdd_pct: float
    p90_path_mdd_pct: float
    yearly_projections: list[SimulationYearPoint]
    retirement: RetirementSimulationResult | None = None


class SimulationResponse(BaseModel):
    base_currency: CurrencyCode
    fx_rate_used: float
    primary_model: SimulationModelKey = "GBM"
    summary: SimulationSummary
    yearly_projections: list[SimulationYearPoint]
    warnings: list[str] = []
    basis: SimulationBasis | None = None
    model_comparisons: list[SimulationModelResult] = []
    retirement: RetirementSimulationResult | None = None


class DiscoverRequest(BaseModel):
    query: str = ""
    market_filter: Literal["ALL", "KR", "US", "MIXED"] = "ALL"
    account_filter: Literal["ALL", "GENERAL", "PENSION", "ISA", "IRP"] = "ALL"
    risk_filter: Literal["ALL", "CONSERVATIVE", "MODERATE", "AGGRESSIVE", "MAX_RETURN"] = "ALL"
    goal_filter: Literal["ALL", "GROWTH", "BALANCED", "RETIREMENT", "DIVIDEND"] = "ALL"
    source_filter: Literal["ALL", "CATALOG", "SAVED"] = "ALL"
    sort_by: Literal["MATCH", "DIVIDEND", "LOW_RISK", "EQUITY_HIGH"] = "MATCH"
    profile: InvestorProfile = Field(default_factory=InvestorProfile)
    holdings: list[HoldingItem] = Field(default_factory=list, max_length=MAX_HOLDINGS)
    saved_portfolios: list[PortfolioRecord] = Field(default_factory=list, max_length=500, description="The user's own list; the server keeps none")


class DiscoverPortfolioItem(BaseModel):
    key: str
    source: Literal["CATALOG", "SAVED"] = "CATALOG"
    saved_id: int | None = None
    name: str
    guru_or_theme: str = ""
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    goal: Literal["GROWTH", "BALANCED", "RETIREMENT", "DIVIDEND"] = "BALANCED"
    risk_level: Literal["CONSERVATIVE", "MODERATE", "AGGRESSIVE", "MAX_RETURN"] = "MODERATE"
    market_focus: Literal["KR", "US", "MIXED"] = "US"
    compatible_accounts: list[AccountType] = Field(default_factory=lambda: ["GENERAL"])
    equity_weight_pct: float = 0.0
    safe_weight_pct: float = 0.0
    est_dividend_yield_pct: float = 0.0
    expected_mdd_hint_pct: float = 20.0
    mdd_pct: float = Field(20.0, description="MDD used for matching: backtested when available, else the estimate")
    mdd_source: Literal["MEASURED", "EXTENDED", "ESTIMATE"] = "ESTIMATE"
    mdd_years: float | None = None
    base_currency: CurrencyCode = "KRW"
    benchmark: str = "SPY"
    rebalance_freq: RebalanceFreq = "QUARTERLY"
    allocations: list[AllocationItem] = Field(..., max_length=MAX_ALLOCATIONS)
    match_score: int = 0
    match_reasons: list[str] = Field(default_factory=list)


class DiscoverResponse(BaseModel):
    total_count: int
    top_recommendations: list[DiscoverPortfolioItem]
    results: list[DiscoverPortfolioItem]


class StressWindowResult(BaseModel):
    key: str
    label: str
    start: str
    end: str
    covered: bool = Field(..., description="False when the backtest data starts after the window")
    portfolio_drawdown_pct: float | None = None
    portfolio_return_pct: float | None = None
    recovery_months: float | None = None
    recovered: bool | None = None
    benchmark_drawdown_pct: float | None = None
    benchmark_recovery_months: float | None = None
    benchmark_recovered: bool | None = None


class HoldingPeriodStat(BaseModel):
    years: int
    samples: int = Field(..., description="Number of daily start dates the statistic is based on")
    loss_probability_pct: float
    worst_return_pct: float
    median_annual_return_pct: float


class EvidenceRun(BaseModel):
    data_kind: Literal["MEASURED", "EXTENDED"]
    start_date: str
    end_date: str
    years: float
    cagr_pct: float
    max_drawdown_pct: float
    max_drawdown_date: str
    max_drawdown_peak_date: str = ""
    max_drawdown_recovery_date: str | None = None
    max_drawdown_recovery_months: float | None = None
    volatility_pct: float
    sharpe_ratio: float
    worst_year_pct: float | None = None
    benchmark_ticker: str = ""
    benchmark_cagr_pct: float | None = None
    benchmark_max_drawdown_pct: float | None = None
    stress: list[StressWindowResult] = []
    holding_periods: list[HoldingPeriodStat] = []


class ProxyNote(BaseModel):
    ticker: str
    proxy: str
    quality: Literal["SAME_INDEX", "SIMILAR"]
    note: str


class SuitabilityPoint(BaseModel):
    text: str
    why: str = Field("", description="The measured number the statement rests on")


class Suitability(BaseModel):
    basis: str = ""
    fits: list[SuitabilityPoint] = []
    not_fits: list[SuitabilityPoint] = []


class PresetEvidence(BaseModel):
    key: str
    preset_id: int
    name: str
    base_currency: CurrencyCode
    expected_mdd_hint_pct: float
    measured: EvidenceRun | None = None
    extended: EvidenceRun | None = None
    limiting_ticker: str = ""
    proxies: list[ProxyNote] = []
    suitability: Suitability | None = None
    error: str | None = None


class PresetEvidenceResponse(BaseModel):
    status: Literal["ready", "computing"]
    computed_at: str | None = None
    items: list[PresetEvidence] = []
