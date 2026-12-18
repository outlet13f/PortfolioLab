from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from portfoliolab.catalog import enrich_allocation, infer_instrument
from portfoliolab.models import AllocationItem, HoldingItem, InvestorProfile, PortfolioRecord

DEFAULT_DB_PATH = Path(
    os.environ.get("PORTFOLIOLAB_DB_PATH") or (Path(__file__).resolve().parents[2] / "data" / "portfoliolab.db")
)


class Storage:
    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        except PermissionError:
            # Read-only or foreign-owned app dir (e.g. some container hosts): fall back to a temp dir.
            fallback = Path(tempfile.gettempdir()) / "portfoliolab" / self.db_path.name
            fallback.parent.mkdir(parents=True, exist_ok=True)
            self.db_path = fallback
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS portfolios (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    base_currency TEXT NOT NULL DEFAULT 'KRW',
                    benchmark TEXT NOT NULL DEFAULT 'SPY',
                    rebalance_freq TEXT NOT NULL DEFAULT 'QUARTERLY',
                    allocations_json TEXT NOT NULL,
                    profile_json TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS holdings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ticker TEXT NOT NULL,
                    name TEXT NOT NULL DEFAULT '',
                    market TEXT NOT NULL DEFAULT 'US',
                    currency TEXT NOT NULL DEFAULT 'USD',
                    account_type TEXT NOT NULL DEFAULT 'GENERAL',
                    quantity REAL NOT NULL,
                    avg_cost REAL NOT NULL DEFAULT 0.0,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS price_cache (
                    ticker TEXT NOT NULL,
                    trade_date TEXT NOT NULL,
                    close_price REAL NOT NULL,
                    PRIMARY KEY (ticker, trade_date)
                );

                CREATE TABLE IF NOT EXISTS price_meta (
                    ticker TEXT PRIMARY KEY,
                    fetched_at TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT ''
                );
                """
            )

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(UTC).isoformat(timespec="seconds")

    # --- Portfolios ---
    def list_portfolios(self) -> list[PortfolioRecord]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM portfolios ORDER BY updated_at DESC, id DESC").fetchall()
        return [self._row_to_portfolio(r) for r in rows]

    def get_portfolio(self, portfolio_id: int) -> PortfolioRecord | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM portfolios WHERE id = ?", (portfolio_id,)).fetchone()
        return self._row_to_portfolio(row) if row else None

    def save_portfolio(self, record: PortfolioRecord) -> PortfolioRecord:
        now = self._now_iso()
        allocs = [enrich_allocation(a).model_dump() for a in record.allocations]
        profile_json = record.profile.model_dump_json() if record.profile else None

        with self._connect() as conn:
            if record.id and record.id > 0:
                conn.execute(
                    """
                    UPDATE portfolios
                    SET name = ?, description = ?, base_currency = ?, benchmark = ?,
                        rebalance_freq = ?, allocations_json = ?, profile_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        record.name,
                        record.description,
                        record.base_currency,
                        record.benchmark,
                        record.rebalance_freq,
                        json.dumps(allocs, ensure_ascii=False),
                        profile_json,
                        now,
                        record.id,
                    ),
                )
                saved_id = record.id
            else:
                cur = conn.execute(
                    """
                    INSERT INTO portfolios
                        (name, description, base_currency, benchmark, rebalance_freq, allocations_json, profile_json, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        record.name,
                        record.description,
                        record.base_currency,
                        record.benchmark,
                        record.rebalance_freq,
                        json.dumps(allocs, ensure_ascii=False),
                        profile_json,
                        now,
                        now,
                    ),
                )
                saved_id = int(cur.lastrowid)

        saved = self.get_portfolio(saved_id)
        assert saved is not None
        return saved

    def delete_portfolio(self, portfolio_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM portfolios WHERE id = ?", (portfolio_id,))
            return cur.rowcount > 0

    @staticmethod
    def _row_to_portfolio(row: sqlite3.Row) -> PortfolioRecord:
        allocs = [AllocationItem(**a) for a in json.loads(row["allocations_json"])]
        profile = InvestorProfile(**json.loads(row["profile_json"])) if row["profile_json"] else None
        return PortfolioRecord(
            id=row["id"],
            name=row["name"],
            description=row["description"],
            base_currency=row["base_currency"],
            benchmark=row["benchmark"],
            rebalance_freq=row["rebalance_freq"],
            allocations=allocs,
            profile=profile,
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # --- Holdings ---
    def list_holdings(self) -> list[HoldingItem]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM holdings ORDER BY id ASC").fetchall()
        return [
            HoldingItem(
                id=r["id"],
                ticker=r["ticker"],
                name=r["name"],
                market=r["market"],
                currency=r["currency"],
                account_type=r["account_type"],
                quantity=r["quantity"],
                avg_cost=r["avg_cost"],
            )
            for r in rows
        ]

    def replace_holdings(self, items: list[HoldingItem]) -> list[HoldingItem]:
        now = self._now_iso()
        with self._connect() as conn:
            conn.execute("DELETE FROM holdings")
            for item in items:
                if item.quantity <= 0:
                    continue
                info = infer_instrument(item.ticker, item.name)
                conn.execute(
                    """
                    INSERT INTO holdings (ticker, name, market, currency, account_type, quantity, avg_cost, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        info.ticker,
                        item.name or info.name,
                        info.market,
                        info.currency,
                        item.account_type,
                        float(item.quantity),
                        float(item.avg_cost),
                        now,
                    ),
                )
        return self.list_holdings()

    # --- Price Cache ---
    def get_cached_prices(self, ticker: str) -> tuple[dict[str, float], str | None]:
        with self._connect() as conn:
            meta = conn.execute("SELECT fetched_at FROM price_meta WHERE ticker = ?", (ticker,)).fetchone()
            rows = conn.execute(
                "SELECT trade_date, close_price FROM price_cache WHERE ticker = ? ORDER BY trade_date ASC",
                (ticker,),
            ).fetchall()
        series = {r["trade_date"]: float(r["close_price"]) for r in rows}
        return series, (meta["fetched_at"] if meta else None)

    def get_price_source(self, ticker: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute("SELECT source FROM price_meta WHERE ticker = ?", (ticker,)).fetchone()
        return row["source"] if row else None

    def save_cached_prices(self, ticker: str, prices: dict[str, float], source: str = "live") -> None:
        if not prices:
            return
        now = self._now_iso()
        records = [(ticker, dt, float(px)) for dt, px in prices.items() if px > 0]
        with self._connect() as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO price_cache (ticker, trade_date, close_price) VALUES (?, ?, ?)",
                records,
            )
            conn.execute(
                "INSERT OR REPLACE INTO price_meta (ticker, fetched_at, source) VALUES (?, ?, ?)",
                (ticker, now, source),
            )
