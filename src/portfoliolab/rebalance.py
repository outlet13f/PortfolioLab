from __future__ import annotations

import csv
import io
import math
import re

from portfoliolab.catalog import enrich_allocation, infer_instrument, normalize_ticker
from portfoliolab.market import MarketDataService
from portfoliolab.models import (
    AccountType,
    CurrencyCode,
    HoldingItem,
    RebalanceAction,
    RebalanceRequest,
    RebalanceResponse,
)

TICKER_HEADERS = {"ticker", "symbol", "code", "종목코드", "단축코드", "티커", "종목번호"}
NAME_HEADERS = {"name", "종목명", "상품명", "종목"}
QTY_HEADERS = {"quantity", "qty", "shares", "보유수량", "잔고수량", "수량", "결제잔고"}
COST_HEADERS = {"avg_cost", "average_cost", "cost", "price", "평균단가", "매입단가", "평단가", "매수평균가"}
# Toss accepts fractional quantities down to six decimals
FRACTION_STEPS = 1_000_000
# Part of a fractional buy left as cash, so that fees and a price rise do not make the last order fail
FRACTIONAL_BUY_RESERVE = 0.005
MIN_FRACTIONAL_TRADE_USD = 1.0

ACCOUNT_HEADERS = {"account", "account_type", "계좌", "계좌유형", "계좌구분"}


def _clean_number(val: str) -> float:
    cleaned = re.sub(r"[^\d.\-]", "", val.strip())
    return float(cleaned) if cleaned and cleaned not in ("-", ".", "-.") else 0.0


def parse_holdings_csv(raw_bytes: bytes) -> list[HoldingItem]:
    text = ""
    for enc in ("utf-8-sig", "cp949", "euc-kr", "utf-8"):
        try:
            text = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if not text.strip():
        raise ValueError("CSV 파일 내용을 읽을 수 없습니다.")

    reader = csv.reader(io.StringIO(text))
    rows = [r for r in reader if any(cell.strip() for cell in r)]
    if len(rows) < 2:
        raise ValueError("CSV 파일에 헤더와 최소 1개 이상의 보유 종목 행이 필요합니다.")

    header_idx = 0
    col_map: dict[str, int] = {}
    for idx, row in enumerate(rows[:10]):
        lowered = [c.strip().lower().replace(" ", "_") for c in row]
        t_col = next((i for i, h in enumerate(lowered) if h in TICKER_HEADERS), None)
        q_col = next((i for i, h in enumerate(lowered) if h in QTY_HEADERS), None)
        if t_col is not None and q_col is not None:
            header_idx = idx
            col_map["ticker"] = t_col
            col_map["qty"] = q_col
            n_col = next((i for i, h in enumerate(lowered) if h in NAME_HEADERS), None)
            c_col = next((i for i, h in enumerate(lowered) if h in COST_HEADERS), None)
            a_col = next((i for i, h in enumerate(lowered) if h in ACCOUNT_HEADERS), None)
            if n_col is not None:
                col_map["name"] = n_col
            if c_col is not None:
                col_map["cost"] = c_col
            if a_col is not None:
                col_map["account"] = a_col
            break

    if "ticker" not in col_map or "qty" not in col_map:
        raise ValueError("CSV 헤더에서 '종목코드(ticker)'와 '보유수량(quantity)' 컬럼을 찾을 수 없습니다.")

    parsed: list[HoldingItem] = []
    for row in rows[header_idx + 1 :]:
        if max(col_map.values()) >= len(row):
            continue
        raw_tk = row[col_map["ticker"]].strip()
        if not raw_tk:
            continue
        qty = _clean_number(row[col_map["qty"]])
        if qty <= 0:
            continue
        raw_name = row[col_map["name"]].strip() if "name" in col_map else ""
        avg_cost = _clean_number(row[col_map["cost"]]) if "cost" in col_map else 0.0
        raw_acc = row[col_map["account"]].strip().upper() if "account" in col_map else "GENERAL"
        acc_type: AccountType = "GENERAL"
        if any(k in raw_acc for k in ("연금", "PENSION")):
            acc_type = "PENSION"
        elif "ISA" in raw_acc:
            acc_type = "ISA"
        elif "IRP" in raw_acc:
            acc_type = "IRP"

        info = infer_instrument(raw_tk, raw_name)
        parsed.append(
            HoldingItem(
                ticker=info.ticker,
                name=raw_name or info.name,
                market=info.market,
                currency=info.currency,
                account_type=acc_type,
                quantity=qty,
                avg_cost=avg_cost,
            )
        )

    if not parsed:
        raise ValueError("유효한 보유 수량(>0)을 가진 종목 행이 없습니다.")
    return parsed


def format_signed_shares(shares: float) -> str:
    return f"{shares:+.6f}".rstrip("0").rstrip(".")


def _floor_fraction(shares: float) -> float:
    # The tolerance undoes binary rounding, e.g. 5.123456 * 1e6 = 5123455.999...
    return math.floor(shares * FRACTION_STEPS + 1e-3) / FRACTION_STEPS


class RebalanceCalculator:
    def __init__(self, market: MarketDataService) -> None:
        self.market = market

    def _to_base(self, amount: float, from_cur: CurrencyCode, base_cur: CurrencyCode, fx_usdkrw: float) -> float:
        if from_cur == base_cur:
            return amount
        if from_cur == "USD" and base_cur == "KRW":
            return amount * fx_usdkrw
        if from_cur == "KRW" and base_cur == "USD":
            return amount / fx_usdkrw
        return amount

    def calculate(self, req: RebalanceRequest) -> RebalanceResponse:
        fx_usdkrw = self.market.get_latest_usdkrw()
        target_map: dict[str, float] = {}
        meta_map: dict[str, tuple[str, str, CurrencyCode]] = {}

        allocs = [enrich_allocation(a) for a in req.allocations if a.weight > 0]
        total_w = sum(a.weight for a in allocs) or 100.0
        for a in allocs:
            norm = normalize_ticker(a.ticker)
            target_map[norm] = target_map.get(norm, 0.0) + (a.weight / total_w) * 100.0
            meta_map[norm] = (a.name, a.market, a.currency)

        holdings_qty: dict[str, float] = {}
        holdings_price_override: dict[str, float] = {}
        for h in req.holdings:
            if h.quantity <= 0:
                continue
            norm = normalize_ticker(h.ticker)
            info = infer_instrument(norm, h.name)
            holdings_qty[norm] = holdings_qty.get(norm, 0.0) + h.quantity
            if h.current_price and h.current_price > 0:
                holdings_price_override[norm] = h.current_price
            if norm not in meta_map:
                meta_map[norm] = (h.name or info.name, info.market, info.currency)

        all_tickers = list(dict.fromkeys(list(target_map.keys()) + list(holdings_qty.keys())))
        prices_native: dict[str, float] = {}
        prices_base: dict[str, float] = {}

        for tk in all_tickers:
            _, _, cur = meta_map[tk]
            px = holdings_price_override.get(tk) or self.market.get_latest_price(tk)
            prices_native[tk] = px
            prices_base[tk] = self._to_base(px, cur, req.base_currency, fx_usdkrw)

        current_holdings_val = sum(holdings_qty.get(tk, 0.0) * prices_base[tk] for tk in all_tickers)
        total_budget = current_holdings_val + float(req.additional_cash)
        if total_budget <= 0:
            raise ValueError("보유 자산 평가액과 추가 납입금의 합계가 0보다 커야 리밸런싱을 계산할 수 있습니다.")

        delta_shares_map: dict[str, float] = {tk: 0 for tk in all_tickers}
        fractional = {tk for tk in all_tickers if req.fractional_us and meta_map[tk][1:] == ("US", "USD")}

        def _shares_for(tk: str, value_base: float, is_buy: bool) -> float:
            """Shares worth at most value_base: whole ones, or fractions where the broker supports them."""
            if tk not in fractional:
                return int(math.floor(value_base / prices_base[tk]))
            shares = _floor_fraction(value_base * (1 - FRACTIONAL_BUY_RESERVE if is_buy else 1) / prices_base[tk])
            return shares if shares * prices_native[tk] >= MIN_FRACTIONAL_TRADE_USD else 0

        if req.buy_only:
            # Buy-only mode: never sell; allocate req.additional_cash greedily to the most under-weight target tickers
            cash_pool = float(req.additional_cash)
            target_tickers = [tk for tk in all_tickers if target_map.get(tk, 0.0) > 0]
            # Calculate shortfall vs ideal target value under total_budget
            shortfalls = {
                tk: max(0.0, total_budget * (target_map[tk] / 100.0) - holdings_qty.get(tk, 0.0) * prices_base[tk])
                for tk in target_tickers
            }
            shortfall_sum = sum(shortfalls.values())
            if cash_pool > 0 and shortfall_sum > 0:
                for tk in target_tickers:
                    alloc_cash = cash_pool * (shortfalls[tk] / shortfall_sum)
                    sh = _shares_for(tk, alloc_cash, is_buy=True) if prices_base[tk] > 0 else 0
                    if sh > 0:
                        delta_shares_map[tk] = sh
                spent = sum(delta_shares_map[tk] * prices_base[tk] for tk in target_tickers)
                rem = cash_pool - spent
                # Greedy 1-share top-up with leftover cash for largest remaining drift
                while True:
                    affordable = [tk for tk in target_tickers if tk not in fractional and prices_base[tk] <= rem + 1e-6]
                    if not affordable:
                        break
                    best_tk = max(
                        affordable,
                        key=lambda tk: (target_map[tk] / 100.0) * total_budget
                        - (holdings_qty.get(tk, 0.0) + delta_shares_map[tk]) * prices_base[tk],
                    )
                    gap = (target_map[best_tk] / 100.0) * total_budget - (
                        holdings_qty.get(best_tk, 0.0) + delta_shares_map[best_tk]
                    ) * prices_base[best_tk]
                    if gap <= 0:
                        break
                    delta_shares_map[best_tk] += 1
                    rem -= prices_base[best_tk]
        else:
            # Standard rebalance: sell overweight & non-target holdings, buy underweight
            for tk in all_tickers:
                tgt_w = target_map.get(tk, 0.0) / 100.0
                tgt_val = total_budget * tgt_w
                cur_val = holdings_qty.get(tk, 0.0) * prices_base[tk]
                diff_val = tgt_val - cur_val
                px_b = prices_base[tk]
                if px_b <= 0:
                    continue
                if tgt_w == 0.0:
                    # Liquidate the non-target holding
                    held = holdings_qty.get(tk, 0.0)
                    delta_shares_map[tk] = -(_floor_fraction(held) if tk in fractional else int(math.floor(held)))
                elif diff_val >= 0:
                    delta_shares_map[tk] = _shares_for(tk, diff_val, is_buy=True)
                else:
                    delta_shares_map[tk] = -_shares_for(tk, abs(diff_val), is_buy=False)

        net_trade_base = sum(delta_shares_map[tk] * prices_base[tk] for tk in all_tickers)
        cash_remaining = float(req.additional_cash) - net_trade_base
        post_invested_total = sum(
            (holdings_qty.get(tk, 0.0) + delta_shares_map[tk]) * prices_base[tk] for tk in all_tickers
        )
        denom_post = post_invested_total + max(0.0, cash_remaining)

        actions: list[RebalanceAction] = []
        unmapped: list[RebalanceAction] = []

        for tk in all_tickers:
            name, mkt, cur = meta_map[tk]
            cur_q = holdings_qty.get(tk, 0.0)
            px_n = prices_native[tk]
            px_b = prices_base[tk]
            cur_val_b = cur_q * px_b
            cur_w = (cur_val_b / total_budget * 100.0) if total_budget > 0 else 0.0
            tgt_w = target_map.get(tk, 0.0)
            tgt_val_b = total_budget * (tgt_w / 100.0)
            d_sh = delta_shares_map[tk]
            act_label = "BUY" if d_sh > 0 else ("SELL" if d_sh < 0 else "HOLD")
            post_val_b = (cur_q + d_sh) * px_b
            post_w = (post_val_b / denom_post * 100.0) if denom_post > 0 else 0.0

            row = RebalanceAction(
                ticker=tk,
                name=name,
                market=mkt,  # type: ignore[arg-type]
                currency=cur,
                current_qty=round(cur_q, 6),
                price_native=round(px_n, 2),
                price_base=round(px_b, 2),
                current_value_base=round(cur_val_b, 2),
                current_weight_pct=round(cur_w, 2),
                target_weight_pct=round(tgt_w, 2),
                drift_pct=round(cur_w - tgt_w, 2),
                target_value_base=round(tgt_val_b, 2),
                delta_shares=d_sh,
                action=act_label,  # type: ignore[arg-type]
                trade_amount_native=round(d_sh * px_n, 2),
                trade_amount_base=round(d_sh * px_b, 2),
                post_value_base=round(post_val_b, 2),
                post_weight_pct=round(post_w, 2),
            )
            if tgt_w > 0:
                actions.append(row)
            else:
                unmapped.append(row)

        return RebalanceResponse(
            base_currency=req.base_currency,
            fx_usdkrw=round(fx_usdkrw, 2),
            current_holdings_value=round(current_holdings_val, 2),
            additional_cash=round(float(req.additional_cash), 2),
            total_portfolio_budget=round(total_budget, 2),
            estimated_cash_remaining=round(cash_remaining, 2),
            buy_only=req.buy_only,
            fractional_us=req.fractional_us,
            actions=actions,
            unmapped_holdings=unmapped,
        )
