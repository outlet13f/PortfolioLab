#!/usr/bin/env python3
"""PortfolioLab Local PC CLI Bridge (Zero-dependency Python 3.9+ standard library script).

Allows a remote deployed PortfolioLab web server (e.g. Render)
to generate portfolios using the visitor's own local `gemini` or `claude` CLI:
  1) Localhost HTTP bridge (`http://127.0.0.1:8766`) with CORS + Private Network Access headers
     for automatic zero-code detection on the same PC.
  2) Outbound HTTPS long-poll pairing relay to the deployed server (`--server https://...`)
     so Safari and strict browsers work seamlessly via a pairing code.

Orders are never sent on the strength of a web request alone: each one is confirmed in this PC's terminal.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
import platform
import re
import shutil
import socket
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from decimal import ROUND_DOWN, Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DEFAULT_SERVER_URL = "__PORTFOLIOLAB_SERVER_URL__"
DEFAULT_LOCAL_PORT = 8766
DEFAULT_TOSS_BASE_URL = "https://openapi.tossinvest.com"
APPROVAL_TIMEOUT_SEC = 90.0
DEFAULT_MAX_ORDER_KRW = 200_000_000
# A web page may understate USD/KRW to slip under the limit, so never convert at less than this.
MIN_LIMIT_FX_USDKRW = 1380.0

_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
_SAFE_MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_SYMBOL_RE = re.compile(r"[A-Z0-9][A-Z0-9.\-]{0,11}")
_KR_SYMBOL_RE = re.compile(r"\d[0-9A-Z]{5}")
_REQUEST_ID_RE = re.compile(r"[A-Za-z0-9_-]{8,64}")
_CONFIRM_NUMBER_RE = re.compile(r"[0-9]{4}")
_APPROVAL_LOCK = threading.Lock()
# Toss stops taking fractional orders this long before the regular session ends
_FRACTIONAL_CUTOFF = timedelta(hours=1)


def is_loopback_host(host_header: str | None) -> bool:
    """True when a Host header names this machine (a DNS-rebinding page sends its own domain instead)."""
    try:
        return (urllib.parse.urlsplit(f"//{host_header or ''}").hostname or "").lower() in _LOOPBACK_HOSTS
    except ValueError:
        return False


def _printable(text: object, limit: int = 40) -> str:
    """Drop control and bidi characters so web-supplied text cannot rewrite the terminal."""
    return "".join(ch for ch in str(text) if ch.isprintable())[:limit]


def _read_posix_answer(prompt: str, timeout: float) -> str:
    import select
    import termios

    # Not stdin: with `curl ... | python3` stdin is the script itself.
    fd = os.open("/dev/tty", os.O_RDWR | os.O_NOCTTY)
    try:
        if os.tcgetpgrp(fd) != os.getpgrp():
            return ""  # running in the background: nobody is looking at this terminal
        termios.tcflush(fd, termios.TCIFLUSH)  # ignore anything typed before the prompt
        with os.fdopen(os.dup(fd), "w", encoding="utf-8") as tty_out:
            tty_out.write(prompt)
        deadline = time.monotonic() + timeout
        answer = b""
        while b"\n" not in answer:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
                return ""
            chunk = os.read(fd, 256)
            if not chunk:
                return ""
            answer += chunk
        return answer.decode("utf-8", errors="ignore")
    finally:
        os.close(fd)


def _read_windows_answer(prompt: str, timeout: float) -> str:
    import msvcrt

    with open("CONOUT$", "w", encoding="utf-8") as console:
        while msvcrt.kbhit():
            msvcrt.getwch()
        console.write(prompt)
        console.flush()
        deadline = time.monotonic() + timeout
        answer = ""
        while time.monotonic() < deadline:
            if not msvcrt.kbhit():
                threading.Event().wait(0.05)
                continue
            ch = msvcrt.getwch()
            if ch in "\r\n":
                console.write("\n")
                return answer
            answer = answer[:-1] if ch == "\b" else answer + ch
            console.write(ch)
            console.flush()
    return ""


def request_terminal_approval(lines: list[str], timeout: float = APPROVAL_TIMEOUT_SEC) -> bool:
    """Ask the person at this PC. No terminal, no answer in time, or another open prompt all mean no."""
    if not _APPROVAL_LOCK.acquire(blocking=False):
        return False
    try:
        body = "\n".join(f"  {line}" for line in lines)
        prompt = f"\n🔐 내 PC 승인 요청\n{body}\n승인하려면 {timeout:.0f}초 안에 yes 를 입력하고 Enter: "
        read_answer = _read_windows_answer if os.name == "nt" else _read_posix_answer
        return read_answer(prompt, timeout).strip().lower() == "yes"
    except OSError:
        return False
    finally:
        _APPROVAL_LOCK.release()


def _require_approval(lines: list[str]) -> None:
    if not request_terminal_approval(["[토스증권 실계좌 요청]", *lines]):
        raise PermissionError(
            "내 PC 터미널에서 승인되지 않아 전송하지 않았습니다. "
            "PortfolioLab(브리지)을 실행한 터미널에서 yes 를 입력해 승인해 주세요."
        )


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
        "toss": get_toss_status(),
    }


def shareable_pc_info() -> dict:
    """What the web page needs to know about this PC: no host name and no file paths of its programs."""
    info = detect_local_clis()
    return {
        "platform": info["platform"],
        "ai_providers": {name: {"available": cli["available"]} for name, cli in info["ai_providers"].items()},
        "toss": info["toss"],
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
    if any(m and not _SAFE_MODEL_RE.fullmatch(m) for m in (gemini_model, claude_model)):
        return {"ok": False, "error": "모델 이름에는 영문·숫자와 . _ - 만 쓸 수 있습니다."}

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


# ==================== TOSS SECURITIES OPEN API CLIENT (LOCAL PC ONLY) ====================


def _display_path(path: Path) -> str:
    """The path without the home folder, whose name is usually the person's own."""
    try:
        return "~/" + path.relative_to(Path.home()).as_posix()
    except ValueError:
        return str(path)


def get_toss_config_path() -> Path:
    custom = os.environ.get("PORTFOLIOLAB_TOSS_CONFIG", "").strip()
    if custom:
        return Path(custom).expanduser()
    return Path.home() / ".portfoliolab" / "toss.json"


def init_toss_config_template(config_path: Path | None = None) -> Path:
    target = config_path or get_toss_config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        template = {
            "client_id": "여기에_토스증권_OPEN_API_CLIENT_ID_입력",
            "client_secret": "여기에_토스증권_OPEN_API_CLIENT_SECRET_입력",
            "account_seq": None,
            "max_order_krw": DEFAULT_MAX_ORDER_KRW,
        }
        target.write_text(json.dumps(template, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if os.name != "nt":
        try:
            os.chmod(target, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass
    return target


def _is_placeholder_cred(val: str) -> bool:
    v = val.strip()
    return (not v) or v.startswith("여기에_") or v.startswith("YOUR_")


def load_toss_credentials() -> dict:
    cfg_path = get_toss_config_path()
    file_data: dict = {}
    if cfg_path.exists():
        try:
            loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                file_data = loaded
        except Exception:
            file_data = {}

    env_id = os.environ.get("TOSS_CLIENT_ID", "").strip()
    env_sec = os.environ.get("TOSS_CLIENT_SECRET", "").strip()
    env_seq = os.environ.get("TOSS_ACCOUNT_SEQ", "").strip()
    env_url = os.environ.get("TOSS_BASE_URL", "").strip()

    file_id = str(file_data.get("client_id") or "").strip()
    file_sec = str(file_data.get("client_secret") or "").strip()
    file_seq = file_data.get("account_seq")
    file_url = str(file_data.get("base_url") or "").strip()

    client_id = env_id if not _is_placeholder_cred(env_id) else ("" if _is_placeholder_cred(file_id) else file_id)
    client_secret = env_sec if not _is_placeholder_cred(env_sec) else ("" if _is_placeholder_cred(file_sec) else file_sec)

    account_seq: int | None = None
    for cand_seq in (env_seq, file_seq):
        if cand_seq is not None and str(cand_seq).strip() != "":
            try:
                account_seq = int(str(cand_seq).strip())
                break
            except ValueError:
                pass

    max_order_krw: object = os.environ.get("TOSS_MAX_ORDER_KRW", "").strip() or file_data.get("max_order_krw")

    base_url = (env_url or file_url or DEFAULT_TOSS_BASE_URL).rstrip("/")
    configured = bool(client_id and client_secret)
    source = "환경변수(TOSS_CLIENT_ID)" if (env_id and env_sec) else (_display_path(cfg_path) if configured else "")

    hint = ""
    if client_id:
        hint = f"{client_id[:4]}****{client_id[-2:]}" if len(client_id) > 6 else f"{client_id[:2]}****"

    return {
        "configured": configured,
        "client_id": client_id,
        "client_secret": client_secret,
        "client_id_hint": hint,
        "default_account_seq": account_seq,
        "max_order_krw": DEFAULT_MAX_ORDER_KRW if max_order_krw is None else max_order_krw,
        "base_url": base_url,
        "source": source,
        "config_path": _display_path(cfg_path),
    }


def get_toss_status() -> dict:
    creds = load_toss_credentials()
    return {
        "configured": creds["configured"],
        "client_id_hint": creds["client_id_hint"],
        "default_account_seq": creds["default_account_seq"],
        "source": creds["source"],
        "config_path": creds["config_path"],
    }


def _mask_account_no(raw_no: str) -> str:
    s = str(raw_no or "").strip()
    if len(s) <= 4:
        return s
    return f"{s[:3]}****{s[-3:]}"


def _parse_num(val: object, default: float = 0.0) -> float:
    if val is None:
        return default
    if isinstance(val, (int, float)):
        return float(val) if math.isfinite(val) else default
    if isinstance(val, dict):
        for k in ("amount", "value", "cashBuyingPower", "buyingPower", "orderableAmount", "price"):
            if k in val:
                return _parse_num(val[k], default)
        return default
    s = str(val).strip().replace(",", "").replace("%", "")
    if not s:
        return default
    try:
        num = float(s)
    except ValueError:
        return default
    return num if math.isfinite(num) else default


def _normalize_toss_symbol(raw_sym: str) -> str:
    s = str(raw_sym or "").strip().upper()
    if re.fullmatch(r"A\d{6}", s):
        return s[1:]
    if s.endswith((".KS", ".KQ")) and len(s) == 9 and s[:6].isdigit():
        return s[:6]
    return s


def round_krx_tick_price(price: float, is_etf: bool = True) -> int:
    px = max(1, int(round(price)))
    if px < 2000:
        return px
    if is_etf:
        return max(5, (px // 5) * 5)
    if px < 5000:
        step = 5
    elif px < 20000:
        step = 10
    elif px < 50000:
        step = 50
    elif px < 200000:
        step = 100
    elif px < 500000:
        step = 500
    else:
        step = 1000
    return max(step, (px // step) * step)


def format_toss_limit_price(price: float, market: str, is_etf: bool = True) -> str:
    if market == "KR":
        return str(round_krx_tick_price(price, is_etf=is_etf))
    if price >= 1.0:
        return f"{price:.2f}"
    return f"{price:.4f}"


def _read_toss_body(resp: object) -> str:
    """Toss gzips every response even though urllib asks for identity, and urllib does not decompress."""
    raw = resp.read()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return raw.decode("utf-8", errors="replace")


def _toss_error_reason(body: str) -> str:
    try:
        data = json.loads(body)
    except ValueError:
        return body[:300]
    if not isinstance(data, dict):
        return body[:300]
    return str(data.get("message") or data.get("error_description") or data.get("detail") or data.get("error") or body[:300])


def _account_label(accounts: list[dict], seq: int) -> str:
    return next((_printable(a["label"], 80) for a in accounts if a["account_seq"] == seq), f"#{seq}")


def _plain_decimal(value: Decimal) -> str:
    text = f"{value:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _order_size(item: dict, sym: str, side: str, order_type: str, is_kr: bool, price: float) -> dict:
    """The one size an order has: whole shares, dollars to buy for, or a fraction of shares to sell."""
    shares, amount, fraction = (
        Decimal(str(_parse_num(item.get(key), 0.0))) for key in ("quantity", "order_amount", "fractional_quantity")
    )
    if amount <= 0 and fraction <= 0:
        if shares < 1 or shares != shares.to_integral_value():
            raise ValueError(f"{sym}: 주문 수량은 1주 이상 정수여야 합니다.")
        count = int(shares)
        return {"payload": {"quantity": str(count)}, "quantity": count, "native": price * count, "label": f"{count}주"}

    if shares != 0 or (amount > 0 and fraction > 0):
        raise ValueError(f"{sym}: 주문 수량, 주문 금액, 소수점 수량 중 하나만 지정해야 합니다.")
    if is_kr or order_type != "MARKET":
        raise ValueError(f"{sym}: 소수점 주문은 미국 주식 시장가로만 할 수 있습니다.")
    if max(amount, fraction) > 1_000_000_000:
        raise ValueError(f"{sym}: 주문 금액 또는 수량이 너무 큽니다.")
    step = Decimal("0.000001")
    if amount > 0:
        dollars = amount.quantize(Decimal("0.01"), rounding=ROUND_DOWN)
        if side != "BUY" or dollars <= 0:
            raise ValueError(f"{sym}: 금액 주문은 0.01달러 이상 매수에만 쓸 수 있습니다.")
        estimate = _plain_decimal((dollars / Decimal(str(price))).quantize(step, rounding=ROUND_DOWN))
        return {
            "payload": {"orderAmount": str(dollars)},
            "quantity": 0,
            "native": float(dollars),
            "label": f"${dollars:,.2f}어치 (약 {estimate}주)",
        }
    if side != "SELL" or fraction != fraction.quantize(step, rounding=ROUND_DOWN):
        raise ValueError(f"{sym}: 소수점 수량은 매도에만, 소수점 6자리까지 쓸 수 있습니다.")
    text = _plain_decimal(fraction)
    return {
        "payload": {"quantity": text},
        "quantity": float(fraction),
        "native": price * float(fraction),
        "label": f"{text}주",
    }


def _order_result(p: dict, status: str, message: str, order_id: str = "") -> dict:
    return {
        "symbol": p["symbol"],
        "name": p["name"],
        "side": p["side"],
        "order_type": p["order_type"],
        "quantity": p["quantity"],
        "size_label": p["size_label"],
        "price": p["formatted_price"] or "시장가",
        "currency": p["currency"],
        "est_amount_native": p["est_amount_native"],
        "status": status,
        "order_id": order_id,
        "client_order_id": p["toss_payload"]["clientOrderId"],
        "message": message,
        "toss_payload": p["toss_payload"],
    }


def _approval_lines(account: str, prepared: list[dict], gross_krw: float, max_total_krw: float) -> list[str]:
    lines = [f"계좌: {account}"]
    for p in prepared:
        side = "매도" if p["side"] == "SELL" else "매수"
        price = (
            f"지정가 {p['formatted_price']} {p['currency']}"
            if p["formatted_price"]
            else f"시장가 (웹이 보낸 참고가 {p['reference_price']:,.2f} {p['currency']}, 실제 체결가는 다를 수 있음)"
        )
        lines.append(f"{side} {p['symbol']} {p['name']} {p['size_label']} · {price}")
    lines.append(f"합계 약 {gross_krw:,.0f}원 (내 PC 한도 {max_total_krw:,.0f}원)")
    return lines


class TossBrokerClient:
    """Standard-library Toss Securities Open API client running strictly on the user's PC."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._access_token: str = ""
        self._token_expires_at: float = 0.0
        self._cred_fingerprint: str = ""
        self._live_lock = threading.Lock()
        # request_id -> (order fingerprint, result); the result is None while the request is being processed
        self._live_requests: dict[str, tuple[str, dict | None]] = {}

    def _get_token(self, creds: dict) -> str:
        if not creds["configured"]:
            raise RuntimeError(
                f"토스증권 Open API 키가 설정되지 않았습니다. 내 PC의 '{creds['config_path']}' 파일 또는 "
                "TOSS_CLIENT_ID / TOSS_CLIENT_SECRET 환경변수를 설정해 주세요. "
                "(초기 템플릿 생성: python3 bridge.py --init-toss)"
            )

        fp = f"{creds['base_url']}::{creds['client_id']}::{creds['client_secret']}"
        now = time.monotonic()
        with self._lock:
            if self._access_token and self._cred_fingerprint == fp and now < self._token_expires_at - 60.0:
                return self._access_token

            form_body = urllib.parse.urlencode(
                {
                    "grant_type": "client_credentials",
                    "client_id": creds["client_id"],
                    "client_secret": creds["client_secret"],
                }
            ).encode("utf-8")
            req = urllib.request.Request(
                f"{creds['base_url']}/oauth2/token",
                data=form_body,
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "application/json",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=15.0) as resp:
                    data = json.loads(_read_toss_body(resp))
            except urllib.error.HTTPError as exc:
                detail = _toss_error_reason(_read_toss_body(exc))
                if exc.code == 403:
                    raise RuntimeError(
                        f"토스증권 API 접근이 거부되었습니다(403): {detail} — "
                        "토스증권 Open API 설정(openapi.tossinvest.com)에 현재 내 PC의 공인 IP가 허용 IP로 등록되어 있는지 확인해 주세요."
                    ) from exc
                if exc.code == 401:
                    raise RuntimeError(
                        f"토스증권 인증 실패(401): {detail} — Client ID 또는 Client Secret이 올바른지 확인해 주세요."
                    ) from exc
                raise RuntimeError(f"토스증권 토큰 발급 실패 (HTTP {exc.code}): {detail}") from exc
            except Exception as exc:
                raise RuntimeError(f"토스증권 인증 서버 연결 실패: {exc}") from exc

            token = str(data.get("access_token") or (data.get("result") or {}).get("access_token") or "").strip()
            if not token:
                raise RuntimeError("토스증권 응답에서 access_token을 찾을 수 없습니다.")
            expires_in = float(_parse_num(data.get("expires_in"), 3600.0))
            self._access_token = token
            self._token_expires_at = time.monotonic() + max(120.0, expires_in)
            self._cred_fingerprint = fp
            return token

    def _api_request(
        self,
        creds: dict,
        path: str,
        method: str = "GET",
        account_seq: int | None = None,
        payload: dict | None = None,
    ) -> dict:
        token = self._get_token(creds)
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        }
        if account_seq is not None:
            headers["X-Tossinvest-Account"] = str(account_seq)
        body: bytes | None = None
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"

        req = urllib.request.Request(f"{creds['base_url']}{path}", data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20.0) as resp:
                raw = _read_toss_body(resp)
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as exc:
            msg = _toss_error_reason(_read_toss_body(exc))
            if exc.code == 403:
                raise RuntimeError(f"토스증권 API 권한/허용 IP 오류(403): {msg}") from exc
            raise RuntimeError(f"토스증권 API 요청 실패 (HTTP {exc.code}): {msg}") from exc

    def list_accounts(self, creds: dict | None = None) -> list[dict]:
        c = creds or load_toss_credentials()
        data = self._api_request(c, "/api/v1/accounts", method="GET")
        raw_res = data.get("result", data)
        if isinstance(raw_res, dict):
            raw_list = raw_res.get("accounts") or raw_res.get("items") or []
        elif isinstance(raw_res, list):
            raw_list = raw_res
        else:
            raw_list = []

        accounts: list[dict] = []
        for item in raw_list:
            if not isinstance(item, dict) or item.get("accountSeq") is None:
                continue
            seq = int(item["accountSeq"])
            acc_type = str(item.get("accountType") or "BROKERAGE").upper()
            masked = _mask_account_no(str(item.get("accountNo") or seq))
            if "ISA" in acc_type:
                mapped = "ISA"
            elif "IRP" in acc_type:
                mapped = "IRP"
            elif "PENSION" in acc_type or "ANNUITY" in acc_type:
                mapped = "PENSION"
            else:
                mapped = "GENERAL"
            name = str(item.get("accountName") or acc_type)
            accounts.append(
                {
                    "account_seq": seq,
                    "account_no_masked": masked,
                    "account_type": acc_type,
                    "mapped_account_type": mapped,
                    "label": f"{name} ({masked} · #{seq})",
                }
            )
        return accounts

    def _resolve_account(self, creds: dict, requested_seq: int | None) -> tuple[int, str, list[dict]]:
        accounts = self.list_accounts(creds)
        if not accounts:
            raise RuntimeError("토스증권에서 조회 가능한 계좌가 없습니다.")
        target_seq = requested_seq if requested_seq is not None else creds["default_account_seq"]
        if target_seq is not None:
            matched = next((a for a in accounts if a["account_seq"] == int(target_seq)), None)
            if not matched:
                raise ValueError(f"요청한 계좌(#{target_seq})를 찾을 수 없습니다. 계좌를 다시 선택해 주세요.")
            return matched["account_seq"], matched["mapped_account_type"], accounts
        first = accounts[0]
        return first["account_seq"], first["mapped_account_type"], accounts

    def _get_buying_power(self, creds: dict, account_seq: int, currency: str) -> float:
        try:
            res = self._api_request(
                creds,
                f"/api/v1/buying-power?currency={urllib.parse.quote(currency)}",
                method="GET",
                account_seq=account_seq,
            )
            inner = res.get("result", res)
            if isinstance(inner, dict):
                for key in ("cashBuyingPower", "buyingPower", "orderableAmount", "amount"):
                    if key in inner:
                        return max(0.0, _parse_num(inner[key], 0.0))
            return max(0.0, _parse_num(inner, 0.0))
        except Exception:
            return 0.0

    def sync_account(self, account_seq: int | None = None) -> dict:
        creds = load_toss_credentials()
        seq, mapped_acc_type, accounts = self._resolve_account(creds, account_seq)
        hold_data = self._api_request(creds, "/api/v1/holdings", method="GET", account_seq=seq)
        raw_res = hold_data.get("result", hold_data)
        if isinstance(raw_res, dict):
            raw_items = raw_res.get("items") or raw_res.get("holdings") or []
        elif isinstance(raw_res, list):
            raw_items = raw_res
        else:
            raw_items = []

        holdings: list[dict] = []
        for it in raw_items:
            if not isinstance(it, dict):
                continue
            sym = _normalize_toss_symbol(str(it.get("symbol") or it.get("ticker") or ""))
            qty = _parse_num(it.get("quantity") or it.get("holdingQuantity"), 0.0)
            if not sym or qty <= 0:
                continue
            is_kr = bool(re.fullmatch(r"\d{6}", sym)) or str(it.get("market") or "").upper() in ("KR", "KRX", "NXT")
            mkt = "KR" if is_kr else "US"
            cur = str(it.get("currency") or ("KRW" if is_kr else "USD")).upper()
            if cur not in ("KRW", "USD"):
                cur = "KRW" if is_kr else "USD"
            avg_px = _parse_num(it.get("averagePurchasePrice") or it.get("averagePrice") or it.get("avgPrice"), 0.0)
            last_px = _parse_num(it.get("lastPrice") or it.get("currentPrice") or avg_px, avg_px)
            holdings.append(
                {
                    "ticker": sym,
                    "name": str(it.get("name") or it.get("symbolName") or sym),
                    "market": mkt,
                    "currency": cur,
                    "account_type": mapped_acc_type,
                    "quantity": qty,
                    "avg_cost": round(avg_px, 4 if cur == "USD" else 0),
                    "current_price": round(last_px, 4 if cur == "USD" else 0) if last_px > 0 else None,
                }
            )

        cash_krw = round(self._get_buying_power(creds, seq, "KRW"), 0)
        cash_usd = round(self._get_buying_power(creds, seq, "USD"), 2)

        return {
            "ok": True,
            "accounts": accounts,
            "selected_account_seq": seq,
            "holdings": holdings,
            "cash_krw": cash_krw,
            "cash_usd": cash_usd,
        }

    def list_orders(self, account_seq: int | None = None, status_filter: str = "OPEN") -> dict:
        creds = load_toss_credentials()
        seq, _, accounts = self._resolve_account(creds, account_seq)
        st = "CLOSED" if str(status_filter).upper() == "CLOSED" else "OPEN"
        res = self._api_request(creds, f"/api/v1/orders?status={st}", method="GET", account_seq=seq)
        raw_res = res.get("result", res)
        if isinstance(raw_res, dict):
            items = raw_res.get("items") or raw_res.get("orders") or []
        elif isinstance(raw_res, list):
            items = raw_res
        else:
            items = []

        orders_out: list[dict] = []
        for o in items:
            if not isinstance(o, dict):
                continue
            execution = o.get("execution") if isinstance(o.get("execution"), dict) else {}
            orders_out.append(
                {
                    "order_id": str(o.get("orderId") or o.get("id") or ""),
                    "client_order_id": str(o.get("clientOrderId") or ""),
                    "symbol": _normalize_toss_symbol(str(o.get("symbol") or "")),
                    "name": str(o.get("name") or o.get("symbol") or ""),
                    "side": str(o.get("side") or ""),
                    "order_type": str(o.get("orderType") or ""),
                    "status": str(o.get("status") or st),
                    "quantity": _parse_num(o.get("quantity"), 0.0),
                    "filled_quantity": _parse_num(execution.get("filledQuantity") or o.get("filledQuantity"), 0.0),
                    "average_filled_price": _parse_num(execution.get("averageFilledPrice"), 0.0),
                    "order_amount": _parse_num(o.get("orderAmount"), 0.0),
                    "price": _parse_num(o.get("price"), 0.0),
                }
            )
        return {
            "ok": True,
            "selected_account_seq": seq,
            "accounts": accounts,
            "status_filter": st,
            "orders": orders_out,
        }

    def cancel_order(self, order_id: str, account_seq: int | None = None) -> dict:
        oid = str(order_id or "").strip()
        if not oid:
            raise ValueError("취소할 주문 ID(order_id)가 비어 있습니다.")
        creds = load_toss_credentials()
        seq, _, accounts = self._resolve_account(creds, account_seq)
        _require_approval([f"계좌: {_account_label(accounts, seq)}", f"주문 취소: {_printable(oid, 64)}"])
        res = self._api_request(
            creds,
            f"/api/v1/orders/{urllib.parse.quote(oid, safe='')}/cancel",
            method="POST",
            account_seq=seq,
            payload={},
        )
        return {"ok": True, "order_id": oid, "selected_account_seq": seq, "raw": res.get("result", res)}

    def _fractional_hours(self, creds: dict) -> tuple[bool, str]:
        """Whether Toss takes fractional orders now, and the current or next period in which it does."""
        result = self._api_request(creds, "/api/v1/market-calendar/US").get("result") or {}
        periods = []
        for key in ("previousBusinessDay", "today", "nextBusinessDay"):
            session = (result.get(key) or {}).get("regularMarket")
            if session:  # None on holidays
                start, end = (datetime.fromisoformat(session[k]) for k in ("startTime", "endTime"))
                periods.append((start, end - _FRACTIONAL_CUTOFF))
        now = datetime.now(timezone.utc)
        for start, end in sorted(periods):
            if now < end:
                return start <= now, f"{start:%m/%d %H:%M} ~ {end:%m/%d %H:%M} (한국시간)"
        return False, "토스 앱에서 확인해 주세요"

    def execute_orders(self, req_data: dict) -> dict:
        dry_run = bool(req_data.get("dry_run", True))
        confirm_live = bool(req_data.get("confirm_live", False))
        halt_on_sell_err = bool(req_data.get("halt_buy_on_sell_error", True))
        account_seq_req = req_data.get("account_seq")
        req_seq = int(account_seq_req) if account_seq_req is not None and str(account_seq_req).strip() != "" else None
        request_id = str(req_data.get("request_id") or "").strip()
        fx_rate = max(MIN_LIMIT_FX_USDKRW, _parse_num(req_data.get("fx_usdkrw"), MIN_LIMIT_FX_USDKRW))

        # The limit lives on this PC; the web page may only ask for a lower one.
        creds = load_toss_credentials()
        max_total_krw = _parse_num(creds["max_order_krw"], 0.0)
        if max_total_krw <= 0:
            raise ValueError(f"주문 한도(max_order_krw) 설정이 올바르지 않습니다. '{creds['config_path']}'을 확인해 주세요.")
        requested_limit = _parse_num(req_data.get("max_total_krw"), 0.0)
        if requested_limit > 0:
            max_total_krw = min(max_total_krw, requested_limit)

        if not dry_run and not confirm_live:
            raise ValueError("실전 주문 전송은 2단계 최종 승인(confirm_live=true)이 체크되어야만 실행됩니다.")
        if not dry_run and not _REQUEST_ID_RE.fullmatch(request_id):
            raise ValueError("실전 주문에는 중복 전송을 막는 요청 ID(request_id)가 필요합니다. 페이지를 새로고침해 주세요.")

        raw_orders = req_data.get("orders")
        if not isinstance(raw_orders, list) or not raw_orders:
            raise ValueError("전송할 주문 목록이 비어 있습니다.")

        # Validate & sort SELL first -> BUY second
        prepared: list[dict] = []
        gross_krw = 0.0
        net_need_krw = 0.0
        net_need_usd = 0.0

        for idx, item in enumerate(raw_orders, start=1):
            if not isinstance(item, dict):
                continue
            sym = _normalize_toss_symbol(str(item.get("symbol") or item.get("ticker") or ""))
            side = str(item.get("side") or "").upper()
            order_type = str(item.get("order_type") or item.get("orderType") or "LIMIT").upper()
            raw_px = _parse_num(item.get("price"), 0.0)
            says_kr = str(item.get("market") or "").upper() == "KR"
            is_kr = bool(re.fullmatch(r"\d{6}", sym)) or says_kr
            mkt = "KR" if is_kr else "US"
            cur = "KRW" if is_kr else "USD"
            is_etf = bool(item.get("is_etf", True))

            if not _SYMBOL_RE.fullmatch(sym) or (says_kr and not _KR_SYMBOL_RE.fullmatch(sym)):
                raise ValueError(f"{idx}번째 주문의 종목코드(symbol)가 올바르지 않습니다.")
            if side not in ("SELL", "BUY"):
                raise ValueError(f"{sym}: 매매 구분(side)은 BUY 또는 SELL이어야 합니다.")
            if order_type not in ("LIMIT", "MARKET"):
                raise ValueError(f"{sym}: 주문 유형(orderType)은 LIMIT 또는 MARKET이어야 합니다.")
            if raw_px <= 0:
                raise ValueError(f"{sym}: 0보다 큰 주문 단가(시장가는 한도 계산용 참고 가격)가 필요합니다.")

            formatted_px = format_toss_limit_price(raw_px, mkt, is_etf=is_etf) if order_type == "LIMIT" else None
            eff_px = float(formatted_px) if formatted_px is not None else raw_px
            size = _order_size(item, sym, side, order_type, is_kr, eff_px)
            est_native = size["native"]
            est_krw = est_native if cur == "KRW" else est_native * fx_rate
            gross_krw += est_krw
            if cur == "KRW":
                net_need_krw += est_native if side == "BUY" else -est_native
            else:
                net_need_usd += est_native if side == "BUY" else -est_native

            toss_payload: dict[str, str] = {
                "symbol": sym,
                "side": side,
                "orderType": order_type,
                **size["payload"],
            }
            if formatted_px is not None:
                toss_payload["price"] = formatted_px

            prepared.append(
                {
                    "symbol": sym,
                    "name": _printable(item.get("name") or sym),
                    "market": mkt,
                    "currency": cur,
                    "side": side,
                    "order_type": order_type,
                    "quantity": size["quantity"],
                    "size_label": size["label"],
                    "is_fractional": _parse_num(item.get("quantity"), 0.0) == 0,
                    "formatted_price": formatted_px,
                    "reference_price": eff_px,
                    "est_amount_native": round(est_native, 2 if cur == "USD" else 0),
                    "toss_payload": toss_payload,
                }
            )

        if not prepared:
            raise ValueError("유효한 주문 항목이 없습니다.")

        if gross_krw > max_total_krw:
            raise ValueError(
                f"1회 주문 안전 한도({max_total_krw:,.0f}원)를 초과했습니다 (요청 총액 약 {gross_krw:,.0f}원). "
                "안전 한도를 조정하거나 주문을 나누어 실행해 주세요."
            )

        # SELL orders always precede BUY orders to free up buying power first
        prepared.sort(key=lambda x: (0 if x["side"] == "SELL" else 1, x["symbol"]))

        # Same request, same broker-side IDs: a retry after a timeout must not look like a new order.
        fingerprint = json.dumps([req_seq, halt_on_sell_err, [p["toss_payload"] for p in prepared]], sort_keys=True)
        seed = hashlib.sha256(f"{request_id or uuid.uuid4().hex}|{fingerprint}".encode()).hexdigest()[:16]
        for order_no, p in enumerate(prepared, start=1):
            p["toss_payload"]["clientOrderId"] = f"plab-{seed}-{order_no}"

        cash_note = ""
        resolved_seq: int | None = req_seq

        if dry_run:
            if creds["configured"]:
                try:
                    seq, _, _ = self._resolve_account(creds, req_seq)
                    resolved_seq = seq
                    avail_krw = self._get_buying_power(creds, seq, "KRW")
                    avail_usd = self._get_buying_power(creds, seq, "USD")
                    warnings_list: list[str] = []
                    if any(p["is_fractional"] for p in prepared):
                        is_open, period = self._fractional_hours(creds)
                        if not is_open:
                            warnings_list.append(f"소수점 주문은 지금 접수되지 않습니다. 접수 시간: {period}")
                    if net_need_krw > avail_krw + 1:
                        warnings_list.append(
                            f"원화 순매수 필요액(₩{net_need_krw:,.0f})이 현재 원화 매수가능금액(₩{avail_krw:,.0f})보다 큽니다"
                        )
                    if net_need_usd > avail_usd + 0.01:
                        warnings_list.append(
                            f"달러 순매수 필요액(${net_need_usd:,.2f})이 현재 달러 매수가능금액(${avail_usd:,.2f})보다 큽니다 (토스 원화자동환전 여부에 따라 다를 수 있음)"
                        )
                    cash_note = (
                        " · ".join(warnings_list)
                        if warnings_list
                        else f"토스 계좌(#{seq}) 인증 및 예수금 확인 통과 (매수가능 ₩{avail_krw:,.0f} / ${avail_usd:,.2f})"
                    )
                except ValueError:
                    raise
                except Exception as exc:
                    cash_note = f"주문 규격 검증 완료 (실시간 계좌 대조 실패: {exc})"
            else:
                cash_note = (
                    f"로컬 주문 규격·호가단위 검증 완료 (실계좌 연동을 위해 내 PC '{creds['config_path']}'에 키를 등록하세요)"
                )

            results = [
                _order_result(p, "DRY_RUN_OK", "가상 검증 통과 (실제 주문 미전송)")
                for p in prepared
            ]
            return {
                "ok": True,
                "dry_run": True,
                "selected_account_seq": resolved_seq,
                "submitted_count": 0,
                "failed_count": 0,
                "skipped_count": 0,
                "gross_order_krw": round(gross_krw, 0),
                "cash_check_note": cash_note,
                "results": results,
            }

        # Live execution mode (`dry_run == False` and `confirm_live == True`)
        with self._live_lock:
            known = self._live_requests.get(request_id)
            if known is not None:
                if known[0] != fingerprint:
                    raise ValueError("이미 사용한 요청 ID입니다. 주문을 다시 확인하고 새로 전송해 주세요.")
                if known[1] is None:
                    raise RuntimeError("같은 주문을 이미 처리하고 있습니다. 내 PC 터미널과 주문 내역을 확인해 주세요.")
                return known[1]
            self._live_requests[request_id] = (fingerprint, None)
        try:
            result = self._submit_live_orders(creds, req_seq, prepared, halt_on_sell_err, gross_krw, max_total_krw)
        except BaseException:
            # Raised only before the first order goes out, so the same request may be tried again.
            with self._live_lock:
                self._live_requests.pop(request_id, None)
            raise
        with self._live_lock:
            self._live_requests[request_id] = (fingerprint, result)
        return result

    def _submit_live_orders(
        self,
        creds: dict,
        req_seq: int | None,
        prepared: list[dict],
        halt_on_sell_err: bool,
        gross_krw: float,
        max_total_krw: float,
    ) -> dict:
        seq, _, accounts = self._resolve_account(creds, req_seq)
        resolved_seq = seq
        if any(p["is_fractional"] for p in prepared):
            is_open, period = self._fractional_hours(creds)
            if not is_open:
                raise ValueError(
                    f"소수점 주문은 미국 정규장에만 접수됩니다. 접수 시간: {period}. "
                    "아무 주문도 보내지 않았습니다. 1주 단위 주문만 먼저 보내려면 소수점 주문의 선택을 해제하세요."
                )
        _require_approval(_approval_lines(_account_label(accounts, seq), prepared, gross_krw, max_total_krw))
        results = []
        sell_failed = False
        submitted_count = 0
        failed_count = 0
        skipped_count = 0

        for i, p in enumerate(prepared):
            if p["side"] == "BUY" and sell_failed and halt_on_sell_err:
                skipped_count += 1
                results.append(_order_result(p, "SKIPPED", "선행 매도 주문 실패로 예수금 부족 방지를 위해 매수 주문을 자동 중단했습니다."))
                continue

            if i > 0:
                # Respect Toss Open API rate limit (3 req/s during 09:00-09:10 KST market open)
                time.sleep(0.4)

            try:
                api_res = self._api_request(
                    creds,
                    "/api/v1/orders",
                    method="POST",
                    account_seq=seq,
                    payload=p["toss_payload"],
                )
                inner = api_res.get("result", api_res)
                ord_id = ""
                if isinstance(inner, dict):
                    ord_id = str(inner.get("orderId") or inner.get("id") or "")
                submitted_count += 1
                results.append(_order_result(p, "SUBMITTED", f"토스증권 주문 접수 완료{f' (#{ord_id})' if ord_id else ''}", ord_id))
            except Exception as exc:
                message = str(exc)
                if not isinstance(exc, RuntimeError):  # no HTTP answer: the order may have been accepted
                    message = f"응답을 받지 못했습니다({exc}). 접수됐을 수 있으니 다시 보내기 전에 주문 내역을 확인하세요."
                failed_count += 1
                if p["side"] == "SELL":
                    sell_failed = True
                results.append(_order_result(p, "FAILED", message))

        return {
            "ok": failed_count == 0,
            "dry_run": False,
            "selected_account_seq": resolved_seq,
            "submitted_count": submitted_count,
            "failed_count": failed_count,
            "skipped_count": skipped_count,
            "gross_order_krw": round(gross_krw, 0),
            "cash_check_note": f"실전 주문 전송 완료 (접수 {submitted_count}건 · 실패 {failed_count}건 · 중단 {skipped_count}건)",
            "results": results,
        }


TOSS_CLIENT = TossBrokerClient()


def handle_toss_action(action: str, payload: dict | None = None) -> dict:
    data = payload or {}
    try:
        if action == "toss_status":
            return {"ok": True, **get_toss_status()}
        if action == "toss_sync":
            raw_seq = data.get("account_seq")
            seq = int(raw_seq) if raw_seq is not None and str(raw_seq).strip() != "" else None
            return TOSS_CLIENT.sync_account(account_seq=seq)
        if action == "toss_execute":
            return TOSS_CLIENT.execute_orders(data)
        if action == "toss_list_orders":
            raw_seq = data.get("account_seq")
            seq = int(raw_seq) if raw_seq is not None and str(raw_seq).strip() != "" else None
            return TOSS_CLIENT.list_orders(account_seq=seq, status_filter=str(data.get("status_filter") or "OPEN"))
        if action == "toss_cancel_order":
            raw_seq = data.get("account_seq")
            seq = int(raw_seq) if raw_seq is not None and str(raw_seq).strip() != "" else None
            return TOSS_CLIENT.cancel_order(order_id=str(data.get("order_id") or ""), account_seq=seq)
        return {"ok": False, "error": f"지원하지 않는 토스 브리지 작업입니다: {action}"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _approve_browser(confirm_number: str) -> dict:
    """Let a browser use this PC through the server, if the person here recognizes its number."""
    if not _CONFIRM_NUMBER_RE.fullmatch(confirm_number):
        return {"ok": False, "approved": False, "error": "확인 번호가 올바르지 않습니다."}
    approved = request_terminal_approval(
        [
            "[새 브라우저 연결]",
            f"확인 번호: {confirm_number}",
            "승인하면 그 브라우저에서 토스 잔고·주문 내역 조회와 AI CLI 실행을 할 수 있습니다.",
            "웹 화면의 번호와 다르거나 직접 연결한 것이 아니면 승인하지 마세요.",
        ]
    )
    if approved:
        return {"ok": True, "approved": True}
    return {"ok": False, "approved": False, "error": "내 PC 터미널에서 승인되지 않아 연결하지 않았습니다."}


def handle_bridge_action(action: str, payload: dict | None = None) -> dict:
    """Every action the server may relay to this PC, except running an AI CLI."""
    if action == "pair":
        return _approve_browser(str((payload or {}).get("confirm_number") or ""))
    return handle_toss_action(action, payload)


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
        if host in _LOOPBACK_HOSTS:
            return True
        if norm in self.allowed_origins:
            return True
        return False


def build_bridge_state(server: str, allow_origins: list[str], allow_any_origin: bool, no_relay: bool) -> BridgeState:
    """Only localhost, the paired server, and origins named on the command line may call the local port."""
    server_origin = _normalize_origin(server)
    return BridgeState(
        server_url="" if no_relay else server_origin,
        allowed_origins={server_origin, *(_normalize_origin(o) for o in allow_origins)},
        allow_any_origin=allow_any_origin,
    )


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

        def _refuse_foreign_request(self) -> bool:
            if not is_loopback_host(self.headers.get("Host")):
                self._write_json(403, {"ok": False, "error": "허용되지 않은 Host입니다."})
                return True
            origin = self.headers.get("Origin")
            if origin and not state.is_origin_allowed(origin):
                self._write_json(403, {"ok": False, "error": "허용되지 않은 Origin입니다."})
                return True
            return False

        def _write_json(self, status: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self._send_cors_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self) -> None:
            if self._refuse_foreign_request():
                return
            self.send_response(204)
            self._send_cors_headers()
            self.end_headers()

        def do_GET(self) -> None:
            if self._refuse_foreign_request():
                return

            if self.path.startswith("/health"):
                self._write_json(
                    200,
                    {
                        "status": "ok",
                        "mode": "localhost",
                        "pairing_code": state.pairing_code,
                        "relay_connected": state.relay_connected,
                        "server_url": state.server_url,
                        **shareable_pc_info(),
                    },
                )
                return

            if self.path.startswith("/toss/status"):
                self._write_json(200, {"ok": True, **get_toss_status()})
                return

            self._write_json(404, {"ok": False, "error": "Not found"})

        def do_POST(self) -> None:
            if self._refuse_foreign_request():
                return

            try:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(min(length, 2_000_000))
                data = json.loads(raw.decode("utf-8")) if raw.strip() else {}
            except Exception:
                self._write_json(400, {"ok": False, "error": "잘못된 JSON 요청입니다."})
                return

            toss_route_map = {
                "/toss/sync": "toss_sync",
                "/toss/orders/execute": "toss_execute",
                "/toss/orders/list": "toss_list_orders",
                "/toss/orders/cancel": "toss_cancel_order",
            }
            matched_toss_action = next(
                (act for prefix, act in toss_route_map.items() if self.path.startswith(prefix)),
                None,
            )
            if matched_toss_action is not None:
                print(f"🏦 [로컬 토스증권 API] {matched_toss_action} 요청 처리 중...", flush=True)
                res = handle_toss_action(matched_toss_action, data)
                status_code = 200 if ("results" in res or res.get("ok")) else 400
                self._write_json(status_code, res)
                return

            if not self.path.startswith("/invoke"):
                self._write_json(404, {"ok": False, "error": "Not found"})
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
                    **shareable_pc_info(),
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
                    print(f"🔗 서버 페어링 준비 완료! 연결 코드: {current_code}", flush=True)
                    print(f"   {state.server_url} 의 연결 창에 이 코드를 직접 입력하세요. 다른 사람에게 알려 주지 마세요.", flush=True)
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
            action = str(job.get("action") or "ai_cli")
            job_payload = job.get("payload") if isinstance(job.get("payload"), dict) else {}
            provider = str(job.get("provider", "auto"))
            prompt = str(job.get("prompt", ""))
            gemini_model = str(job.get("gemini_model", "gemini-3-flash"))
            claude_model = str(job.get("claude_model", "sonnet"))

            def _handle_job(
                jid: str,
                act: str,
                j_pay: dict,
                prov: str,
                prm: str,
                g_mod: str,
                c_mod: str,
                code_snap: str,
                sec_snap: str,
            ) -> None:
                if act != "ai_cli":
                    print(f"🏦 [원격 웹 요청] 처리 중... ({act})", flush=True)
                    t_res = handle_bridge_action(act, j_pay)
                    ok_flag = bool("results" in t_res or t_res.get("ok"))
                    if ok_flag:
                        print(f"✅ [완료] {act}", flush=True)
                    else:
                        print(f"⚠️ [실패] {t_res.get('error')}", flush=True)
                    result_body = {
                        "code": code_snap,
                        "job_id": jid,
                        "ok": ok_flag,
                        "provider_used": "내 PC 토스증권 Open API",
                        "raw_output": "",
                        "error": str(t_res.get("error") or ""),
                        "data": t_res,
                    }
                else:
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
                    result_body = {
                        "code": code_snap,
                        "job_id": jid,
                        "ok": bool(res.get("ok")),
                        "provider_used": str(res.get("provider_used", "")),
                        "raw_output": str(res.get("raw_output", "")),
                        "error": str(res.get("error", "")),
                        "data": {},
                    }
                try:
                    _http_json(
                        f"{state.server_url}/api/cli-bridge/result",
                        method="POST",
                        headers={"X-Bridge-Secret": sec_snap},
                        payload=result_body,
                        timeout=20.0,
                    )
                except Exception as post_exc:
                    print(f"⚠️ 결과 전송 실패: {post_exc}", flush=True)

            threading.Thread(
                target=_handle_job,
                args=(job_id, action, job_payload, provider, prompt, gemini_model, claude_model, current_code, bridge_secret),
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
    parser.add_argument("--code", default="", help="재사용할 페어링 코드 (10자리 이상) (선택)")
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
    parser.add_argument(
        "--init-toss",
        action="store_true",
        help="내 PC 전용 토스증권 Open API 키 설정 파일(~/.portfoliolab/toss.json) 템플릿 생성 후 종료",
    )
    args = parser.parse_args(argv)

    if args.init_toss:
        cfg_file = init_toss_config_template()
        print("=" * 64, flush=True)
        print("🏦 토스증권 Open API 로컬 설정 파일 준비 완료", flush=True)
        print(f"• 파일 위치 : {cfg_file}", flush=True)
        print("• 설정 방법 : 위 파일을 열어 client_id / client_secret 값을 입력하고 저장하세요.", flush=True)
        print("• 주의 사항 : https://openapi.tossinvest.com 개발자 설정에서 현재 내 PC 공인 IP를 허용 IP로 등록해야 합니다.", flush=True)
        print("=" * 64, flush=True)
        return

    state = build_bridge_state(args.server, args.allow_origin, args.allow_any_origin, args.no_relay)

    info = detect_local_clis()
    gem = info["ai_providers"]["gemini"]
    cld = info["ai_providers"]["claude"]
    toss_st = info["toss"]

    print("=" * 64, flush=True)
    print("🖥️  PortfolioLab 내 PC CLI & 토스증권 브리지 시작", flush=True)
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
    print(
        f"• 토스증권  : {'키 설정됨 (' + toss_st['source'] + ')' if toss_st['configured'] else '미설정 (' + toss_st['config_path'] + ')'}",
        flush=True,
    )

    if toss_st["configured"]:
        print("• 실주문    : 주문·취소마다 이 터미널에서 yes 를 입력해야 전송됩니다.", flush=True)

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
