"""Regression tests for the 2026-12-22 security review (order authorization, local-only access, input limits)."""

import csv
import gzip
import io
import json
import os
import socket
import subprocess
import sys
import textwrap
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from portfoliolab import client_bridge
from portfoliolab.api import create_app
from portfoliolab.bridge_hub import CLIBridgeHub
from portfoliolab.models import AIDesignResponse, HoldingItem, PortfolioRecord

SRC_DIR = Path(client_bridge.__file__).resolve().parents[1]
EVIL = "https://evil.example"
KST = timezone(timedelta(hours=9))


class FakeToss:
    def __init__(self) -> None:
        self.orders: list[dict] = []
        self.order_accounts: list[str] = []
        self.canceled: list[str] = []
        now = datetime.now(KST)
        self.regular_hours = (now - timedelta(hours=1), now + timedelta(hours=3))
        self.order_list: list[dict] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: object) -> None:
                return

            def _json(self, payload: dict) -> None:
                body = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                if self.path.startswith("/api/v1/accounts"):
                    self._json({"result": [{"accountSeq": 1, "accountNo": "11112222333"}, {"accountSeq": 2, "accountNo": "99998888777"}]})
                elif self.path.startswith("/api/v1/market-calendar/US"):
                    start, end = (t.isoformat() for t in fake.regular_hours)
                    closed = {"date": "2026-01-01", "regularMarket": None}
                    day = {"date": "2026-01-02", "regularMarket": {"startTime": start, "endTime": end}}
                    self._json({"result": {"today": closed, "previousBusinessDay": closed, "nextBusinessDay": day}})
                elif self.path.startswith("/api/v1/orders"):
                    self._json({"result": {"orders": fake.order_list}})
                else:
                    self._json({"result": {"cashBuyingPower": "1000000"}})

            def do_POST(self) -> None:
                raw = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
                if self.path == "/oauth2/token":
                    self._json({"access_token": "fake", "expires_in": 3600})
                elif self.path.endswith("/cancel"):
                    fake.canceled.append(self.path.split("/")[-2])
                    self._json({"result": {}})
                else:
                    fake.orders.append(json.loads(raw))
                    fake.order_accounts.append(self.headers["X-Tossinvest-Account"])
                    self._json({"result": {"orderId": f"ORD-{len(fake.orders)}"}})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()


class Approver:
    """Stands in for the human at the terminal."""

    def __init__(self) -> None:
        self.answer = True
        self.prompts: list[str] = []

    def __call__(self, lines: list[str]) -> bool:
        self.prompts.append("\n".join(lines))
        return self.answer


@pytest.fixture
def toss(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeToss]:
    fake = FakeToss()
    cfg = tmp_path / "toss.json"
    cfg.write_text(json.dumps({"client_id": "demo-client", "client_secret": "demo", "account_seq": 1, "base_url": fake.url}))
    for name in ("TOSS_CLIENT_ID", "TOSS_CLIENT_SECRET", "TOSS_ACCOUNT_SEQ", "TOSS_BASE_URL", "TOSS_MAX_ORDER_KRW"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PORTFOLIOLAB_TOSS_CONFIG", str(cfg))
    monkeypatch.setattr(client_bridge, "TOSS_CLIENT", client_bridge.TossBrokerClient())
    monkeypatch.setattr(client_bridge.time, "sleep", lambda _s: None)
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


@pytest.fixture
def approver(monkeypatch: pytest.MonkeyPatch) -> Approver:
    fake = Approver()
    monkeypatch.setattr(client_bridge, "request_terminal_approval", fake, raising=False)
    return fake


def line(**kw: object) -> dict:
    return {"symbol": "005930", "side": "BUY", "order_type": "LIMIT", "quantity": 1, "price": 80_000, **kw}


def live(*orders: dict, request_id: str = "req-00000001", **kw: object) -> dict:
    body = {"dry_run": False, "confirm_live": True, "request_id": request_id, "orders": list(orders) or [line()], **kw}
    return client_bridge.handle_toss_action("toss_execute", body)


# --- 1. Approval on the PC, not only a pairing code ---


def test_live_order_is_not_sent_when_pc_user_declines(toss: FakeToss, approver: Approver) -> None:
    approver.answer = False
    res = live()
    assert res["ok"] is False and "승인" in res["error"]
    assert toss.orders == []


def test_live_order_is_sent_after_pc_user_approves(toss: FakeToss, approver: Approver) -> None:
    assert live()["submitted_count"] == 1
    assert len(toss.orders) == 1


def test_approval_prompt_shows_what_will_be_ordered(toss: FakeToss, approver: Approver) -> None:
    live(line(quantity=7), account_seq=2)
    prompt = approver.prompts[0]
    for expected in ("999****777", "005930", "7주", "80000", "매수"):
        assert expected in prompt


def test_web_supplied_name_cannot_rewrite_the_terminal(toss: FakeToss, approver: Approver) -> None:
    live(line(name="삼성전자\x1b[2J\r\n가짜 줄\u202e"))
    assert not any(ch in approver.prompts[0] for ch in ("\x1b", "\r", "\u202e"))
    assert "\n가짜 줄" not in approver.prompts[0]


def test_symbol_must_look_like_a_ticker(toss: FakeToss, approver: Approver) -> None:
    assert live(line(symbol="VOO\x1b[1A"))["ok"] is False
    assert toss.orders == [] and approver.prompts == []


def test_dry_run_does_not_ask_for_approval(toss: FakeToss, approver: Approver) -> None:
    res = client_bridge.handle_toss_action("toss_execute", {"dry_run": True, "orders": [line()]})
    assert res["ok"] is True and approver.prompts == []


def test_cancel_needs_approval(toss: FakeToss, approver: Approver) -> None:
    approver.answer = False
    assert client_bridge.handle_toss_action("toss_cancel_order", {"order_id": "ORD-9"})["ok"] is False
    assert toss.canceled == []
    approver.answer = True
    assert client_bridge.handle_toss_action("toss_cancel_order", {"order_id": "ORD-9"})["ok"] is True
    assert toss.canceled == ["ORD-9"]


APPROVAL_CHILD = textwrap.dedent(
    """
    import os, sys
    if len(sys.argv) > 1:
        import fcntl, termios
        fcntl.ioctl(os.open(sys.argv[1], os.O_RDWR), termios.TIOCSCTTY, 0)
    from portfoliolab.client_bridge import request_terminal_approval
    print(request_terminal_approval(["ORDER LINE"], timeout=float(os.environ["T"])))
    """
)


def _ask(typed: str | None, *, terminal: bool = True, timeout: float = 10.0) -> tuple[str, str]:
    """Run the real prompt in its own session, with stdin as a pipe like `curl ... | python3`."""
    import pty
    import select

    master, slave = pty.openpty()
    proc = subprocess.Popen(
        [sys.executable, "-c", APPROVAL_CHILD, *([os.ttyname(slave)] if terminal else [])],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
        env={**os.environ, "PYTHONPATH": str(SRC_DIR), "T": str(timeout)},
    )
    shown = b""
    try:
        # Keep reading: macOS holds an exiting process until its terminal output is consumed.
        answered = typed is None
        deadline = time.monotonic() + 20
        while proc.poll() is None and time.monotonic() < deadline:
            if select.select([master], [], [], 0.05)[0]:
                shown += os.read(master, 4096)
            if not answered and b"Enter: " in shown:
                os.write(master, typed.encode())
                answered = True
        out, _ = proc.communicate(timeout=5)
    finally:
        proc.kill()
        os.close(master)
        os.close(slave)
    return out.strip(), shown.decode(errors="replace")


@pytest.mark.skipif(os.name == "nt", reason="POSIX terminal")
@pytest.mark.parametrize(("typed", "expected"), [("yes\n", "True"), ("n\n", "False"), ("\n", "False")])
def test_terminal_prompt_reads_the_answer_even_when_stdin_is_a_pipe(typed: str, expected: str) -> None:
    out, shown = _ask(typed)
    assert out == expected
    assert "ORDER LINE" in shown


@pytest.mark.skipif(os.name == "nt", reason="POSIX terminal")
def test_terminal_prompt_times_out_as_refusal() -> None:
    assert _ask(None, timeout=0.3)[0] == "False"


@pytest.mark.skipif(os.name == "nt", reason="POSIX terminal")
def test_no_terminal_means_refusal() -> None:
    assert _ask(None, terminal=False)[0] == "False"


def test_pairing_codes_are_too_long_to_guess() -> None:
    hub = CLIBridgeHub()
    assert len(hub.register()["pairing_code"]) >= 10
    assert hub.register(preferred_code="ABCD")["pairing_code"] != "ABCD"
    assert hub.register(preferred_code="ABCDEFGHJK")["pairing_code"] == "ABCDEFGHJK"


def test_relay_waits_longer_than_the_approval_prompt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_app(db_path=tmp_path / "t.db")
    seen: dict = {}

    async def fake_dispatch(**kw: object) -> dict:
        seen.update(kw)
        return {"ok": True, "data": {"ok": True}}

    monkeypatch.setattr(app.state.bridge_hub, "dispatch_job", fake_dispatch)
    monkeypatch.setattr(CLIBridgeHub, "is_paired", lambda *_a: True)
    body = {"bridge_code": "X", "orders": [line()]}
    assert TestClient(app).post("/api/toss/orders/execute", json=body).status_code == 200
    assert seen["timeout"] > client_bridge.APPROVAL_TIMEOUT_SEC


# --- 2. Model names cannot become options or commands ---

BAD_MODELS = ["--yolo", "-y", "sonnet&calc.exe", "a b", "../files?x=", "x\n", "%PATH%"]


@pytest.mark.parametrize("field", ["gemini_model", "claude_model"])
@pytest.mark.parametrize("model", BAD_MODELS)
def test_api_rejects_unsafe_model_names(tmp_path: Path, field: str, model: str) -> None:
    client = TestClient(create_app(db_path=tmp_path / "t.db"))
    assert client.post("/api/ai/prompt", json={"profile": {}, field: model}).status_code == 422


@pytest.mark.parametrize("model", ["gemini-2.5-flash-lite", "claude-opus-5-6", ""])
def test_api_accepts_normal_model_names(tmp_path: Path, model: str) -> None:
    client = TestClient(create_app(db_path=tmp_path / "t.db"))
    res = client.post("/api/ai/prompt", json={"profile": {}, "gemini_model": model, "claude_model": model})
    assert res.status_code == 200


@pytest.mark.parametrize("provider", ["gemini", "claude"])
@pytest.mark.parametrize("model", BAD_MODELS)
def test_bridge_never_launches_a_cli_with_an_unsafe_model(monkeypatch: pytest.MonkeyPatch, provider: str, model: str) -> None:
    launched: list[list[str]] = []
    monkeypatch.setattr(client_bridge, "resolve_gemini_command", lambda: ["gemini"])
    monkeypatch.setattr(client_bridge, "resolve_claude_command", lambda: ["claude"])
    monkeypatch.setattr(
        client_bridge.subprocess, "run", lambda cmd, **kw: launched.append(cmd) or subprocess.CompletedProcess(cmd, 0, "{}", "")
    )
    res = client_bridge.invoke_local_cli(provider, "hi", gemini_model=model, claude_model=model)
    assert res["ok"] is False and launched == []


# --- 3. Local dashboard only answers its own page ---


def local_client(tmp_path: Path, host: str = "127.0.0.1:8765", peer: str = "127.0.0.1") -> TestClient:
    return TestClient(create_app(db_path=tmp_path / "t.db"), base_url=f"http://{host}", client=(peer, 50000))


def test_foreign_site_gets_no_cors_grant(tmp_path: Path) -> None:
    res = local_client(tmp_path).options(
        "/api/toss/orders/execute", headers={"Origin": EVIL, "Access-Control-Request-Method": "POST"}
    )
    assert "access-control-allow-origin" not in res.headers


@pytest.mark.parametrize("origin", [EVIL, "null", "http://127.0.0.1:9999"])
def test_foreign_origin_is_refused(tmp_path: Path, toss: FakeToss, approver: Approver, origin: str) -> None:
    client = local_client(tmp_path)
    for path in ("/api/toss/orders/execute", "/api/toss/sync", "/api/portfolios/import"):
        assert client.post(path, json={"orders": [line()]}, headers={"Origin": origin}).status_code == 403
    assert approver.prompts == []


def test_own_page_can_use_the_local_dashboard(tmp_path: Path, toss: FakeToss) -> None:
    res = local_client(tmp_path).post("/api/toss/orders/list", json={}, headers={"Origin": "http://127.0.0.1:8765"})
    assert res.status_code == 200


def test_deployed_page_behind_a_proxy_is_same_origin(tmp_path: Path) -> None:
    client = local_client(tmp_path, host="10.0.0.5:10000", peer="10.0.0.1")
    headers = {"Origin": "https://lab.example.com", "X-Forwarded-Host": "lab.example.com"}
    assert client.post("/api/ai/prompt", json={"profile": {}}, headers=headers).status_code == 200


@pytest.mark.parametrize(("host", "peer"), [("rebind.evil.example:8765", "127.0.0.1"), ("127.0.0.1:8765", "203.0.113.9")])
def test_toss_keys_on_this_machine_are_only_usable_from_this_machine(tmp_path: Path, toss: FakeToss, host: str, peer: str) -> None:
    client = local_client(tmp_path, host=host, peer=peer)
    assert client.get("/api/toss/status").status_code == 403
    assert client.post("/api/toss/sync", json={}).status_code == 403


# --- 4 & 8. Local bridge origin and Host checks ---


@pytest.fixture
def bridge_port() -> Iterator[int]:
    state = client_bridge.build_bridge_state(server="", allow_origins=[], allow_any_origin=False, no_relay=False)
    state.pairing_code = "SECRETCODE"
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), client_bridge.make_http_handler(state))
    threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True).start()
    yield httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def bridge_call(port: int, path: str, method: str = "GET", **headers: str) -> tuple[int, str]:
    data = b"{}" if method == "POST" else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, exc.read().decode()


def test_bridge_without_a_server_refuses_foreign_sites(bridge_port: int) -> None:
    assert bridge_call(bridge_port, "/toss/orders/list", "POST", Origin=EVIL)[0] == 403
    assert bridge_call(bridge_port, "/health", Origin="http://127.0.0.1:8765")[0] == 200


@pytest.mark.parametrize("method", ["GET", "POST", "OPTIONS"])
def test_bridge_refuses_a_rebound_host_name(bridge_port: int, method: str) -> None:
    status, body = bridge_call(bridge_port, "/health", method, Host=f"rebind.evil.example:{bridge_port}")
    assert status == 403 and "SECRETCODE" not in body


def test_bridge_answers_loopback_names(bridge_port: int) -> None:
    for host in (f"localhost:{bridge_port}", f"127.0.0.1:{bridge_port}", f"[::1]:{bridge_port}"):
        assert bridge_call(bridge_port, "/health", Host=host)[0] == 200


# --- 5. The limit is set on the PC ---


def test_web_request_cannot_raise_the_limit(toss: FakeToss, approver: Approver) -> None:
    res = live(line(quantity=10_000), max_total_krw=1e15)
    assert res["ok"] is False and "한도" in res["error"]
    assert toss.orders == []


def test_web_request_can_lower_the_limit(toss: FakeToss, approver: Approver) -> None:
    assert live(line(quantity=2), max_total_krw=100_000)["ok"] is False


def test_limit_comes_from_the_pc_config(toss: FakeToss, approver: Approver) -> None:
    cfg = client_bridge.get_toss_config_path()
    cfg.write_text(json.dumps({**json.loads(cfg.read_text()), "max_order_krw": 150_000}))
    assert live(line(quantity=2))["ok"] is False
    assert live(line(quantity=1))["ok"] is True


@pytest.mark.parametrize("bad", ["abc", -1, 0, "nan", "inf"])
def test_broken_limit_setting_blocks_orders(toss: FakeToss, approver: Approver, bad: object) -> None:
    cfg = client_bridge.get_toss_config_path()
    cfg.write_text(json.dumps({**json.loads(cfg.read_text()), "max_order_krw": bad}))
    assert live()["ok"] is False
    assert toss.orders == []


def test_market_order_needs_a_reference_price(toss: FakeToss, approver: Approver) -> None:
    res = live(line(order_type="MARKET", price=0, quantity=1_000_000))
    assert res["ok"] is False and toss.orders == []


def test_market_order_counts_toward_the_limit(toss: FakeToss, approver: Approver) -> None:
    assert live(line(order_type="MARKET", quantity=10_000))["ok"] is False
    assert live(line(order_type="MARKET"))["ok"] is True
    assert "price" not in toss.orders[0]


def test_understated_exchange_rate_does_not_bypass_the_limit(toss: FakeToss, approver: Approver) -> None:
    assert live(line(symbol="VOO", price=600, quantity=1000), fx_usdkrw=1)["ok"] is False


@pytest.mark.parametrize("bad", ["nan", "inf"])
def test_non_finite_price_is_refused(toss: FakeToss, approver: Approver, bad: str) -> None:
    assert live(line(price=bad))["ok"] is False
    assert toss.orders == []


# --- 6. Never fall back to another account ---


@pytest.mark.parametrize("dry_run", [True, False])
def test_unknown_account_is_refused(toss: FakeToss, approver: Approver, dry_run: bool) -> None:
    res = live(account_seq=777, dry_run=dry_run)
    assert res["ok"] is False and "777" in res["error"]
    assert toss.orders == []


def test_requested_account_is_used(toss: FakeToss, approver: Approver) -> None:
    live(account_seq=2)
    assert toss.order_accounts == ["2"]


# --- Retrying after a timeout must not order twice ---


def test_same_request_id_is_sent_once(toss: FakeToss, approver: Approver) -> None:
    first, second = live(), live()
    assert first == second
    assert len(toss.orders) == 1 and len(approver.prompts) == 1


def test_new_request_id_is_a_new_order(toss: FakeToss, approver: Approver) -> None:
    live()
    live(request_id="req-00000002")
    assert len({o["clientOrderId"] for o in toss.orders}) == 2


def test_client_order_id_survives_a_bridge_restart(toss: FakeToss, approver: Approver, monkeypatch: pytest.MonkeyPatch) -> None:
    live()
    monkeypatch.setattr(client_bridge, "TOSS_CLIENT", client_bridge.TossBrokerClient())
    live()
    assert len({o["clientOrderId"] for o in toss.orders}) == 1


def test_request_id_cannot_be_reused_for_other_orders(toss: FakeToss, approver: Approver) -> None:
    live()
    assert live(line(quantity=3))["ok"] is False
    assert len(toss.orders) == 1


def test_declined_request_can_be_approved_later(toss: FakeToss, approver: Approver) -> None:
    approver.answer = False
    live()
    approver.answer = True
    assert live()["submitted_count"] == 1


def test_retry_while_waiting_for_approval_is_refused(toss: FakeToss, monkeypatch: pytest.MonkeyPatch) -> None:
    retries: list[dict] = []

    def approve(lines: list[str]) -> bool:
        retries.append(live())
        return True

    monkeypatch.setattr(client_bridge, "request_terminal_approval", approve, raising=False)
    assert live()["submitted_count"] == 1
    assert retries[0]["ok"] is False and len(toss.orders) == 1


def test_live_order_requires_a_request_id(toss: FakeToss, approver: Approver) -> None:
    assert live(request_id="")["ok"] is False
    assert toss.orders == []


def test_us_ticker_cannot_be_priced_in_won(toss: FakeToss, approver: Approver) -> None:
    assert live(line(symbol="VOO", market="KR", price=600, quantity=1000))["ok"] is False
    assert toss.orders == []


def test_cancel_order_id_stays_inside_its_path(toss: FakeToss, approver: Approver) -> None:
    client_bridge.handle_toss_action("toss_cancel_order", {"order_id": "../accounts/1"})
    assert toss.canceled in ([], ["..%2Faccounts%2F1"])


# --- Toss gzips every response, even when asked not to ---


class GzipToss(BaseHTTPRequestHandler):
    denied = False

    def log_message(self, fmt: str, *args: object) -> None:
        return

    def _reply(self) -> None:
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        status, payload = 200, {"access_token": "fake", "expires_in": 3600}
        if self.denied:
            status, payload = 403, {"error": "access_denied", "error_description": "IP address not allowed"}
        elif self.path.startswith("/api/v1/accounts"):
            payload = {"result": [{"accountSeq": 1, "accountNo": "11112222333"}]}
        elif self.path.startswith("/api/v1/holdings"):
            status, payload = 400, {"message": "점검 중입니다"}
        body = gzip.compress(json.dumps(payload).encode())
        self.send_response(status)
        self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _reply


@pytest.fixture
def gzip_toss(toss: FakeToss, monkeypatch: pytest.MonkeyPatch) -> Iterator[type[GzipToss]]:
    monkeypatch.setattr(GzipToss, "denied", False)
    server = ThreadingHTTPServer(("127.0.0.1", 0), GzipToss)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    monkeypatch.setenv("TOSS_BASE_URL", f"http://127.0.0.1:{server.server_address[1]}")
    yield GzipToss
    server.shutdown()
    server.server_close()


def test_compressed_toss_responses_are_read(gzip_toss: type[GzipToss]) -> None:
    assert client_bridge.TOSS_CLIENT.list_accounts()[0]["account_seq"] == 1


def test_compressed_toss_error_reason_is_shown(gzip_toss: type[GzipToss]) -> None:
    assert "점검 중입니다" in client_bridge.handle_toss_action("toss_sync", {})["error"]


def test_token_403_shows_the_reason_toss_gave(gzip_toss: type[GzipToss]) -> None:
    gzip_toss.denied = True
    assert "IP address not allowed" in client_bridge.handle_toss_action("toss_sync", {})["error"]


# --- 7. Visitors of a deployed server never share saved data ---

PORTFOLIO = {"name": "내 노후 자금", "allocations": [{"ticker": "360750", "weight": 100}]}
HOLDING = {"ticker": "360750", "quantity": 12, "avg_cost": 15000}


@pytest.fixture
def visitor(tmp_path: Path) -> TestClient:
    """A browser on the internet, using the deployed site."""
    client = local_client(tmp_path, host="lab.example.com", peer="203.0.113.9")
    app = client.app
    app.state.market.get_latest_price = lambda ticker: 18_000.0
    # Data somehow already on the server (e.g. saved by an older version)
    app.state.storage.save_portfolio(other_visitors_portfolio())
    app.state.storage.replace_holdings([HoldingItem(**HOLDING)])
    return client


def other_visitors_portfolio() -> PortfolioRecord:
    return PortfolioRecord(**{**PORTFOLIO, "name": "다른 방문자의 비밀"})


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/api/portfolios", None),
        ("GET", "/api/portfolios/export", None),
        ("POST", "/api/portfolios", PORTFOLIO),
        ("POST", "/api/portfolios/import", {"mode": "replace", "portfolios": [PORTFOLIO]}),
        ("DELETE", "/api/portfolios/1", None),
        ("GET", "/api/holdings", None),
        ("PUT", "/api/holdings", []),
    ],
)
def test_visitor_cannot_reach_data_stored_on_the_server(visitor: TestClient, method: str, path: str, body: object) -> None:
    res = visitor.request(method, path, json=body)
    assert res.status_code == 403
    assert "비밀" not in res.text
    storage = visitor.app.state.storage
    assert [p.name for p in storage.list_portfolios()] == ["다른 방문자의 비밀"]
    assert len(storage.list_holdings()) == 1


@pytest.mark.parametrize("save", ["true", "false"])
def test_visitor_csv_is_parsed_but_never_stored(visitor: TestClient, save: str) -> None:
    files = {"file": ("h.csv", "ticker,quantity\nSPY,3\n")}
    res = visitor.post(f"/api/holdings/upload-csv?save={save}", files=files)
    assert res.status_code == 200 and [h["ticker"] for h in res.json()] == ["SPY"]
    assert [h.ticker for h in visitor.app.state.storage.list_holdings()] == ["360750"]


def test_visitor_holdings_are_priced_without_being_stored(visitor: TestClient) -> None:
    res = visitor.post("/api/holdings/price", json=[{"ticker": "360750.KS", "quantity": 5}, {"ticker": "SPY", "quantity": 0}])
    assert res.status_code == 200
    assert [(h["ticker"], h["market"], h["quantity"], h["current_price"]) for h in res.json()] == [("360750", "KR", 5, 18_000)]
    assert visitor.app.state.storage.list_holdings()[0].quantity == 12


def test_visitor_backup_is_validated_without_being_stored(visitor: TestClient) -> None:
    res = visitor.post("/api/portfolios/parse", json={"raw_json": json.dumps([PORTFOLIO])})
    assert res.status_code == 200 and [p["name"] for p in res.json()] == ["내 노후 자금"]
    assert visitor.post("/api/portfolios/parse", json={"raw_json": "{"}).status_code == 400
    assert len(visitor.app.state.storage.list_portfolios()) == 1


def test_visitor_search_covers_only_their_own_portfolios(visitor: TestClient) -> None:
    body = {"source_filter": "SAVED", "saved_portfolios": [{**PORTFOLIO, "id": 7}]}
    found = visitor.post("/api/portfolios/discover", json=body).json()["results"]
    assert [(i["name"], i["saved_id"]) for i in found] == [("내 노후 자금", 7)]
    assert visitor.post("/api/portfolios/discover", json={"source_filter": "SAVED"}).json()["results"] == []


def test_storage_mode_tells_the_page_where_to_save(tmp_path: Path, visitor: TestClient) -> None:
    assert visitor.get("/api/storage-mode").json() == {"mode": "browser"}
    assert local_client(tmp_path).get("/api/storage-mode").json() == {"mode": "server"}
    rebound = local_client(tmp_path, host="rebind.evil.example:8765")
    assert rebound.get("/api/storage-mode").json() == {"mode": "browser"}


def test_local_dashboard_still_saves_on_this_machine(tmp_path: Path) -> None:
    client = local_client(tmp_path)
    client.app.state.market.get_latest_price = lambda ticker: 18_000.0
    assert client.post("/api/portfolios", json=PORTFOLIO).status_code == 200
    assert client.put("/api/holdings", json=[HOLDING]).status_code == 200
    assert [p["name"] for p in client.get("/api/portfolios").json()] == ["내 노후 자금"]
    assert client.get("/api/holdings").json()[0]["quantity"] == 12


# --- Relay access: the code only introduces a browser; the PC decides ---

NUMBER = "4821"


class Relay:
    """A deployed server, a paired PC answering jobs, and visitors on the internet."""

    def __init__(self, tmp_path: Path) -> None:
        self.app = create_app(db_path=tmp_path / "t.db")
        self.hub = self.app.state.bridge_hub
        self.pc = self.browser()
        body = {"platform": "macOS", "hostname": "my-mac", "toss": {"configured": True, "client_id_hint": "abcd****"}}
        reg = self.pc.post("/api/cli-bridge/register", json=body).json()
        self.code, self.secret = reg["pairing_code"], reg["bridge_secret"]
        self.jobs: list[dict] = []

    def browser(self, ip: str = "203.0.113.9") -> TestClient:
        return TestClient(self.app, base_url="http://lab.example.com", client=(ip, 50000))

    def answer_one_job(self) -> threading.Thread:
        def work() -> None:
            headers = {"X-Bridge-Secret": self.secret}
            job = self.pc.get(f"/api/cli-bridge/poll?code={self.code}&timeout=5", headers=headers).json()["job"]
            if job is None:
                return
            self.jobs.append(job)
            data = client_bridge.handle_bridge_action(job["action"], job["payload"])
            body = {"code": self.code, "job_id": job["job_id"], "ok": bool(data.get("ok")), "error": data.get("error", ""), "data": data}
            self.pc.post("/api/cli-bridge/result", headers=headers, json=body)

        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        return thread

    def pair(self, browser: TestClient) -> object:
        thread = self.answer_one_job()
        res = browser.post("/api/cli-bridge/pair", json={"code": self.code, "confirm_number": NUMBER})
        thread.join(timeout=10)
        return res


@pytest.fixture
def relay(tmp_path: Path) -> Relay:
    return Relay(tmp_path)


def relay_calls(browser: TestClient, code: str, **headers: str) -> list[int]:
    return [
        browser.post("/api/toss/sync", json={"bridge_code": code}, headers=headers).status_code,
        browser.post("/api/toss/orders/list", json={"bridge_code": code}, headers=headers).status_code,
        browser.post("/api/toss/orders/execute", json={"bridge_code": code, "orders": [line()]}, headers=headers).status_code,
        browser.post("/api/toss/orders/cancel", json={"bridge_code": code, "order_id": "1"}, headers=headers).status_code,
        browser.get(f"/api/toss/status?bridge_code={code}", headers=headers).status_code,
        browser.post("/api/ai/design", json={"profile": {}, "provider": "gemini", "bridge_code": code}, headers=headers).status_code,
    ]


def test_code_alone_cannot_use_the_pc(relay: Relay) -> None:
    assert relay_calls(relay.browser(), relay.code) == [401] * 6
    assert relay_calls(relay.browser(), relay.code, **{"X-Bridge-Token": "guess"}) == [401] * 6
    assert not relay.hub._sessions[relay.code].pending_jobs


def test_code_alone_does_not_reveal_the_pc(relay: Relay) -> None:
    status = relay.browser().get(f"/api/cli-bridge/status/{relay.code}")
    assert status.json()["online"] is True and status.json()["paired"] is False
    assert "my-mac" not in status.text and "abcd" not in status.text


def test_browser_approved_on_the_pc_can_use_it(relay: Relay, approver: Approver) -> None:
    browser = relay.browser()
    res = relay.pair(browser)
    assert res.status_code == 200
    assert NUMBER in approver.prompts[0]
    headers = {"X-Bridge-Token": res.json()["bridge_token"]}
    status = browser.get(f"/api/cli-bridge/status/{relay.code}", headers=headers).json()
    assert status["paired"] is True and status["platform"] == "macOS"
    thread = relay.answer_one_job()
    assert browser.get(f"/api/toss/status?bridge_code={relay.code}", headers=headers).status_code == 200
    thread.join(timeout=10)


def test_browser_declined_on_the_pc_gets_no_token(relay: Relay, approver: Approver) -> None:
    approver.answer = False
    res = relay.pair(relay.browser())
    assert res.status_code == 403 and "bridge_token" not in res.text


def test_token_works_only_for_its_own_pc(relay: Relay, approver: Approver) -> None:
    token = relay.pair(relay.browser()).json()["bridge_token"]
    other = relay.pc.post("/api/cli-bridge/register", json={}).json()["pairing_code"]
    assert relay_calls(relay.browser(), other, **{"X-Bridge-Token": token}) == [401] * 6


def test_disconnecting_revokes_the_token(relay: Relay, approver: Approver) -> None:
    browser = relay.browser()
    headers = {"X-Bridge-Token": relay.pair(browser).json()["bridge_token"]}
    assert browser.post("/api/cli-bridge/unpair", json={"code": relay.code}, headers=headers).status_code == 200
    assert relay_calls(browser, relay.code, **headers) == [401] * 6


@pytest.mark.parametrize("number", ["", "12", "12345", "12\n4", "abcd", "\u0661\u0662\u0663\u0664"])
def test_confirm_number_is_four_plain_digits(relay: Relay, approver: Approver, number: str) -> None:
    body = {"code": relay.code, "confirm_number": number}
    assert relay.browser().post("/api/cli-bridge/pair", json=body).status_code == 422
    assert client_bridge.handle_bridge_action("pair", {"confirm_number": number})["ok"] is False
    assert approver.prompts == []


def test_silent_session_cannot_be_taken_over(relay: Relay) -> None:
    relay.hub._sessions[relay.code].last_seen -= 60
    taken = relay.browser().post("/api/cli-bridge/register", json={"preferred_code": relay.code}).json()
    assert taken["pairing_code"] != relay.code
    # The real bridge was only offline for a moment: its secret still works
    headers = {"X-Bridge-Secret": relay.secret}
    assert relay.pc.get(f"/api/cli-bridge/poll?code={relay.code}&timeout=0.05", headers=headers).status_code == 200


def test_bridge_keeps_its_code_after_a_server_restart(tmp_path: Path, relay: Relay) -> None:
    fresh = TestClient(create_app(db_path=tmp_path / "t2.db"))
    assert fresh.post("/api/cli-bridge/register", json={"preferred_code": relay.code}).json()["pairing_code"] == relay.code


# --- Request size and rate limits ---


def visitor_client(tmp_path: Path, **headers: str) -> TestClient:
    app = create_app(db_path=tmp_path / "t.db")
    return TestClient(app, base_url="http://lab.example.com", client=("10.0.0.1", 50000), headers=headers)


def test_oversized_body_is_refused(tmp_path: Path) -> None:
    client = visitor_client(tmp_path)
    assert client.post("/api/portfolios/parse", content=b"x" * 2_100_000).status_code == 413


def test_oversized_body_without_a_length_is_refused(tmp_path: Path) -> None:
    client = visitor_client(tmp_path)
    assert client.post("/api/portfolios/parse", content=(b"x" * 100_000 for _ in range(30))).status_code == 413


def test_registration_body_is_kept_small(tmp_path: Path) -> None:
    client = visitor_client(tmp_path)
    assert client.post("/api/cli-bridge/register", json={"hostname": "x" * 20_000}).status_code == 413


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/market/refresh", {"tickers": ["SPY"] * 201}),
        ("/api/backtest", {"allocations": [{"ticker": "SPY", "weight": 1}] * 201}),
        ("/api/holdings/price", [{"ticker": "SPY", "quantity": 1}] * 501),
        ("/api/ai/prompt", {"profile": {"notes": "x" * 10_001}}),
        ("/api/ai/prompt", {"profile": {}, "messages": [{"role": "user", "content": "x"}] * 201}),
        ("/api/backtest", {"allocations": [{"ticker": "S" * 41, "weight": 1}]}),
    ],
)
def test_oversized_lists_are_refused(tmp_path: Path, path: str, body: object) -> None:
    assert visitor_client(tmp_path).post(path, json=body).status_code == 422


def test_oversized_csv_is_refused(tmp_path: Path) -> None:
    rows = "ticker,quantity\n" + "SPY,1\n" * 501
    res = visitor_client(tmp_path).post("/api/holdings/upload-csv", files={"file": ("h.csv", rows)})
    assert res.status_code == 400


def hammer(client: TestClient, times: int, **headers: str) -> list[int]:
    body = {"profile": {}, "provider": "rule"}
    return [client.post("/api/ai/design", json=body, headers=headers).status_code for _ in range(times)]


@pytest.fixture
def fast_design(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    providers: list[str] = []

    def design(self: object, req: object) -> dict:
        providers.append(req.provider)
        return AIDesignResponse(provider_used="x", advisor_commentary="", proposals=[])

    monkeypatch.setattr("portfoliolab.ai_advisor.AIAdvisorService.design_portfolio", design)
    return providers


def test_one_visitor_is_rate_limited_without_affecting_others(tmp_path: Path, fast_design: list[str]) -> None:
    client = visitor_client(tmp_path)
    codes = hammer(client, 15, **{"CF-Connecting-IP": "198.51.100.1"})
    assert codes[0] == 200 and codes[-1] == 429
    assert hammer(client, 1, **{"CF-Connecting-IP": "198.51.100.2"}) == [200]


def test_forwarded_for_cannot_dodge_the_limit(tmp_path: Path, fast_design: list[str]) -> None:
    client = visitor_client(tmp_path)
    codes = [hammer(client, 1, **{"CF-Connecting-IP": "198.51.100.1", "X-Forwarded-For": f"192.0.2.{i}"})[0] for i in range(15)]
    assert codes[-1] == 429


def test_neighbouring_ipv6_addresses_share_a_limit(tmp_path: Path, fast_design: list[str]) -> None:
    client = visitor_client(tmp_path)
    codes = [hammer(client, 1, **{"CF-Connecting-IP": f"2001:db8:1:2::{i:x}"})[0] for i in range(15)]
    assert codes[-1] == 429


def test_limit_tells_when_to_retry(tmp_path: Path, fast_design: list[str]) -> None:
    client = visitor_client(tmp_path)
    hammer(client, 15)
    res = client.post("/api/ai/design", json={"profile": {}})
    assert res.status_code == 429 and int(res.headers["Retry-After"]) >= 1


def test_health_check_and_local_user_are_never_limited(tmp_path: Path, fast_design: list[str]) -> None:
    client = visitor_client(tmp_path)
    client.app.state.market.get_latest_usdkrw = lambda: 1400.0
    assert {client.get("/api/health").status_code for _ in range(400)} == {200}
    assert set(hammer(local_client(tmp_path), 30)) == {200}


def test_paid_ai_has_a_daily_cap_and_falls_back(tmp_path: Path, fast_design: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PORTFOLIOLAB_AI_DAILY_LIMIT", "2")
    client = visitor_client(tmp_path)
    for i in range(4):  # different visitors
        res = client.post("/api/ai/design", json={"profile": {}, "provider": "gemini"}, headers={"CF-Connecting-IP": f"198.51.100.{i}"})
        assert res.status_code == 200
    assert fast_design == ["gemini", "gemini", "rule", "rule"]
    assert "한도" in res.json()["advisor_commentary"]


def test_bridge_registrations_do_not_grow_without_bound() -> None:
    hub = CLIBridgeHub(max_sessions=3)
    live = [hub.register()["pairing_code"] for _ in range(3)]
    with pytest.raises(ConnectionError):
        hub.register()
    hub._sessions[live[0]].last_seen -= 60  # an abandoned one makes room
    hub.register()
    assert live[0] not in hub._sessions and len(hub._sessions) == 3


def test_deployed_server_ignores_forged_forwarded_for(tmp_path: Path) -> None:
    """uvicorn replaces the client address with X-Forwarded-For by default: run the real command from the Dockerfile."""
    dockerfile = (SRC_DIR.parent / "Dockerfile").read_text(encoding="utf-8")
    command = json.loads(dockerfile.split("CMD ", 1)[1])[2].removeprefix("exec ").split()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    args = [port if "PORT" in a else a for a in command[1:]]
    env = {**os.environ, "PYTHONPATH": str(SRC_DIR), "PORTFOLIOLAB_DB_PATH": str(tmp_path / "t.db")}
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", *map(str, args)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    try:
        codes = []
        deadline = time.monotonic() + 30
        while len(codes) < 35 and time.monotonic() < deadline:
            headers = {"Host": "lab.example.com", "X-Forwarded-For": f"192.0.2.{len(codes)}"}
            req = urllib.request.Request(f"http://127.0.0.1:{port}/api/cli-bridge/status/ABCDEFGHJK", headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=5) as resp:
                    codes.append(resp.status)
            except urllib.error.HTTPError as exc:
                codes.append(exc.code)
            except OSError:
                time.sleep(0.1)  # still starting
    finally:
        server.terminate()
        server.wait(timeout=10)
    assert codes[0] == 200 and codes[-1] == 429


# --- Security headers, CSV formulas, and what a PC reveals about itself ---


def test_page_cannot_run_foreign_scripts_or_be_framed(tmp_path: Path) -> None:
    res = visitor_client(tmp_path).get("/")
    policy = dict(part.strip().split(" ", 1) for part in res.headers["Content-Security-Policy"].split(";"))
    assert policy["default-src"] == "'none'"
    assert policy["script-src"] == "'self'"
    assert policy["connect-src"] == "'self' http://127.0.0.1:8766"
    assert policy["frame-ancestors"] == "'none'"
    assert policy["base-uri"] == "'none'"
    assert res.headers["X-Frame-Options"] == "DENY"


def test_every_response_has_the_basic_headers(tmp_path: Path) -> None:
    client = visitor_client(tmp_path)
    responses = [
        client.get("/"),
        client.get("/bridge.py"),
        client.get("/api/portfolios"),  # refused by the route
        client.get("/api/storage-mode", headers={"Origin": EVIL}),  # refused by the middleware
        client.post("/api/portfolios/parse", content=b"x" * 2_100_000),  # refused while being read
    ]
    assert [r.status_code for r in responses] == [200, 200, 403, 403, 413]
    for res in responses:
        assert res.headers["X-Content-Type-Options"] == "nosniff"
        assert res.headers["Referrer-Policy"] == "same-origin"
        assert "Content-Security-Policy" in res.headers


def test_personal_api_data_is_not_cached(tmp_path: Path) -> None:
    client = visitor_client(tmp_path)
    assert client.get("/api/storage-mode").headers["Cache-Control"] == "no-store"
    assert "Cache-Control" not in client.get("/").headers


def test_https_is_enforced_only_where_it_is_used(tmp_path: Path) -> None:
    client = visitor_client(tmp_path)
    assert "max-age=" in client.get("/", headers={"X-Forwarded-Proto": "https"}).headers["Strict-Transport-Security"]
    assert "Strict-Transport-Security" not in client.get("/").headers


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_generated_api_docs_are_off(tmp_path: Path, path: str) -> None:
    assert visitor_client(tmp_path).get(path).status_code == 404


@pytest.mark.parametrize("text", ["=1+1", "+1", "-1", "@SUM(A1)", "\t=1", " =1", "\r=1"])
def test_exported_csv_text_cannot_be_a_formula(tmp_path: Path, text: str) -> None:
    holding = {"ticker": "SPY", "name": text, "market": "US", "currency": "USD", "account_type": "GENERAL"}
    numbers = dict.fromkeys(
        ["current_qty", "price_native", "price_base", "current_value_base", "current_weight_pct", "target_weight_pct"]
        + ["target_value_base", "trade_amount_native", "trade_amount_base", "post_value_base", "post_weight_pct"],
        1.0,
    )
    action = {**holding, **numbers, "ticker": text, "drift_pct": -2.5, "delta_shares": -3, "action": "SELL"}
    totals = dict.fromkeys(
        ["fx_usdkrw", "current_holdings_value", "additional_cash", "total_portfolio_budget", "estimated_cash_remaining"], 1.0
    )
    body = {"base_currency": "KRW", "buy_only": False, **totals, "actions": [action]}
    res = visitor_client(tmp_path).post("/api/export/rebalance-csv", json=body)
    row = list(csv.reader(io.StringIO(res.content.decode("utf-8-sig"), newline="")))[1]
    assert row[0] == row[1] == "'" + text
    assert "-2.5" in row and "-3" in row  # numbers stay numbers


def test_health_tells_visitors_nothing_about_the_server(tmp_path: Path, toss: FakeToss) -> None:
    client = visitor_client(tmp_path)
    client.app.state.market.get_latest_usdkrw = lambda: 1400.0
    res = client.get("/api/health")
    assert res.json()["fx_usdkrw"] == 1400.0 and "gemini" in res.json()["ai_providers"]
    assert "toss" not in res.json()
    assert str(tmp_path) not in res.text and "/bin/" not in res.text


def assert_reveals_no_pc_details(text: str) -> None:
    assert socket.gethostname() not in text
    assert "/opt/secret" not in text
    assert str(Path.home()) not in text


@pytest.fixture
def pc_with_clis(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_bridge, "resolve_gemini_command", lambda: ["/opt/secret/gemini"])
    monkeypatch.setattr(client_bridge, "resolve_claude_command", lambda: None)
    monkeypatch.setenv("PORTFOLIOLAB_TOSS_CONFIG", str(Path.home() / ".portfoliolab" / "missing-in-tests.json"))


def test_local_bridge_reveals_no_pc_details(bridge_port: int, pc_with_clis: None) -> None:
    status, text = bridge_call(bridge_port, "/health")
    body = json.loads(text)
    assert status == 200 and body["ai_providers"]["gemini"]["available"] is True
    assert body["toss"]["config_path"] == "~/.portfoliolab/missing-in-tests.json"
    assert_reveals_no_pc_details(text)


def test_bridge_registers_without_pc_details(pc_with_clis: None, monkeypatch: pytest.MonkeyPatch) -> None:
    state = client_bridge.BridgeState("https://lab.example.com", set(), False)
    sent: list[dict] = []

    def fake_http(url: str, payload: dict | None = None, **_kw: object) -> tuple[int, dict]:
        sent.append(payload or {})
        state.stop_event.set()
        return 503, {}

    monkeypatch.setattr(client_bridge, "_http_json", fake_http)
    client_bridge.run_relay_loop(state)
    assert sent[0]["ai_providers"]["gemini"]["available"] is True
    assert_reveals_no_pc_details(json.dumps(sent[0], ensure_ascii=False))


def test_server_drops_pc_details_sent_by_older_bridges(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "t.db")
    client = TestClient(app)
    body = {"hostname": "my-mac", "ai_providers": {"gemini": {"available": True, "command": "/opt/secret/gemini"}}}
    code = client.post("/api/cli-bridge/register", json=body).json()["pairing_code"]
    status = client.get(f"/api/cli-bridge/status/{code}", headers={"X-Bridge-Token": app.state.bridge_hub.issue_token(code)})
    assert status.json()["ai_providers"]["gemini"]["available"] is True
    assert "my-mac" not in status.text and "/opt/secret" not in status.text
