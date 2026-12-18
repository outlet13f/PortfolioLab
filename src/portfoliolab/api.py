from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from portfoliolab.ai_advisor import AIAdvisorService, get_cli_availability
from portfoliolab.catalog import get_presets
from portfoliolab.discovery import PortfolioDiscoveryService
from portfoliolab.evidence import PresetEvidenceService
from portfoliolab.exporter import render_portfolio_markdown, render_rebalance_csv
from portfoliolab.market import MarketDataService
from portfoliolab.models import (
    AIDesignRequest,
    AIDesignResponse,
    AllocationItem,
    BacktestRequest,
    BacktestResponse,
    DiscoverRequest,
    DiscoverResponse,
    HoldingItem,
    InstrumentInfo,
    OptimizeRequest,
    PortfolioRecord,
    PresetEvidenceResponse,
    RebalanceRequest,
    RebalanceResponse,
    SimulationRequest,
    SimulationResponse,
)
from portfoliolab.quant import QuantEngine
from portfoliolab.rebalance import RebalanceCalculator, parse_holdings_csv
from portfoliolab.report_html import render_portfolio_html
from portfoliolab.storage import Storage

STATIC_DIR = Path(__file__).resolve().parent / "static"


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
    evidence = PresetEvidenceService(market=market)
    discovery = PortfolioDiscoveryService(storage=storage, mdd_lookup=evidence.matching_mdd)

    app = FastAPI(
        title="PortfolioLab API",
        version="0.1.0",
        description="AI-assisted KR/US Stock & ETF Portfolio Architect, Quantitative Backtester, and Rebalancer",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.state.storage = storage
    app.state.market = market
    app.state.quant = quant
    app.state.rebalancer = rebalancer
    app.state.advisor = advisor
    app.state.evidence = evidence

    @app.get("/api/health")
    def health() -> dict:
        return {
            "status": "ok",
            "ai_providers": get_cli_availability(),
            "fx_usdkrw": market.get_latest_usdkrw(),
        }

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

    @app.get("/api/portfolios", response_model=list[PortfolioRecord])
    def list_portfolios() -> list[PortfolioRecord]:
        return storage.list_portfolios()

    @app.post("/api/portfolios", response_model=PortfolioRecord)
    def save_portfolio(record: PortfolioRecord) -> PortfolioRecord:
        return storage.save_portfolio(record)

    @app.delete("/api/portfolios/{portfolio_id}")
    def delete_portfolio(portfolio_id: int) -> dict[str, bool]:
        deleted = storage.delete_portfolio(portfolio_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="포트폴리오를 찾을 수 없습니다.")
        return {"deleted": True}

    @app.get("/api/holdings", response_model=list[HoldingItem])
    def get_holdings() -> list[HoldingItem]:
        items = storage.list_holdings()
        for item in items:
            try:
                item.current_price = round(market.get_latest_price(item.ticker), 2)
            except Exception:
                item.current_price = item.avg_cost
        return items

    @app.put("/api/holdings", response_model=list[HoldingItem])
    def update_holdings(items: list[HoldingItem]) -> list[HoldingItem]:
        saved = storage.replace_holdings(items)
        for item in saved:
            try:
                item.current_price = round(market.get_latest_price(item.ticker), 2)
            except Exception:
                item.current_price = item.avg_cost
        return saved

    @app.post("/api/holdings/upload-csv", response_model=list[HoldingItem])
    async def upload_holdings_csv(file: UploadFile = File(...), save: bool = True) -> list[HoldingItem]:
        raw = await file.read()
        try:
            parsed = parse_holdings_csv(raw)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if save:
            parsed = storage.replace_holdings(parsed)
        for item in parsed:
            try:
                item.current_price = round(market.get_latest_price(item.ticker), 2)
            except Exception:
                item.current_price = item.avg_cost
        return parsed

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

    @app.post("/api/ai/design", response_model=AIDesignResponse)
    def ai_design(req: AIDesignRequest) -> AIDesignResponse:
        return advisor.design_portfolio(req)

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
