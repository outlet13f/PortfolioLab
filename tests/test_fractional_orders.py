"""Fractional US orders: calculation, what reaches the broker, and when."""

import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_security import KST, Approver, FakeToss, approver, line, live, toss  # noqa: F401

from portfoliolab import client_bridge
from portfoliolab.api import create_app

PRICES = {"VOO": 600.0, "SCHD": 30.0, "360750": 20_000.0}


def buy(amount: float = 123.45, **kw: object) -> dict:
    base = {"symbol": "VOO", "market": "US", "currency": "USD", "side": "BUY", "order_type": "MARKET", "price": 600}
    return line(**{**base, "quantity": 0, "order_amount": amount, **kw})


def sell(shares: float = 1.25, **kw: object) -> dict:
    base = {"symbol": "SCHD", "market": "US", "currency": "USD", "side": "SELL", "order_type": "MARKET", "price": 30}
    return line(**{**base, "quantity": 0, "fractional_quantity": shares, **kw})


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    app = create_app(db_path=tmp_path / "t.db")
    monkeypatch.setattr(app.state.market, "get_latest_price", PRICES.__getitem__)
    monkeypatch.setattr(app.state.market, "get_latest_usdkrw", lambda: 1400.0)
    return TestClient(app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50000))


def rebalance(client: TestClient, weights: dict[str, float], holdings: dict[str, float], **kw: object) -> dict:
    body = {
        "allocations": [{"ticker": t, "weight": w} for t, w in weights.items()],
        "holdings": [{"ticker": t, "quantity": q} for t, q in holdings.items()],
        "base_currency": "USD",
        "fractional_us": True,
        **kw,
    }
    res = client.post("/api/rebalance", json=body)
    assert res.status_code == 200, res.text
    data = res.json()
    return {"cash": data["estimated_cash_remaining"], **{a["ticker"]: a for a in data["actions"] + data["unmapped_holdings"]}}


# --- Calculation ---


def test_small_budget_can_buy_part_of_an_expensive_share(client: TestClient) -> None:
    res = rebalance(client, {"VOO": 100}, {}, additional_cash=300)
    assert res["VOO"]["delta_shares"] == pytest.approx(0.5 * 0.995, abs=1e-6)
    assert 0 < res["cash"] < 3  # a little is kept for fees and price moves


def test_whole_shares_stay_the_default(client: TestClient) -> None:
    res = rebalance(client, {"VOO": 100}, {}, additional_cash=1500, fractional_us=False)
    assert res["VOO"]["delta_shares"] == 2


def test_korean_stocks_are_never_split(client: TestClient) -> None:
    res = rebalance(client, {"360750": 50, "VOO": 50}, {}, additional_cash=1_000_000, base_currency="KRW")
    assert res["360750"]["delta_shares"] == 25
    assert res["VOO"]["delta_shares"] % 1 > 0


def test_removed_holding_is_sold_to_the_last_fraction(client: TestClient) -> None:
    res = rebalance(client, {"VOO": 100}, {"SCHD": 5.123456})
    assert res["SCHD"]["delta_shares"] == -5.123456
    assert res["SCHD"]["current_qty"] == 5.123456


def test_never_sells_more_than_is_held(client: TestClient) -> None:
    for held in (0.000001, 0.1, 1.1, 2.675, 1234.567891):
        res = rebalance(client, {"VOO": 100}, {"SCHD": held}, additional_cash=100)
        assert -res["SCHD"]["delta_shares"] <= held


def test_buy_only_spends_cash_on_fractions_without_selling(client: TestClient) -> None:
    res = rebalance(client, {"VOO": 50, "SCHD": 50}, {"SCHD": 10}, additional_cash=100, buy_only=True)
    assert res["VOO"]["delta_shares"] > 0 and res["SCHD"]["delta_shares"] >= 0
    assert 0 <= res["cash"] < 1


def test_tiny_differences_are_not_traded(client: TestClient) -> None:
    res = rebalance(client, {"VOO": 50, "SCHD": 50}, {"VOO": 1, "SCHD": 20.01})
    assert res["VOO"]["action"] == res["SCHD"]["action"] == "HOLD"


def test_fractions_appear_in_every_export(client: TestClient) -> None:
    body = {"allocations": [{"ticker": "VOO", "weight": 100}], "holdings": [], "additional_cash": 300, "base_currency": "USD"}
    reb = client.post("/api/rebalance", json={**body, "fractional_us": True}).json()
    assert reb["fractional_us"] is True
    plan = {"portfolio": {"name": "t", "allocations": body["allocations"]}, "rebalance": reb}
    assert "+0.4975주" in client.post("/api/export/markdown", json=plan).text
    assert "+0.4975주" in client.post("/api/export/html", json=plan).text
    assert "0.4975" in client.post("/api/export/rebalance-csv", json=reb).text


# --- What reaches the broker ---


def test_fractional_orders_use_the_brokers_format(toss: FakeToss, approver: Approver) -> None:  # noqa: F811
    res = live(buy(), sell())
    assert res["submitted_count"] == 2, res
    sent = [{k: v for k, v in o.items() if k != "clientOrderId"} for o in toss.orders]
    assert sent == [
        {"symbol": "SCHD", "side": "SELL", "orderType": "MARKET", "quantity": "1.25"},
        {"symbol": "VOO", "side": "BUY", "orderType": "MARKET", "orderAmount": "123.45"},
    ]


def test_smallest_fraction_is_written_as_a_plain_number(toss: FakeToss, approver: Approver) -> None:  # noqa: F811
    live(sell(0.000001))
    assert toss.orders[0]["quantity"] == "0.000001"


def test_approval_shows_amount_and_estimated_shares(toss: FakeToss, approver: Approver) -> None:  # noqa: F811
    live(buy(), sell())
    assert "매수 VOO" in approver.prompts[0] and "$123.45어치 (약 0.20575주)" in approver.prompts[0]
    assert "1.25주" in approver.prompts[0]


def test_amount_orders_count_toward_the_limit(toss: FakeToss, approver: Approver) -> None:  # noqa: F811
    res = live(buy(1000), max_total_krw=1_000_000)
    assert res["ok"] is False and "한도" in res["error"]
    assert toss.orders == [] and approver.prompts == []


@pytest.mark.parametrize(
    "bad",
    [
        buy(side="SELL"),
        sell(side="BUY"),
        buy(order_type="LIMIT"),
        sell(order_type="LIMIT"),
        {**buy(), "symbol": "005930", "market": "KR"},
        {**sell(), "symbol": "005930", "market": "KR"},
        {**buy(), "fractional_quantity": 1.5},
        {**buy(), "quantity": 3},
        buy(0.001),
        buy(1e30),
        sell(1e30),
        sell(1.2345678),
        line(quantity=1.7),
        line(quantity=0),
    ],
)
def test_impossible_fractional_orders_are_refused_on_the_pc(toss: FakeToss, approver: Approver, bad: dict) -> None:  # noqa: F811
    res = live(bad)
    assert res["ok"] is False and re.search("[가-힣]", res["error"]), res
    assert toss.orders == [] and approver.prompts == []


# --- Regular hours only ---


def test_fractional_order_outside_hours_stops_before_approval(toss: FakeToss, approver: Approver) -> None:  # noqa: F811
    start = datetime.now(KST) + timedelta(hours=5)
    toss.regular_hours = (start, start + timedelta(hours=6.5))
    res = live(buy(), line())
    assert res["ok"] is False
    assert start.strftime("%m/%d %H:%M") in res["error"]
    assert (start + timedelta(hours=5.5)).strftime("%m/%d %H:%M") in res["error"]
    assert toss.orders == [] and approver.prompts == []


def test_last_hour_is_already_closed_for_fractions(toss: FakeToss, approver: Approver) -> None:  # noqa: F811
    now = datetime.now(KST)
    toss.regular_hours = (now - timedelta(hours=6), now + timedelta(minutes=59))
    assert live(buy())["ok"] is False
    assert toss.orders == []


def test_whole_share_orders_do_not_depend_on_the_hours(toss: FakeToss, approver: Approver) -> None:  # noqa: F811
    toss.regular_hours = (datetime.now(KST) + timedelta(hours=5), datetime.now(KST) + timedelta(hours=11))
    assert live(line())["submitted_count"] == 1


def test_dry_run_works_any_time_and_mentions_the_hours(toss: FakeToss) -> None:  # noqa: F811
    start = datetime.now(KST) + timedelta(hours=5)
    toss.regular_hours = (start, start + timedelta(hours=6.5))
    res = client_bridge.handle_toss_action("toss_execute", {"dry_run": True, "orders": [buy()]})
    assert res["ok"] is True and res["results"][0]["size_label"] == "$123.45어치 (약 0.20575주)"
    assert start.strftime("%m/%d %H:%M") in res["cash_check_note"]


# --- Through the server, and an outdated bridge ---


def test_page_can_send_fractional_orders(client: TestClient, toss: FakeToss) -> None:  # noqa: F811
    res = client.post("/api/toss/orders/execute", json={"orders": [buy(), sell()]})
    assert res.status_code == 200, res.text
    assert [r["toss_payload"].get("orderAmount") for r in res.json()["results"]] == [None, "123.45"]


@pytest.mark.parametrize("bad", [{**buy(), "quantity": 1}, line(quantity=0), {**buy(), "fractional_quantity": 0.5}])
def test_server_accepts_exactly_one_kind_of_size(client: TestClient, toss: FakeToss, bad: dict) -> None:  # noqa: F811
    assert client.post("/api/toss/orders/execute", json={"orders": [bad]}).status_code == 422


def test_filled_quantity_is_read_from_the_execution(toss: FakeToss) -> None:  # noqa: F811
    toss.order_list = [
        {
            "orderId": "1", "symbol": "VOO", "side": "BUY", "orderType": "MARKET", "status": "FILLED", "price": None,
            "quantity": "0.205", "orderAmount": "123.45", "currency": "USD",
            "execution": {"filledQuantity": "0.205", "averageFilledPrice": "602.19"},
        }
    ]
    order = client_bridge.handle_toss_action("toss_list_orders", {"status_filter": "CLOSED"})["orders"][0]
    assert (order["filled_quantity"], order["average_filled_price"], order["order_amount"]) == (0.205, 602.19, 123.45)

