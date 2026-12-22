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
# The code alone grants access to a visitor's PC, so it must not be guessable (32^10 = 2^50).
CODE_LENGTH = 10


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
    hostname: str
    ai_providers: dict[str, dict]
    toss: dict = field(default_factory=dict)
    created_at: float = field(default_factory=time.monotonic)
    last_seen: float = field(default_factory=time.monotonic)
    pending_jobs: deque[BridgeJob] = field(default_factory=deque)
    active_jobs: dict[str, BridgeJob] = field(default_factory=dict)
    waiters: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = field(default_factory=list)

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

    def __init__(self) -> None:
        self._sessions: dict[str, BridgeSession] = {}

    def _cleanup_expired(self) -> None:
        now = time.monotonic()
        expired = [code for code, s in self._sessions.items() if (now - s.last_seen) > SESSION_IDLE_TTL_SEC]
        for code in expired:
            sess = self._sessions.pop(code, None)
            if sess:
                for job in list(sess.active_jobs.values()) + list(sess.pending_jobs):
                    def _expire(j: BridgeJob = job) -> None:
                        if not j.future.done():
                            j.future.set_exception(RuntimeError("내 PC 브리지 세션이 만료되었습니다."))

                    try:
                        job.loop.call_soon_threadsafe(_expire)
                    except RuntimeError:
                        pass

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
        hostname: str = "",
        ai_providers: dict[str, dict] | None = None,
        toss: dict | None = None,
        preferred_code: str = "",
    ) -> dict[str, str]:
        self._cleanup_expired()
        pref = self._normalize_code(preferred_code)
        now = time.monotonic()
        if len(pref) >= CODE_LENGTH:
            existing = self._sessions.get(pref)
            # Reuse preferred code only if unoccupied or offline (e.g. after server restart or bridge reconnect)
            if existing is None or not existing.is_online(now):
                code = pref
            else:
                code = self._generate_code()
        else:
            code = self._generate_code()

        secret = secrets.token_urlsafe(24)
        self._sessions[code] = BridgeSession(
            code=code,
            secret=secret,
            platform=platform or "Local PC",
            hostname=hostname or "",
            ai_providers=ai_providers or {},
            toss=toss or {},
        )
        return {"pairing_code": code, "bridge_secret": secret}

    def get_status(self, code: str) -> dict:
        self._cleanup_expired()
        norm = self._normalize_code(code)
        sess = self._sessions.get(norm)
        if not sess:
            return {
                "found": False,
                "online": False,
                "code": norm,
                "platform": "",
                "hostname": "",
                "ai_providers": {},
                "toss": {},
            }
        now = time.monotonic()
        return {
            "found": True,
            "online": sess.is_online(now),
            "code": sess.code,
            "platform": sess.platform,
            "hostname": sess.hostname,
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
