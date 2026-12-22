from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Body, Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from portfoliolab.ai_advisor import AIAdvisorService, get_cli_availability
from portfoliolab.bridge_hub import CLIBridgeHub
from portfoliolab.catalog import get_presets, infer_instrument
from portfoliolab.client_bridge import (
    APPROVAL_TIMEOUT_SEC,
    DEFAULT_LOCAL_PORT,
    get_toss_status,
    handle_toss_action,
    is_loopback_host,
)
from portfoliolab.discovery import PortfolioDiscoveryService
from portfoliolab.evidence import PresetEvidenceService
from portfoliolab.exporter import render_portfolio_markdown, render_rebalance_csv
from portfoliolab.limits import BodyLimitMiddleware, RateLimiter
from portfoliolab.market import MarketDataService
from portfoliolab.models import (
    MAX_HOLDINGS,
    AIDesignRequest,
    AIDesignResponse,
    AIParseRequest,
    AIPromptResponse,
    AllocationItem,
    BacktestRequest,
    BacktestResponse,
    BridgePairRequest,
    BridgePairResponse,
    BridgeRegisterRequest,
    BridgeRegisterResponse,
    BridgeResultRequest,
    BridgeStatusResponse,
    BridgeUnpairRequest,
    DiscoverRequest,
    DiscoverResponse,
    HoldingItem,
    InstrumentInfo,
    MarketRefreshRequest,
    MarketRefreshResponse,
    OptimizeRequest,
    PortfolioBackupBundle,
    PortfolioImportRequest,
    PortfolioImportResponse,
    PortfolioRecord,
    PresetEvidenceResponse,
    RebalanceRequest,
    RebalanceResponse,
    SimulationRequest,
    SimulationResponse,
    TossCancelOrderRequest,
    TossExecuteOrdersRequest,
    TossOrdersQueryRequest,
    TossSyncRequest,
)
from portfoliolab.quant import QuantEngine
from portfoliolab.rebalance import RebalanceCalculator, parse_holdings_csv
from portfoliolab.report_html import render_portfolio_html
from portfoliolab.storage import Storage

STATIC_DIR = Path(__file__).resolve().parent / "static"
BRIDGE_SCRIPT_PATH = Path(__file__).resolve().parent / "client_bridge.py"
_SAFE_HOST_RE = re.compile(r"^[A-Za-z0-9._:\-\[\]]+$")
# Actions a person must confirm on the PC: leave time for the prompt and then for sending the orders.
_APPROVED_TOSS_ACTIONS = ("toss_execute", "toss_cancel_order")
_APPROVED_TOSS_TIMEOUT_SEC = APPROVAL_TIMEOUT_SEC + 150.0
_PAIR_TIMEOUT_SEC = APPROVAL_TIMEOUT_SEC + 10.0
_DEFAULT_AI_DAILY_LIMIT = 200
_DAY_SEC = 86_400.0

# The page loads only its own files and talks only to this server and the bridge on the visitor's PC.
# Inline styles are needed by the plan preview, a sandboxed frame without scripts that inherits this policy.
_SECURITY_HEADERS = {
    "Content-Security-Policy": "; ".join(
        [
            "default-src 'none'",
            "script-src 'self'",
            "style-src 'self' 'unsafe-inline'",
            "img-src 'self' data:",
            "font-src 'self'",
            f"connect-src 'self' http://127.0.0.1:{DEFAULT_LOCAL_PORT}",
            "form-action 'self'",
            "base-uri 'none'",
            "frame-ancestors 'none'",
        ]
    ),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


def _ai_daily_limit() -> int:
    raw = os.environ.get("PORTFOLIOLAB_AI_DAILY_LIMIT", "").strip()
    return int(raw) if raw.isdecimal() else _DEFAULT_AI_DAILY_LIMIT


BridgeToken = Annotated[str, Header(alias="X-Bridge-Token")]


def _is_cross_site(request: Request) -> bool:
    """True when a browser says another site's page made this request. Scripts and the bridge send no Origin."""
    origin = request.headers.get("origin")
    if origin is None:
        return False
    own_hosts = {request.headers.get("host"), request.headers.get("x-forwarded-host")}
    return not origin.startswith(("http://", "https://")) or urlsplit(origin).netloc not in own_hosts


def _is_this_machine(request: Request) -> bool:
    """True for this machine's own user: neither a remote client nor a DNS-rebinding page."""
    peer = request.client.host if request.client else ""
    return peer in ("127.0.0.1", "::1") and is_loopback_host(request.headers.get("host"))


def _require_local_storage(request: Request) -> None:
    """There are no accounts, so data saved on a deployed server would be shared by every visitor."""
    if not _is_this_machine(request):
        raise HTTPException(status_code=403, detail="이 서버는 개인 데이터를 저장하지 않습니다. 페이지를 새로고침하면 이 브라우저에 저장됩니다.")


def _require_this_machine(request: Request) -> None:
    """The Toss keys on this machine are for its own user."""
    if not _is_this_machine(request):
        raise HTTPException(status_code=403, detail="토스증권 기능은 이 PC에서 localhost로 접속했을 때만 쓸 수 있습니다. 내 PC 브리지를 연결해 주세요.")


def _resolve_public_server_url(request: Request) -> str:
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http").split(",")[0].strip().lower()
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc).split(",")[0].strip()
    if proto in ("http", "https") and host and _SAFE_HOST_RE.match(host):
        return f"{proto}://{host}".rstrip("/")
    return str(request.base_url).rstrip("/")


class ExportMarkdownRequest(BaseModel):
    portfolio: PortfolioRecord
    backtest: BacktestResponse | None = None
    rebalance: RebalanceResponse | None = None
    simulation: SimulationResponse | None = None


def create_app(db_path: Path | str | None = None) -> FastAPI:
    storage = Storage(db_path=db_path)
    market = MarketDataService(storage=storage)
    quant = QuantEngine(market=market)
    rebalancer = RebalanceCalculator(market=market)
    advisor = AIAdvisorService(quant=quant)
    bridge_hub = CLIBridgeHub()
    evidence = PresetEvidenceService(market=market)
    discovery = PortfolioDiscoveryService(mdd_lookup=evidence.matching_mdd)

    app = FastAPI(
        title="PortfolioLab API",
        version="0.1.0",
        description="AI-assisted KR/US Stock & ETF Portfolio Architect, Quantitative Backtester, and Rebalancer",
        # The generated docs page runs scripts from a CDN on the origin that holds the visitor's data
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    limiter = RateLimiter()
    app.add_middleware(BodyLimitMiddleware)

    @app.middleware("http")
    async def guard_requests(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.url.path.startswith("/api/") and _is_cross_site(request):
            return JSONResponse({"detail": "다른 사이트에서 보낸 요청은 허용되지 않습니다."}, status_code=403)
        wait_sec = 0 if _is_this_machine(request) else limiter.check_request(request)
        if wait_sec:
            detail = f"요청이 너무 많습니다. {wait_sec}초 후 다시 시도해 주세요."
            return JSONResponse({"detail": detail}, status_code=429, headers={"Retry-After": str(wait_sec)})
        return await call_next(request)

    # Added last, so it also covers responses from the checks above
    @app.middleware("http")
    async def add_security_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        response.headers.update(_SECURITY_HEADERS)
        if request.headers.get("x-forwarded-proto", request.url.scheme).split(",")[0].strip() == "https":
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    app.state.storage = storage
    app.state.market = market
    app.state.quant = quant
    app.state.rebalancer = rebalancer
    app.state.advisor = advisor
    app.state.bridge_hub = bridge_hub
    app.state.evidence = evidence

    @app.get("/api/health")
    def health(request: Request) -> dict:
        res = {
            "status": "ok",
            "ai_providers": get_cli_availability(),
            "fx_usdkrw": market.get_latest_usdkrw(),
        }
        return {**res, "toss": get_toss_status()} if _is_this_machine(request) else res

    @app.post("/api/market/refresh", response_model=MarketRefreshResponse)
    def refresh_market_prices(req: MarketRefreshRequest) -> MarketRefreshResponse:
        res = market.refresh_tickers(req.tickers, include_proxies=req.include_proxies)
        return MarketRefreshResponse(**res)

    @app.get("/api/instruments/search", response_model=list[InstrumentInfo])
    def search_instruments(q: str = Query("", description="Ticker or instrument name"), limit: int = 15) -> list[InstrumentInfo]:
        return market.search_instruments(q, limit=min(max(limit, 1), 40))

    @app.get("/api/presets", response_model=list[PortfolioRecord])
    def list_presets() -> list[PortfolioRecord]:
        return get_presets()

    @app.get("/api/presets/evidence", response_model=PresetEvidenceResponse)
    def preset_evidence() -> PresetEvidenceResponse:
        """Measured backtest, stress-window behaviour and proxy-extended history per preset (computed in background)."""
        return evidence.get()

    @app.post("/api/portfolios/discover", response_model=DiscoverResponse)
    def discover_portfolios(req: DiscoverRequest) -> DiscoverResponse:
        return discovery.discover(req)

    local_storage = [Depends(_require_local_storage)]

    @app.get("/api/storage-mode")
    def storage_mode(request: Request) -> dict[str, str]:
        """Where the page keeps portfolios and holdings: this machine's database, or the visitor's own browser."""
        return {"mode": "server" if _is_this_machine(request) else "browser"}

    @app.post("/api/portfolios/parse", response_model=list[PortfolioRecord])
    def parse_portfolios(req: PortfolioImportRequest) -> list[PortfolioRecord]:
        """Validate a backup without storing it."""
        try:
            return storage.parse_portfolio_import_json(req.raw_json)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/portfolios", response_model=list[PortfolioRecord], dependencies=local_storage)
    def list_portfolios() -> list[PortfolioRecord]:
        return storage.list_portfolios()

    @app.get("/api/portfolios/export", response_model=PortfolioBackupBundle, dependencies=local_storage)
    def export_portfolios() -> PortfolioBackupBundle:
        return storage.export_portfolios_bundle()

    @app.post("/api/portfolios/import", response_model=PortfolioImportResponse, dependencies=local_storage)
    def import_portfolios(req: PortfolioImportRequest) -> PortfolioImportResponse:
        try:
            records = (
                storage.parse_portfolio_import_json(req.raw_json)
                if req.raw_json.strip()
                else req.portfolios
            )
            return storage.import_portfolios(records, mode=req.mode)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/portfolios", response_model=PortfolioRecord, dependencies=local_storage)
    def save_portfolio(record: PortfolioRecord) -> PortfolioRecord:
        return storage.save_portfolio(record)

    @app.delete("/api/portfolios/{portfolio_id}", dependencies=local_storage)
    def delete_portfolio(portfolio_id: int) -> dict[str, bool]:
        deleted = storage.delete_portfolio(portfolio_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="포트폴리오를 찾을 수 없습니다.")
        return {"deleted": True}

    def _with_prices(items: list[HoldingItem]) -> list[HoldingItem]:
        for item in items:
            try:
                item.current_price = round(market.get_latest_price(item.ticker), 2)
            except Exception:
                item.current_price = item.avg_cost
        return items

    @app.get("/api/holdings", response_model=list[HoldingItem], dependencies=local_storage)
    def get_holdings() -> list[HoldingItem]:
        return _with_prices(storage.list_holdings())

    @app.post("/api/holdings/price", response_model=list[HoldingItem])
    def price_holdings(items: Annotated[list[HoldingItem], Body(max_length=MAX_HOLDINGS)]) -> list[HoldingItem]:
        """Normalize and price holdings kept in the visitor's browser, without storing them."""
        priced: list[HoldingItem] = []
        for item in items:
            if item.quantity > 0:
                info = infer_instrument(item.ticker, item.name)
                update = {"ticker": info.ticker, "name": item.name or info.name, "market": info.market, "currency": info.currency}
                priced.append(item.model_copy(update=update))
        return _with_prices(priced)

    @app.put("/api/holdings", response_model=list[HoldingItem], dependencies=local_storage)
    def update_holdings(items: list[HoldingItem]) -> list[HoldingItem]:
        return _with_prices(storage.replace_holdings(items))

    @app.post("/api/holdings/upload-csv", response_model=list[HoldingItem])
    async def upload_holdings_csv(request: Request, file: UploadFile = File(...), save: bool = True) -> list[HoldingItem]:
        raw = await file.read()
        try:
            parsed = parse_holdings_csv(raw)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if len(parsed) > MAX_HOLDINGS:
            raise HTTPException(status_code=400, detail=f"보유 종목은 {MAX_HOLDINGS}개까지 올릴 수 있습니다.")

        if save and _is_this_machine(request):
            parsed = storage.replace_holdings(parsed)
        return _with_prices(parsed)

    @app.post("/api/backtest", response_model=BacktestResponse)
    def run_backtest(req: BacktestRequest) -> BacktestResponse:
        try:
            return quant.run_backtest(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/optimize", response_model=list[AllocationItem])
    def optimize_weights(req: OptimizeRequest) -> list[AllocationItem]:
        try:
            return quant.optimize_weights(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/rebalance", response_model=RebalanceResponse)
    def calculate_rebalance(req: RebalanceRequest) -> RebalanceResponse:
        try:
            return rebalancer.calculate(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/simulate", response_model=SimulationResponse)
    def simulate_future(req: SimulationRequest) -> SimulationResponse:
        try:
            return quant.run_simulation(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/bridge.py", response_class=PlainTextResponse)
    def serve_client_bridge_script(request: Request, download: bool = False) -> PlainTextResponse:
        public_url = _resolve_public_server_url(request)
        script_src = BRIDGE_SCRIPT_PATH.read_text(encoding="utf-8").replace(
            '"__PORTFOLIOLAB_SERVER_URL__"',
            json.dumps(public_url),
        )
        disposition = "attachment" if download else "inline"
        return PlainTextResponse(
            content=script_src,
            media_type="text/x-python; charset=utf-8",
            headers={"Content-Disposition": f'{disposition}; filename="portfoliolab_bridge.py"'},
        )

    @app.post("/api/cli-bridge/register", response_model=BridgeRegisterResponse)
    async def register_cli_bridge(req: BridgeRegisterRequest) -> BridgeRegisterResponse:
        try:
            reg = bridge_hub.register(
                platform=req.platform,
                ai_providers=req.ai_providers,
                toss=req.toss,
                preferred_code=req.preferred_code,
            )
        except ConnectionError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return BridgeRegisterResponse(**reg)

    @app.get("/api/cli-bridge/status/{code}", response_model=BridgeStatusResponse)
    async def get_cli_bridge_status(code: str, token: BridgeToken = "") -> BridgeStatusResponse:
        return BridgeStatusResponse(**bridge_hub.get_status(code, token))

    @app.post("/api/cli-bridge/pair", response_model=BridgePairResponse)
    async def pair_cli_bridge(req: BridgePairRequest) -> BridgePairResponse:
        try:
            token = await bridge_hub.pair(req.code, req.confirm_number, timeout=_PAIR_TIMEOUT_SEC)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (LookupError, ConnectionError, TimeoutError) as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return BridgePairResponse(bridge_token=token)

    @app.post("/api/cli-bridge/unpair")
    async def unpair_cli_bridge(req: BridgeUnpairRequest, token: BridgeToken = "") -> dict[str, bool]:
        bridge_hub.revoke_token(req.code, token)
        return {"ok": True}

    def _require_paired(request: Request, code: str) -> None:
        if not bridge_hub.is_paired(code, request.headers.get("x-bridge-token", "")):
            raise HTTPException(status_code=401, detail="이 브라우저는 내 PC에서 승인되지 않았습니다. 연결 창에서 코드를 입력해 다시 연결해 주세요.")

    @app.get("/api/cli-bridge/poll")
    async def poll_cli_bridge(
        code: str = Query(...),
        timeout: float = Query(25.0, ge=0.05, le=30.0),
        x_bridge_secret: str = Header("", alias="X-Bridge-Secret"),
    ) -> dict:
        try:
            job = await bridge_hub.poll_job(code=code, secret=x_bridge_secret, timeout=timeout)
        except PermissionError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        return {"job": job}

    @app.post("/api/cli-bridge/result")
    async def submit_cli_bridge_result(
        req: BridgeResultRequest,
        x_bridge_secret: str = Header("", alias="X-Bridge-Secret"),
    ) -> dict[str, bool]:
        try:
            accepted = bridge_hub.submit_result(
                code=req.code,
                secret=x_bridge_secret,
                job_id=req.job_id,
                result=req.model_dump(),
            )
        except PermissionError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        return {"accepted": accepted}

    async def _route_toss_action(request: Request, action: str, payload: dict, bridge_code: str) -> dict:
        code = bridge_code.strip()
        if code:
            _require_paired(request, code)
            try:
                job_res = await bridge_hub.dispatch_job(
                    code=code,
                    action=action,
                    payload=payload,
                    timeout=_APPROVED_TOSS_TIMEOUT_SEC if action in _APPROVED_TOSS_ACTIONS else 60.0,
                )
            except (LookupError, ConnectionError, TimeoutError) as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc
            inner = job_res.get("data") if isinstance(job_res.get("data"), dict) else {}
            if not ("results" in inner or inner.get("ok") or job_res.get("ok")):
                raise HTTPException(
                    status_code=400,
                    detail=str(inner.get("error") or job_res.get("error") or "내 PC 토스증권 브리지 요청에 실패했습니다."),
                )
            return inner or job_res

        _require_this_machine(request)
        res = await asyncio.to_thread(handle_toss_action, action, payload)
        if not ("results" in res or res.get("ok")):
            raise HTTPException(status_code=400, detail=str(res.get("error") or "토스증권 요청에 실패했습니다."))
        return res

    @app.get("/api/toss/status")
    async def toss_status(request: Request, bridge_code: str = Query("")) -> dict:
        if bridge_code.strip():
            res = await _route_toss_action(request, "toss_status", {}, bridge_code)
            bridge_hub.update_toss_status(bridge_code, res)
            return res
        _require_this_machine(request)
        return {"ok": True, **get_toss_status()}

    @app.post("/api/toss/sync")
    async def toss_sync(request: Request, req: TossSyncRequest) -> dict:
        return await _route_toss_action(
            request,
            "toss_sync",
            {"account_seq": req.account_seq},
            req.bridge_code,
        )

    @app.post("/api/toss/orders/execute")
    async def toss_execute_orders(request: Request, req: TossExecuteOrdersRequest) -> dict:
        payload = req.model_dump(exclude={"bridge_code"})
        return await _route_toss_action(request, "toss_execute", payload, req.bridge_code)

    @app.post("/api/toss/orders/list")
    async def toss_list_orders(request: Request, req: TossOrdersQueryRequest) -> dict:
        return await _route_toss_action(
            request,
            "toss_list_orders",
            {"account_seq": req.account_seq, "status_filter": req.status_filter},
            req.bridge_code,
        )

    @app.post("/api/toss/orders/cancel")
    async def toss_cancel_order(request: Request, req: TossCancelOrderRequest) -> dict:
        return await _route_toss_action(
            request,
            "toss_cancel_order",
            {"order_id": req.order_id, "account_seq": req.account_seq},
            req.bridge_code,
        )

    @app.post("/api/ai/prompt", response_model=AIPromptResponse)
    def ai_build_prompt(req: AIDesignRequest) -> AIPromptResponse:
        return advisor.build_prompt_and_commands(req)

    @app.post("/api/ai/parse", response_model=AIDesignResponse)
    def ai_parse_raw(req: AIParseRequest) -> AIDesignResponse:
        try:
            return advisor.parse_raw_cli_response(
                raw_text=req.raw_output,
                used_label=req.provider_used,
                profile=req.profile,
            )
        except (ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(
                status_code=400,
                detail=f"CLI 출력에서 유효한 포트폴리오 JSON을 해석하지 못했습니다: {exc}",
            ) from exc

    @app.post("/api/ai/design", response_model=AIDesignResponse)
    async def ai_design(request: Request, req: AIDesignRequest) -> AIDesignResponse:
        use_paired_bridge = (
            req.provider != "rule"
            and req.execution_target != "server"
            and (bool(req.bridge_code.strip()) or req.execution_target == "client_bridge")
        )
        if use_paired_bridge:
            if not req.bridge_code.strip():
                raise HTTPException(
                    status_code=400,
                    detail="내 PC CLI 브리지 페어링 코드가 없습니다. 먼저 내 PC CLI를 연결해 주세요.",
                )
            _require_paired(request, req.bridge_code)
            prompt = advisor._build_prompt(req)
            try:
                job_res = await bridge_hub.dispatch_job(
                    code=req.bridge_code,
                    provider=req.provider,
                    prompt=prompt,
                    gemini_model=req.gemini_model,
                    claude_model=req.claude_model,
                )
                if not job_res.get("ok"):
                    raise RuntimeError(str(job_res.get("error") or "내 PC CLI 실행에 실패했습니다."))
                return await asyncio.to_thread(
                    advisor.parse_raw_cli_response,
                    str(job_res.get("raw_output", "")),
                    str(job_res.get("provider_used") or "내 PC CLI"),
                    req.profile,
                )
            except Exception as exc:
                if req.execution_target == "client_bridge":
                    raise HTTPException(status_code=502, detail=str(exc)) from exc

        # Visitors share the server's own AI quota, which may be billed
        if req.provider != "rule" and not _is_this_machine(request) and limiter.hit("ai-day", "all", _ai_daily_limit(), _DAY_SEC):
            res = await asyncio.to_thread(advisor.design_portfolio, req.model_copy(update={"provider": "rule"}))
            res.advisor_commentary = f"오늘의 서버 AI 사용 한도에 도달해 내장 규칙 엔진으로 설계했습니다.\n\n{res.advisor_commentary}"
            return res
        return await asyncio.to_thread(advisor.design_portfolio, req)

    @app.post("/api/export/markdown", response_class=PlainTextResponse)
    def export_markdown(req: ExportMarkdownRequest) -> PlainTextResponse:
        md = render_portfolio_markdown(req.portfolio, req.backtest, req.rebalance, req.simulation)
        return PlainTextResponse(content=md, media_type="text/markdown; charset=utf-8")

    @app.post("/api/export/html", response_class=HTMLResponse)
    def export_html(req: ExportMarkdownRequest) -> HTMLResponse:
        """Self-contained, print-ready plan: save as .html or print to PDF from the browser."""
        html_doc = render_portfolio_html(req.portfolio, req.backtest, req.rebalance, req.simulation)
        return HTMLResponse(content=html_doc)

    @app.post("/api/export/rebalance-csv")
    def export_rebalance_csv(reb: RebalanceResponse) -> Response:
        csv_text = render_rebalance_csv(reb)
        return Response(
            content=csv_text.encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="rebalance_orders.csv"'},
        )

    if (STATIC_DIR / "assets").exists():
        app.mount("/assets", StaticFiles(directory=str(STATIC_DIR / "assets")), name="assets")

    @app.get("/", response_class=HTMLResponse)
    def serve_dashboard() -> HTMLResponse:
        index_file = STATIC_DIR / "index.html"
        if not index_file.exists():
            return HTMLResponse("<h1>PortfolioLab UI not built yet</h1>", status_code=503)
        return HTMLResponse(index_file.read_text(encoding="utf-8"))

    return app


app = create_app()
