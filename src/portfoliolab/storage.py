from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from portfoliolab.catalog import enrich_allocation, infer_instrument
from portfoliolab.models import (
    AllocationItem,
    HoldingItem,
    InvestorProfile,
    PortfolioBackupBundle,
    PortfolioImportMode,
    PortfolioImportResponse,
    PortfolioRecord,
)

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

    def export_portfolios_bundle(self) -> PortfolioBackupBundle:
        items = self.list_portfolios()
        # Strip local DB numeric IDs in clean export order (oldest -> newest or current list order)
        cleaned = [item.model_copy(update={"id": None}) for item in items]
        return PortfolioBackupBundle(
            exported_at=self._now_iso(),
            count=len(cleaned),
            portfolios=cleaned,
        )

    @staticmethod
    def parse_portfolio_import_json(raw_text: str) -> list[PortfolioRecord]:
        cleaned = raw_text.lstrip("\ufeff").strip()
        if not cleaned:
            raise ValueError("입력된 JSON 내용이 비어 있습니다.")

        fence = re.search(r"```(?:json)?\s*([\[{].*?[\]}])\s*```", cleaned, flags=re.DOTALL)
        if fence:
            cleaned = fence.group(1)

        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise ValueError(f"유효한 JSON 형식이 아닙니다 ({exc.msg}, {exc.lineno}행).") from exc

        raw_list: list[object]
        if isinstance(parsed, dict):
            if isinstance(parsed.get("portfolios"), list):
                raw_list = parsed["portfolios"]
            elif "allocations" in parsed:
                raw_list = [parsed]
            else:
                raise ValueError("JSON 객체에 'portfolios' 배열 또는 'allocations' 필드가 없습니다.")
        elif isinstance(parsed, list):
            raw_list = parsed
        else:
            raise ValueError("포트폴리오 배열 또는 백업 JSON 객체 형식이어야 합니다.")

        if not raw_list:
            raise ValueError("가져올 포트폴리오 항목이 비어 있습니다.")

        return [Storage._validate_imported_record(item, idx + 1) for idx, item in enumerate(raw_list)]

    @staticmethod
    def _validate_imported_record(raw: object, idx: int) -> PortfolioRecord:
        if isinstance(raw, PortfolioRecord):
            data = raw.model_dump()
        elif isinstance(raw, dict):
            data = dict(raw)
        else:
            raise ValueError(f"{idx}번째 항목이 올바른 포트폴리오 객체가 아닙니다.")

        name = str(data.get("name") or "").strip()
        if not name:
            raise ValueError(f"{idx}번째 포트폴리오의 이름(name)이 비어 있습니다.")

        raw_allocs = data.get("allocations")
        if not isinstance(raw_allocs, list) or not raw_allocs:
            raise ValueError(f"'{name}' 포트폴리오에 종목 비중(allocations)이 없습니다.")

        alloc_items: list[AllocationItem] = []
        for a in raw_allocs:
            if not isinstance(a, dict):
                continue
            tk = str(a.get("ticker") or "").strip()
            try:
                w = float(a.get("weight", 0))
            except (TypeError, ValueError):
                w = 0.0
            if not tk or w <= 0:
                continue
            alloc_items.append(
                enrich_allocation(
                    AllocationItem(
                        ticker=tk,
                        name=str(a.get("name") or ""),
                        weight=min(w, 100.0),
                        rationale=str(a.get("rationale") or ""),
                    )
                )
            )

        if not alloc_items:
            raise ValueError(f"'{name}' 포트폴리오에 비중이 0보다 큰 유효한 종목이 없습니다.")

        total_w = sum(a.weight for a in alloc_items)
        if abs(total_w - 100.0) > 0.05:
            for a in alloc_items:
                a.weight = round((a.weight / total_w) * 100.0, 2)
            diff = round(100.0 - sum(a.weight for a in alloc_items), 2)
            if abs(diff) > 0:
                largest = max(alloc_items, key=lambda item: item.weight)
                largest.weight = round(largest.weight + diff, 2)

        cur = str(data.get("base_currency") or "KRW").upper()
        if cur not in ("KRW", "USD"):
            cur = "KRW"

        reb = str(data.get("rebalance_freq") or "QUARTERLY").upper()
        if reb not in ("NONE", "MONTHLY", "QUARTERLY", "YEARLY", "BAND_5"):
            reb = "QUARTERLY"

        default_bench = "360750" if all(a.market == "KR" for a in alloc_items) else "SPY"
        bench = str(data.get("benchmark") or default_bench).strip() or default_bench

        profile_obj: InvestorProfile | None = None
        if isinstance(data.get("profile"), dict):
            try:
                profile_obj = InvestorProfile(**data["profile"])
            except Exception:
                profile_obj = None

        return PortfolioRecord(
            id=None,
            name=name,
            description=str(data.get("description") or ""),
            base_currency=cur,  # type: ignore[arg-type]
            benchmark=bench,
            rebalance_freq=reb,  # type: ignore[arg-type]
            allocations=alloc_items,
            profile=profile_obj,
        )

    def import_portfolios(
        self,
        records: list[PortfolioRecord],
        mode: PortfolioImportMode = "merge",
    ) -> PortfolioImportResponse:
        if not records:
            raise ValueError("입력할 포트폴리오가 없습니다.")

        validated = [self._validate_imported_record(r, idx + 1) for idx, r in enumerate(records)]
        now = self._now_iso()
        added = 0
        updated = 0

        with self._connect() as conn:
            if mode == "replace":
                conn.execute("DELETE FROM portfolios")

            existing_by_name: dict[str, int] = {}
            if mode == "merge":
                rows = conn.execute("SELECT id, name FROM portfolios ORDER BY id ASC").fetchall()
                for r in rows:
                    existing_by_name[str(r["name"]).strip()] = int(r["id"])

            for rec in validated:
                allocs_json = json.dumps([enrich_allocation(a).model_dump() for a in rec.allocations], ensure_ascii=False)
                profile_json = rec.profile.model_dump_json() if rec.profile else None
                key_name = rec.name.strip()

                if mode == "merge" and key_name in existing_by_name:
                    target_id = existing_by_name[key_name]
                    conn.execute(
                        """
                        UPDATE portfolios
                        SET description = ?, base_currency = ?, benchmark = ?,
                            rebalance_freq = ?, allocations_json = ?, profile_json = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            rec.description,
                            rec.base_currency,
                            rec.benchmark,
                            rec.rebalance_freq,
                            allocs_json,
                            profile_json,
                            now,
                            target_id,
                        ),
                    )
                    updated += 1
                else:
                    cur = conn.execute(
                        """
                        INSERT INTO portfolios
                            (name, description, base_currency, benchmark, rebalance_freq, allocations_json, profile_json, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            key_name,
                            rec.description,
                            rec.base_currency,
                            rec.benchmark,
                            rec.rebalance_freq,
                            allocs_json,
                            profile_json,
                            now,
                            now,
                        ),
                    )
                    if mode == "merge":
                        existing_by_name[key_name] = int(cur.lastrowid)
                    added += 1

        all_items = self.list_portfolios()
        return PortfolioImportResponse(
            added_count=added,
            updated_count=updated,
            total_count=len(all_items),
            portfolios=all_items,
        )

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
