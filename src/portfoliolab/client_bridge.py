#!/usr/bin/env python3
"""PortfolioLab Local PC CLI Bridge (Zero-dependency Python 3.9+ standard library script).

Allows a remote deployed PortfolioLab web server (Hugging Face Spaces, Render, etc.)
to generate portfolios using the visitor's own local `gemini` or `claude` CLI:
  1) Localhost HTTP bridge (`http://127.0.0.1:8766`) with CORS + Private Network Access headers
     for automatic zero-code detection on the same PC.
  2) Outbound HTTPS long-poll pairing relay to the deployed server (`--server https://...`)
     so Safari, Hugging Face Spaces iframes, and strict browsers work seamlessly via a 6-char code.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DEFAULT_SERVER_URL = "__PORTFOLIOLAB_SERVER_URL__"
DEFAULT_LOCAL_PORT = 8766


def find_node_binary() -> str | None:
    direct = shutil.which("node")
    if direct and os.access(direct, os.X_OK):
        return direct

    home = Path.home()
    nvm_dir = home / ".nvm" / "versions" / "node"
    if nvm_dir.exists():
        for candidate in sorted(nvm_dir.glob("*/bin/node"), reverse=True):
            if os.access(candidate, os.X_OK):
                return str(candidate)

    fnm_dir = home / ".local" / "share" / "fnm" / "node-versions"
    if fnm_dir.exists():
        for candidate in sorted(fnm_dir.glob("*/installation/bin/node"), reverse=True):
            if os.access(candidate, os.X_OK):
                return str(candidate)

    fallbacks = [
        str(home / ".volta" / "bin" / "node"),
        "/opt/homebrew/bin/node",
        "/usr/local/bin/node",
    ]
    if os.name == "nt":
        prog = os.environ.get("ProgramFiles", r"C:\Program Files")
        fallbacks.append(str(Path(prog) / "nodejs" / "node.exe"))

    for fb in fallbacks:
        if os.access(fb, os.X_OK):
            return fb
    return None


def _wrap_command_for_platform(exe_path: str) -> list[str] | None:
    if not exe_path or not Path(exe_path).exists():
        return None

    if os.name == "nt":
        if exe_path.lower().endswith((".cmd", ".bat")):
            return ["cmd.exe", "/d", "/c", exe_path]
        return [exe_path]

    # On POSIX, repair broken hardcoded node shebangs (e.g. Homebrew -> nvm migration)
    try:
        with open(exe_path, encoding="utf-8", errors="ignore") as f:
            first_line = f.readline()
        if first_line.startswith("#!") and "node" in first_line:
            interp = first_line[2:].strip().split()[0]
            if interp != "/usr/bin/env" and not Path(interp).exists():
                node_bin = find_node_binary()
                if node_bin:
                    return [node_bin, exe_path]
                return None
    except Exception:
        pass

    return [exe_path]


def resolve_gemini_command() -> list[str] | None:
    found = shutil.which("gemini")
    candidates: list[str] = [found] if found else []
    home = Path.home()
    if os.name == "nt":
        appdata = os.environ.get("APPDATA", "")
        if appdata:
            candidates.append(str(Path(appdata) / "npm" / "gemini.cmd"))
        candidates.append(str(home / ".volta" / "bin" / "gemini.exe"))
    else:
        nvm_dir = home / ".nvm" / "versions" / "node"
        if nvm_dir.exists():
            candidates.extend(str(p) for p in sorted(nvm_dir.glob("*/bin/gemini"), reverse=True))
        candidates.extend(
            [
                str(home / ".volta" / "bin" / "gemini"),
                str(home / ".npm-global" / "bin" / "gemini"),
                str(home / ".local" / "bin" / "gemini"),
                "/opt/homebrew/bin/gemini",
                "/usr/local/bin/gemini",
            ]
        )

    for cand in candidates:
        wrapped = _wrap_command_for_platform(cand)
        if wrapped:
            return wrapped
    return None


def resolve_claude_command() -> list[str] | None:
    found = shutil.which("claude")
    candidates: list[str] = [found] if found else []
    home = Path.home()
    if os.name == "nt":
        appdata = os.environ.get("APPDATA", "")
        localappdata = os.environ.get("LOCALAPPDATA", "")
        if appdata:
            candidates.append(str(Path(appdata) / "npm" / "claude.cmd"))
        candidates.append(str(home / ".local" / "bin" / "claude.exe"))
        if localappdata:
            candidates.append(str(Path(localappdata) / "Programs" / "claude" / "claude.exe"))
    else:
        nvm_dir = home / ".nvm" / "versions" / "node"
        if nvm_dir.exists():
            candidates.extend(str(p) for p in sorted(nvm_dir.glob("*/bin/claude"), reverse=True))
        candidates.extend(
            [
                str(home / ".local" / "bin" / "claude"),
                str(home / ".volta" / "bin" / "claude"),
                str(home / ".npm-global" / "bin" / "claude"),
                "/opt/homebrew/bin/claude",
                "/usr/local/bin/claude",
            ]
        )

    for cand in candidates:
        wrapped = _wrap_command_for_platform(cand)
        if wrapped:
            return wrapped
    return None


def detect_local_clis() -> dict:
    gem_cmd = resolve_gemini_command()
    cld_cmd = resolve_claude_command()
    sys_name = platform.system()
    friendly_os = "macOS" if sys_name == "Darwin" else ("Windows" if sys_name == "Windows" else sys_name or "Local PC")
    return {
        "platform": friendly_os,
        "hostname": socket.gethostname(),
        "ai_providers": {
            "gemini": {
                "available": gem_cmd is not None,
                "command": " ".join(gem_cmd) if gem_cmd else "",
            },
            "claude": {
                "available": cld_cmd is not None,
                "command": " ".join(cld_cmd) if cld_cmd else "",
            },
        },
    }


def _run_gemini(prompt: str, model: str, timeout_sec: int) -> tuple[str | None, str]:
    base_cmd = resolve_gemini_command()
    if not base_cmd:
        return None, "이 PC에서 Gemini CLI(gemini)를 찾을 수 없습니다."

    env = os.environ.copy()
    if len(base_cmd) == 2 and os.name != "nt":
        node_dir = str(Path(base_cmd[0]).parent)
        env["PATH"] = f"{node_dir}{os.pathsep}{env.get('PATH', '')}"

    attempts: list[list[str]] = []
    if model:
        attempts.append(base_cmd + ["-m", model, "-p", "", "-o", "text", "-e", "none"])
    attempts.append(base_cmd + ["-p", "", "-o", "text", "-e", "none"])

    last_err = ""
    for cmd in attempts:
        try:
            proc = subprocess.run(
                cmd,
                input=prompt,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_sec,
                env=env,
                cwd=str(Path.home()),
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout, ""
            last_err = (proc.stderr or proc.stdout or f"종료 코드 {proc.returncode}").strip()[:300]
        except subprocess.TimeoutExpired:
            last_err = f"Gemini CLI 응답 시간이 초과되었습니다 ({timeout_sec}초)."
        except Exception as exc:
            last_err = str(exc)
    return None, f"Gemini CLI 실행 실패: {last_err}"


def _run_claude(prompt: str, model: str, timeout_sec: int) -> tuple[str | None, str]:
    base_cmd = resolve_claude_command()
    if not base_cmd:
        return None, "이 PC에서 Claude CLI(claude)를 찾을 수 없습니다."

    env = os.environ.copy()
    env.pop("CLAUDECODE", None)
    env.pop("CLAUDE_CODE_ENTRYPOINT", None)
    if len(base_cmd) == 2 and os.name != "nt":
        node_dir = str(Path(base_cmd[0]).parent)
        env["PATH"] = f"{node_dir}{os.pathsep}{env.get('PATH', '')}"

    common_args = ["-p", "--no-session-persistence", "--tools", "", "--output-format", "text"]
    attempts: list[list[str]] = []
    if model:
        attempts.append(base_cmd + ["--model", model] + common_args)
    attempts.append(base_cmd + common_args)

    last_err = ""
    for cmd in attempts:
        try:
            proc = subprocess.run(
                cmd,
                input=prompt,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_sec,
                env=env,
                cwd=str(Path.home()),
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout, ""
            last_err = (proc.stderr or proc.stdout or f"종료 코드 {proc.returncode}").strip()[:300]
        except subprocess.TimeoutExpired:
            last_err = f"Claude CLI 응답 시간이 초과되었습니다 ({timeout_sec}초)."
        except Exception as exc:
            last_err = str(exc)
    return None, f"Claude CLI 실행 실패: {last_err}"


def invoke_local_cli(
    provider: str,
    prompt: str,
    gemini_model: str = "gemini-3-flash",
    claude_model: str = "sonnet",
    timeout_sec: int = 70,
) -> dict:
    if not prompt or not prompt.strip():
        return {"ok": False, "error": "프롬프트가 비어 있습니다."}

    if provider == "gemini":
        order = ["gemini"]
    elif provider == "claude":
        order = ["claude"]
    else:
        order = ["gemini", "claude"]

    errors: list[str] = []
    for target in order:
        if target == "gemini":
            out, err = _run_gemini(prompt, gemini_model, timeout_sec)
            if out:
                return {
                    "ok": True,
                    "provider_used": f"내 PC Gemini CLI ({gemini_model or 'default'})",
                    "raw_output": out,
                }
            if err:
                errors.append(err)
        elif target == "claude":
            out, err = _run_claude(prompt, claude_model, timeout_sec)
            if out:
                return {
                    "ok": True,
                    "provider_used": f"내 PC Claude CLI ({claude_model or 'default'})",
                    "raw_output": out,
                }
            if err:
                errors.append(err)

    return {
        "ok": False,
        "error": " / ".join(errors) if errors else "사용 가능한 로컬 AI CLI(gemini 또는 claude)가 없습니다.",
    }


def _normalize_origin(url: str) -> str:
    if not url or url.startswith("__PORTFOLIOLAB_"):
        return ""
    parsed = urllib.parse.urlsplit(url.strip())
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}".rstrip("/")


class BridgeState:
    def __init__(self, server_url: str, allowed_origins: set[str], allow_any_origin: bool) -> None:
        self.server_url = server_url.rstrip("/") if server_url else ""
        self.allowed_origins = {o for o in allowed_origins if o}
        self.allow_any_origin = allow_any_origin
        self.pairing_code: str = ""
        self.relay_connected: bool = False
        self.stop_event = threading.Event()

    def is_origin_allowed(self, origin: str | None) -> bool:
        if not origin:
            return True
        if self.allow_any_origin:
            return True
        norm = _normalize_origin(origin)
        if not norm:
            return False
        parsed = urllib.parse.urlsplit(norm)
        host = (parsed.hostname or "").lower()
        if host in ("127.0.0.1", "localhost", "::1"):
            return True
        if norm in self.allowed_origins:
            return True
        # Allow Hugging Face Spaces wrapper origin when paired to an *.hf.space app
        if any(o.endswith(".hf.space") for o in self.allowed_origins) and host == "huggingface.co":
            return True
        return False


def make_http_handler(state: BridgeState) -> type[BaseHTTPRequestHandler]:
    class LocalBridgeHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            return

        def _send_cors_headers(self) -> bool:
            origin = self.headers.get("Origin")
            if origin and not state.is_origin_allowed(origin):
                return False
            self.send_header("Access-Control-Allow-Origin", origin or "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Vary", "Origin")
            return True

        def _write_json(self, status: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self._send_cors_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self) -> None:
            origin = self.headers.get("Origin")
            if origin and not state.is_origin_allowed(origin):
                self.send_response(403)
                self.end_headers()
                return
            self.send_response(204)
            self._send_cors_headers()
            self.end_headers()

        def do_GET(self) -> None:
            origin = self.headers.get("Origin")
            if origin and not state.is_origin_allowed(origin):
                self._write_json(403, {"ok": False, "error": "허용되지 않은 Origin입니다."})
                return

            if self.path.startswith("/health"):
                info = detect_local_clis()
                self._write_json(
                    200,
                    {
                        "status": "ok",
                        "mode": "localhost",
                        "pairing_code": state.pairing_code,
                        "relay_connected": state.relay_connected,
                        "server_url": state.server_url,
                        **info,
                    },
                )
                return

            self._write_json(404, {"ok": False, "error": "Not found"})

        def do_POST(self) -> None:
            origin = self.headers.get("Origin")
            if origin and not state.is_origin_allowed(origin):
                self._write_json(403, {"ok": False, "error": "허용되지 않은 Origin입니다."})
                return

            if not self.path.startswith("/invoke"):
                self._write_json(404, {"ok": False, "error": "Not found"})
                return

            try:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(min(length, 2_000_000))
                data = json.loads(raw.decode("utf-8"))
            except Exception:
                self._write_json(400, {"ok": False, "error": "잘못된 JSON 요청입니다."})
                return

            provider = str(data.get("provider", "auto"))
            prompt = str(data.get("prompt", ""))
            gemini_model = str(data.get("gemini_model", "gemini-3-flash"))
            claude_model = str(data.get("claude_model", "sonnet"))

            print(f"⚡ [로컬 직접 호출] AI CLI 실행 중... (provider={provider})", flush=True)
            result = invoke_local_cli(
                provider=provider,
                prompt=prompt,
                gemini_model=gemini_model,
                claude_model=claude_model,
            )
            if result.get("ok"):
                print(f"✅ [완료] {result.get('provider_used')}", flush=True)
                self._write_json(200, result)
            else:
                print(f"⚠️ [실패] {result.get('error')}", flush=True)
                self._write_json(502, result)

    return LocalBridgeHandler


def _http_json(
    url: str,
    method: str = "GET",
    payload: dict | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 35.0,
) -> tuple[int, dict]:
    req_headers = {"Accept": "application/json", **(headers or {})}
    body: bytes | None = None
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req_headers["Content-Type"] = "application/json; charset=utf-8"

    req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as exc:
        try:
            err_raw = exc.read().decode("utf-8", errors="ignore")
            parsed = json.loads(err_raw) if err_raw.strip() else {}
        except Exception:
            parsed = {"detail": str(exc)}
        return exc.code, parsed


def run_relay_loop(state: BridgeState, preferred_code: str = "") -> None:
    if not state.server_url:
        return

    bridge_secret = ""
    current_code = preferred_code.strip().upper()

    while not state.stop_event.is_set():
        if not bridge_secret:
            try:
                reg_payload = {
                    **detect_local_clis(),
                    "preferred_code": current_code,
                }
                status, data = _http_json(
                    f"{state.server_url}/api/cli-bridge/register",
                    method="POST",
                    payload=reg_payload,
                    timeout=15.0,
                )
                if status == 200 and data.get("pairing_code") and data.get("bridge_secret"):
                    current_code = str(data["pairing_code"])
                    bridge_secret = str(data["bridge_secret"])
                    state.pairing_code = current_code
                    state.relay_connected = True
                    pair_link = f"{state.server_url}/?bridge={current_code}"
                    print(f"🔗 서버 페어링 준비 완료! 연결 코드: {current_code}", flush=True)
                    print(f"   원클릭 연결 주소: {pair_link}", flush=True)
                else:
                    state.relay_connected = False
                    print(f"⚠️ 서버 페어링 등록 대기 중 (HTTP {status})... 5초 후 재시도", flush=True)
                    state.stop_event.wait(5.0)
                    continue
            except Exception as exc:
                state.relay_connected = False
                print(f"⚠️ 서버({state.server_url}) 연결 실패: {exc} — 5초 후 재시도", flush=True)
                state.stop_event.wait(5.0)
                continue

        # Long-poll for incoming CLI generation job
        try:
            poll_url = f"{state.server_url}/api/cli-bridge/poll?code={urllib.parse.quote(current_code)}"
            status, job_resp = _http_json(
                poll_url,
                method="GET",
                headers={"X-Bridge-Secret": bridge_secret},
                timeout=35.0,
            )
            if status in (401, 404):
                # Server restarted or session expired -> re-register preserving current_code
                bridge_secret = ""
                state.relay_connected = False
                continue
            if status != 200:
                state.stop_event.wait(2.0)
                continue

            state.relay_connected = True
            job = job_resp.get("job")
            if not job:
                continue

            job_id = str(job.get("job_id", ""))
            provider = str(job.get("provider", "auto"))
            prompt = str(job.get("prompt", ""))
            gemini_model = str(job.get("gemini_model", "gemini-3-flash"))
            claude_model = str(job.get("claude_model", "sonnet"))

            def _handle_job(
                jid: str,
                prov: str,
                prm: str,
                g_mod: str,
                c_mod: str,
                code_snap: str,
                sec_snap: str,
            ) -> None:
                print(f"⚡ [원격 웹 요청] 내 PC CLI 설계 실행 중... (provider={prov})", flush=True)
                res = invoke_local_cli(
                    provider=prov,
                    prompt=prm,
                    gemini_model=g_mod,
                    claude_model=c_mod,
                )
                if res.get("ok"):
                    print(f"✅ [완료] {res.get('provider_used')}", flush=True)
                else:
                    print(f"⚠️ [실패] {res.get('error')}", flush=True)
                try:
                    _http_json(
                        f"{state.server_url}/api/cli-bridge/result",
                        method="POST",
                        headers={"X-Bridge-Secret": sec_snap},
                        payload={
                            "code": code_snap,
                            "job_id": jid,
                            "ok": bool(res.get("ok")),
                            "provider_used": str(res.get("provider_used", "")),
                            "raw_output": str(res.get("raw_output", "")),
                            "error": str(res.get("error", "")),
                        },
                        timeout=20.0,
                    )
                except Exception as post_exc:
                    print(f"⚠️ 결과 전송 실패: {post_exc}", flush=True)

            threading.Thread(
                target=_handle_job,
                args=(job_id, provider, prompt, gemini_model, claude_model, current_code, bridge_secret),
                daemon=True,
            ).start()
        except TimeoutError:
            continue
        except urllib.error.URLError as exc:
            if isinstance(getattr(exc, "reason", None), (TimeoutError, socket.timeout)):
                continue
            state.relay_connected = False
            state.stop_event.wait(3.0)
        except Exception:
            state.stop_event.wait(3.0)


def run_bridge_cli(argv: list[str] | None = None) -> None:
    default_srv = "" if DEFAULT_SERVER_URL.startswith("__PORTFOLIOLAB_") else DEFAULT_SERVER_URL
    parser = argparse.ArgumentParser(
        description="PortfolioLab 내 PC CLI 브리지 — 배포된 웹과 로컬 Gemini/Claude CLI를 연결합니다."
    )
    parser.add_argument(
        "--server",
        default=os.environ.get("PORTFOLIOLAB_SERVER", default_srv),
        help="배포된 PortfolioLab 서버 URL (예: https://portfoliolab.onrender.com)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("PORTFOLIOLAB_BRIDGE_PORT", str(DEFAULT_LOCAL_PORT))),
        help=f"로컬 브라우저 자동 감지용 포트 (기본값: {DEFAULT_LOCAL_PORT})",
    )
    parser.add_argument("--code", default="", help="재사용할 6자리 페어링 코드 (선택)")
    parser.add_argument("--no-relay", action="store_true", help="서버 페어링 없이 127.0.0.1 로컬 포트만 열기")
    parser.add_argument(
        "--allow-origin",
        action="append",
        default=[],
        help="추가 허용할 웹 Origin (기본적으로 --server 및 localhost 허용)",
    )
    parser.add_argument(
        "--allow-any-origin",
        action="store_true",
        help="모든 HTTPS 웹 Origin에서의 로컬 브리지 호출 허용",
    )
    args = parser.parse_args(argv)

    server_origin = _normalize_origin(args.server)
    allowed_origins = {_normalize_origin(o) for o in args.allow_origin if _normalize_origin(o)}
    if server_origin:
        allowed_origins.add(server_origin)

    # If run standalone without --server, allow HTTPS origins so downloaded bridge.py still works
    allow_any = args.allow_any_origin or (not server_origin and not allowed_origins)
    state = BridgeState(
        server_url=server_origin if not args.no_relay else "",
        allowed_origins=allowed_origins,
        allow_any_origin=allow_any,
    )

    info = detect_local_clis()
    gem = info["ai_providers"]["gemini"]
    cld = info["ai_providers"]["claude"]

    print("=" * 64, flush=True)
    print("🖥️  PortfolioLab 내 PC CLI 브리지 시작", flush=True)
    print("-" * 64, flush=True)
    print(f"• 실행 환경 : {info['platform']} ({info['hostname']})", flush=True)
    print(
        f"• Gemini CLI: {'사용 가능 (' + gem['command'] + ')' if gem['available'] else '미설치 / 미감지'}",
        flush=True,
    )
    print(
        f"• Claude CLI: {'사용 가능 (' + cld['command'] + ')' if cld['available'] else '미설치 / 미감지'}",
        flush=True,
    )

    httpd: ThreadingHTTPServer | None = None
    bound_port = args.port
    for candidate_port in [args.port, 0]:
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", candidate_port), make_http_handler(state))
            bound_port = httpd.server_address[1]
            break
        except OSError:
            continue

    if httpd is not None:
        print(f"• 로컬 연결 : http://127.0.0.1:{bound_port} (같은 PC 브라우저 자동 감지)", flush=True)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
    else:
        print("⚠️ 로컬 포트를 열 수 없어 서버 페어링 모드로만 동작합니다.", flush=True)

    if state.server_url and not args.no_relay:
        print(f"• 대상 서버 : {state.server_url}", flush=True)
        threading.Thread(target=run_relay_loop, args=(state, args.code), daemon=True).start()
    print("=" * 64, flush=True)
    print("종료하려면 Ctrl+C 를 누르세요.\n", flush=True)

    try:
        while not state.stop_event.is_set():
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\n👋 브리지를 종료합니다.", flush=True)
        state.stop_event.set()
        if httpd is not None:
            httpd.shutdown()


if __name__ == "__main__":
    run_bridge_cli(sys.argv[1:])
