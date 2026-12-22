from __future__ import annotations

import asyncio
import hmac
import secrets
import time
from collections import deque
from dataclasses import dataclass, field

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
SESSION_IDLE_TTL_SEC = 7200.0
ACTIVE_HEARTBEAT_WINDOW_SEC = 45.0
# The code lets a browser ask for access to a visitor's PC, so it must not be guessable (32^10 = 2^50).
CODE_LENGTH = 10
MAX_SESSIONS = 500
MAX_BROWSERS_PER_PC = 5


@dataclass
class BridgeJob:
    job_id: str
    provider: str
    prompt: str
    gemini_model: str
    claude_model: str
    loop: asyncio.AbstractEventLoop
    future: asyncio.Future[dict]
    action: str = "ai_cli"
    payload: dict = field(default_factory=dict)


@dataclass
class BridgeSession:
    code: str
    secret: str
    platform: str
    ai_providers: dict[str, dict]
    toss: dict = field(default_factory=dict)
    created_at: float = field(default_factory=time.monotonic)
    last_seen: float = field(default_factory=time.monotonic)
    pending_jobs: deque[BridgeJob] = field(default_factory=deque)
    active_jobs: dict[str, BridgeJob] = field(default_factory=dict)
    waiters: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = field(default_factory=list)
    # Browsers approved on the PC; approving one too many drops the oldest
    tokens: deque[str] = field(default_factory=lambda: deque(maxlen=MAX_BROWSERS_PER_PC))

    def is_online(self, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else now
        return (ts - self.last_seen) <= ACTIVE_HEARTBEAT_WINDOW_SEC

    def notify_waiters(self) -> None:
        for loop, ev in list(self.waiters):
            try:
                loop.call_soon_threadsafe(ev.set)
            except RuntimeError:
                pass


class CLIBridgeHub:
    """In-memory pairing & long-poll relay between deployed web server and visitor PC CLI bridges."""

    def __init__(self, max_sessions: int = MAX_SESSIONS) -> None:
        self._sessions: dict[str, BridgeSession] = {}
        self._max_sessions = max_sessions

    def _cleanup_expired(self) -> None:
        now = time.monotonic()
        expired = [code for code, s in self._sessions.items() if (now - s.last_seen) > SESSION_IDLE_TTL_SEC]
        for code in expired:
            self._drop(code)

    def _drop(self, code: str) -> None:
        sess = self._sessions.pop(code, None)
        if sess is None:
            return
        for job in list(sess.active_jobs.values()) + list(sess.pending_jobs):

            def _expire(j: BridgeJob = job) -> None:
                if not j.future.done():
                    j.future.set_exception(ConnectionError("내 PC 브리지 세션이 만료되었습니다."))

            try:
                job.loop.call_soon_threadsafe(_expire)
            except RuntimeError:
                pass

    def _make_room(self) -> None:
        if len(self._sessions) < self._max_sessions:
            return
        oldest = min(self._sessions.values(), key=lambda s: s.last_seen)
        if oldest.is_online():
            raise ConnectionError("서버에 연결된 PC가 너무 많습니다. 잠시 후 다시 시도해 주세요.")
        self._drop(oldest.code)

    @staticmethod
    def _normalize_code(raw: str) -> str:
        cleaned = "".join(ch for ch in raw.strip().upper() if ch.isalnum())
        return cleaned[:12]

    def _generate_code(self) -> str:
        while True:
            candidate = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
            if candidate not in self._sessions:
                return candidate

    def register(
        self,
        platform: str = "Local PC",
        ai_providers: dict[str, dict] | None = None,
        toss: dict | None = None,
        preferred_code: str = "",
    ) -> dict[str, str]:
        self._cleanup_expired()
        self._make_room()
        pref = self._normalize_code(preferred_code)
        # A known code is never handed over, not even while its PC is silent: that PC still holds the secret
        # and simply resumes polling. Only a restarted server has no session for it.
        code = pref if len(pref) >= CODE_LENGTH and pref not in self._sessions else self._generate_code()

        secret = secrets.token_urlsafe(24)
        self._sessions[code] = BridgeSession(
            code=code,
            secret=secret,
            platform=platform or "Local PC",
            # Older bridges also send the paths of their CLIs
            ai_providers={k: {"available": bool(v.get("available"))} for k, v in (ai_providers or {}).items()},
            toss=toss or {},
        )
        return {"pairing_code": code, "bridge_secret": secret}

    def issue_token(self, code: str) -> str:
        """Give a browser access to this PC. Call only after the person at the PC approved it."""
        token = secrets.token_urlsafe(32)
        self._sessions[self._normalize_code(code)].tokens.append(token)
        return token

    def _token_session(self, code: str, token: str) -> BridgeSession | None:
        sess = self._sessions.get(self._normalize_code(code))
        if sess is None or not any(hmac.compare_digest(t.encode(), token.encode()) for t in sess.tokens):
            return None
        return sess

    def is_paired(self, code: str, token: str) -> bool:
        return self._token_session(code, token) is not None

    def revoke_token(self, code: str, token: str) -> None:
        sess = self._token_session(code, token)
        if sess is not None:
            sess.tokens.remove(token)

    async def pair(self, code: str, confirm_number: str, timeout: float) -> str:
        """Ask the person at the PC to let a browser in; returns that browser's token."""
        res = await self.dispatch_job(code=code, action="pair", payload={"confirm_number": confirm_number}, timeout=timeout)
        data = res.get("data")
        # An outdated bridge does not know this action and may still answer "ok"
        if not isinstance(data, dict) or data.get("approved") is not True:
            raise PermissionError(str(res.get("error") or "내 PC에서 승인되지 않았습니다. 브리지를 최신 명령어로 다시 실행한 뒤 시도해 주세요."))
        return self.issue_token(code)

    def get_status(self, code: str, token: str = "") -> dict:
        self._cleanup_expired()
        norm = self._normalize_code(code)
        sess = self._sessions.get(norm)
        now = time.monotonic()
        if sess is None or not self.is_paired(norm, token):
            return {"found": sess is not None, "online": sess is not None and sess.is_online(now), "paired": False, "code": norm}
        return {
            "found": True,
            "online": sess.is_online(now),
            "paired": True,
            "code": sess.code,
            "platform": sess.platform,
            "ai_providers": sess.ai_providers,
            "toss": sess.toss,
            "last_seen_sec": round(max(0.0, now - sess.last_seen), 1),
        }

    def update_toss_status(self, code: str, toss: dict) -> None:
        norm = self._normalize_code(code)
        sess = self._sessions.get(norm)
        if sess is not None and isinstance(toss, dict):
            sess.toss = {k: v for k, v in toss.items() if k != "ok"}

    def _authenticate(self, code: str, secret: str) -> BridgeSession | None:
        norm = self._normalize_code(code)
        sess = self._sessions.get(norm)
        if not sess or not secret:
            return None
        if not hmac.compare_digest(sess.secret, secret):
            return None
        return sess

    async def poll_job(self, code: str, secret: str, timeout: float = 25.0) -> dict | None:
        sess = self._authenticate(code, secret)
        if sess is None:
            raise PermissionError("유효하지 않은 브리지 세션입니다.")

        sess.last_seen = time.monotonic()
        if not sess.pending_jobs:
            loop = asyncio.get_running_loop()
            ev = asyncio.Event()
            waiter = (loop, ev)
            sess.waiters.append(waiter)
            try:
                if not sess.pending_jobs:
                    await asyncio.wait_for(ev.wait(), timeout=timeout)
            except TimeoutError:
                sess.last_seen = time.monotonic()
                return None
            finally:
                try:
                    sess.waiters.remove(waiter)
                except ValueError:
                    pass

        sess.last_seen = time.monotonic()
        if not sess.pending_jobs:
            return None

        job = sess.pending_jobs.popleft()
        sess.active_jobs[job.job_id] = job
        return {
            "job_id": job.job_id,
            "action": job.action,
            "payload": job.payload,
            "provider": job.provider,
            "prompt": job.prompt,
            "gemini_model": job.gemini_model,
            "claude_model": job.claude_model,
        }

    def submit_result(self, code: str, secret: str, job_id: str, result: dict) -> bool:
        sess = self._authenticate(code, secret)
        if sess is None:
            raise PermissionError("유효하지 않은 브리지 세션입니다.")

        sess.last_seen = time.monotonic()
        job = sess.active_jobs.pop(job_id, None)
        if job is None:
            return False

        def _resolve() -> None:
            if not job.future.done():
                job.future.set_result(result)

        try:
            job.loop.call_soon_threadsafe(_resolve)
        except RuntimeError:
            return False
        return True

    async def dispatch_job(
        self,
        code: str,
        provider: str = "auto",
        prompt: str = "",
        gemini_model: str = "gemini-3-flash",
        claude_model: str = "sonnet",
        timeout: float = 80.0,
        action: str = "ai_cli",
        payload: dict | None = None,
    ) -> dict:
        self._cleanup_expired()
        norm = self._normalize_code(code)
        sess = self._sessions.get(norm)
        if not sess:
            raise LookupError(f"페어링 코드 '{norm}' 세션을 찾을 수 없습니다. 내 PC에서 브리지 스크립트가 실행 중인지 확인해 주세요.")
        if not sess.is_online():
            raise ConnectionError(f"페어링된 내 PC 브리지('{norm}') 응답이 끊어졌습니다. 터미널에서 브리지를 다시 실행해 주세요.")

        loop = asyncio.get_running_loop()
        job_id = secrets.token_hex(8)
        future: asyncio.Future[dict] = loop.create_future()
        job = BridgeJob(
            job_id=job_id,
            provider=provider,
            prompt=prompt,
            gemini_model=gemini_model,
            claude_model=claude_model,
            loop=loop,
            future=future,
            action=action,
            payload=payload or {},
        )
        sess.pending_jobs.append(job)
        sess.notify_waiters()

        try:
            return await asyncio.wait_for(future, timeout=timeout)
        except TimeoutError as exc:
            sess.active_jobs.pop(job_id, None)
            try:
                sess.pending_jobs.remove(job)
            except ValueError:
                pass
            raise TimeoutError(f"내 PC 응답 시간이 초과되었습니다 ({timeout:.0f}초).") from exc
