"""Request size and rate limits that keep one visitor from exhausting a small public server."""

from __future__ import annotations

import ipaddress
import math
import time

from fastapi import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

WINDOW_SEC = 60.0
_MAX_TRACKED = 20_000

# (path prefix, group, requests per minute); the first match wins
_RATE_RULES = (
    ("/api/ai/design", "ai", 10),
    ("/api/cli-bridge/pair", "pair", 5),
    ("/api/cli-bridge/register", "register", 20),
    ("/api/cli-bridge/status", "bridge-status", 30),
    ("/api/backtest", "compute", 60),
    ("/api/optimize", "compute", 60),
    ("/api/simulate", "compute", 60),
    ("/api/rebalance", "compute", 60),
    ("/api/market/refresh", "compute", 60),
    ("/api/holdings/price", "compute", 60),
    ("/api/", "other", 300),
)

_DEFAULT_BODY_LIMIT = 2_000_000
_BODY_LIMITS = (
    ("/api/cli-bridge/register", 16_000),
    ("/api/cli-bridge/pair", 1_000),
    ("/api/cli-bridge/unpair", 1_000),
    ("/api/export/", 8_000_000),  # carries whole backtest and simulation results
)


def visitor_key(request: Request) -> str:
    """The visitor's IP address, or their /64 network for IPv6, where one visitor holds many addresses."""
    peer = request.client.host if request.client else ""
    raw = peer
    try:
        # Behind a proxy the peer is the proxy. X-Forwarded-For is no use: the visitor can put anything in it.
        if ipaddress.ip_address(peer).is_private:
            raw = request.headers.get("cf-connecting-ip") or peer
        address = ipaddress.ip_address(raw.strip())
    except ValueError:
        return peer
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped:
            return str(address.ipv4_mapped)
        return str(ipaddress.ip_network((address, 64), strict=False))
    return str(address)


class RateLimiter:
    """Fixed-window counters held in memory (the deployed server is a single process)."""

    def __init__(self) -> None:
        self._windows: dict[tuple[str, str], tuple[float, int]] = {}

    def hit(self, group: str, key: str, limit: int, window_sec: float) -> int:
        """Count one use. Returns 0 when allowed, else the seconds to wait."""
        now = time.monotonic()
        if len(self._windows) >= _MAX_TRACKED:
            self._windows = {k: w for k, w in self._windows.items() if w[0] > now}
        ends_at, used = self._windows.get((group, key), (0.0, 0))
        if ends_at <= now:
            ends_at, used = now + window_sec, 0
        if used >= limit:
            return max(1, math.ceil(ends_at - now))
        self._windows[(group, key)] = (ends_at, used + 1)
        return 0

    def check_request(self, request: Request) -> int:
        path = request.url.path
        if path == "/api/health":  # the host restarts the service when this fails
            return 0
        for prefix, group, limit in _RATE_RULES:
            if path.startswith(prefix):
                return self.hit(group, visitor_key(request), limit, WINDOW_SEC)
        return 0


class BodyLimitMiddleware:
    """Refuse oversized API bodies while they arrive, whether or not they declare their length."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            await self.app(scope, receive, send)
            return

        limit = next((size for prefix, size in _BODY_LIMITS if scope["path"].startswith(prefix)), _DEFAULT_BODY_LIMIT)
        declared = dict(scope["headers"]).get(b"content-length", b"")
        too_large = declared.isdigit() and int(declared) > limit
        messages: list[Message] = []
        received = 0
        while not too_large:
            message = await receive()
            messages.append(message)
            received += len(message.get("body", b""))
            too_large = received > limit
            if message["type"] != "http.request" or not message.get("more_body", False):
                break
        if too_large:
            await JSONResponse({"detail": "요청 데이터가 너무 큽니다."}, status_code=413)(scope, receive, send)
            return

        async def replay() -> Message:
            return messages.pop(0) if messages else await receive()

        await self.app(scope, replay, send)
