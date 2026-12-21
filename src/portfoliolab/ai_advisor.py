from __future__ import annotations

import json
import logging
import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

import httpx

from portfoliolab.catalog import CURATED_INSTRUMENTS, enrich_allocation
from portfoliolab.models import (
    AIDesignRequest,
    AIDesignResponse,
    AIPromptResponse,
    AllocationItem,
    BacktestRequest,
    InvestorProfile,
    PortfolioProposal,
)
from portfoliolab.quant import QuantEngine

logger = logging.getLogger(__name__)


def _find_node_binary() -> str | None:
    direct = shutil.which("node")
    if direct and os.access(direct, os.X_OK):
        return direct
    nvm_dir = Path.home() / ".nvm" / "versions" / "node"
    if nvm_dir.exists():
        candidates = sorted(nvm_dir.glob("*/bin/node"), reverse=True)
        for c in candidates:
            if os.access(c, os.X_OK):
                return str(c)
    for fallback in ("/opt/homebrew/bin/node", "/usr/local/bin/node"):
        if os.access(fallback, os.X_OK):
            return fallback
    return None


def resolve_gemini_command() -> list[str] | None:
    gemini_path = shutil.which("gemini")
    if not gemini_path:
        for candidate in ("/opt/homebrew/bin/gemini", "/usr/local/bin/gemini"):
            if Path(candidate).exists():
                gemini_path = candidate
                break
    if not gemini_path or not Path(gemini_path).exists():
        return None

    # Check if shebang points to a missing node interpreter (e.g. Homebrew node after nvm migration)
    try:
        first_line = Path(gemini_path).read_text(encoding="utf-8", errors="ignore").splitlines()[0]
        if first_line.startswith("#!") and "node" in first_line:
            interp = first_line[2:].strip().split()[0]
            if interp != "/usr/bin/env" and not Path(interp).exists():
                node_bin = _find_node_binary()
                if node_bin:
                    return [node_bin, gemini_path]
                return None
    except Exception:
        pass

    return [gemini_path]


def resolve_claude_command() -> list[str] | None:
    claude_path = shutil.which("claude")
    if not claude_path:
        for candidate in (str(Path.home() / ".local" / "bin" / "claude"), "/opt/homebrew/bin/claude", "/usr/local/bin/claude"):
            if os.access(candidate, os.X_OK):
                claude_path = candidate
                break
    return [claude_path] if claude_path else None


GEMINI_MODEL_OPTIONS: list[dict[str, str]] = [
    {"value": "gemini-3-flash", "label": "gemini-3-flash (추천 · 빠름)"},
    {"value": "gemini-3-pro", "label": "gemini-3-pro (고성능 심층 설계)"},
    {"value": "gemini-3-flash-preview", "label": "gemini-3-flash-preview"},
    {"value": "gemini-3-pro-preview", "label": "gemini-3-pro-preview"},
    {"value": "gemini-2.5-pro", "label": "gemini-2.5-pro"},
    {"value": "gemini-2.5-flash", "label": "gemini-2.5-flash"},
    {"value": "gemini-2.5-flash-lite", "label": "gemini-2.5-flash-lite (초경량)"},
    {"value": "", "label": "CLI 기본 모델 (자동)"},
]

CLAUDE_MODEL_OPTIONS: list[dict[str, str]] = [
    {"value": "sonnet", "label": "sonnet (추천 · 균형형)"},
    {"value": "opus", "label": "opus (고성능 심층 추론)"},
    {"value": "haiku", "label": "haiku (초고속 응답)"},
    {"value": "fable", "label": "fable (최신 별칭)"},
    {"value": "", "label": "CLI 기본 모델 (자동)"},
]


def _gemini_api_key() -> str:
    return os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or ""


def get_cli_availability() -> dict[str, dict]:
    gem_cmd = resolve_gemini_command()
    cld_cmd = resolve_claude_command()
    has_api_key = bool(_gemini_api_key())
    return {
        "gemini": {
            "available": gem_cmd is not None or has_api_key,
            "command": " ".join(gem_cmd) if gem_cmd else ("Gemini API (GEMINI_API_KEY)" if has_api_key else ""),
            "api_key": has_api_key,
            "models": GEMINI_MODEL_OPTIONS,
            "default_model": "gemini-3-flash",
        },
        "claude": {
            "available": cld_cmd is not None,
            "command": " ".join(cld_cmd) if cld_cmd else "",
            "models": CLAUDE_MODEL_OPTIONS,
            "default_model": "sonnet",
        },
        "rule": {
            "available": True,
            "command": "built-in quantitative rule architect",
            "models": [],
            "default_model": "",
        },
    }


def _extract_json_object(raw_text: str) -> dict:
    cleaned = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)
    if fence_match:
        return json.loads(fence_match.group(1))
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        return json.loads(cleaned[start : end + 1])
    raise ValueError("AI CLI 응답에서 JSON 객체를 찾을 수 없습니다.")


def _normalize_proposal_weights(allocs: list[AllocationItem]) -> list[AllocationItem]:
    enriched = [enrich_allocation(a) for a in allocs if a.weight > 0]
    if not enriched:
        return []
    total = sum(a.weight for a in enriched)
    if total <= 0:
        return []
    for a in enriched:
        a.weight = round((a.weight / total) * 100.0, 2)
    diff = round(100.0 - sum(a.weight for a in enriched), 2)
    if abs(diff) > 0:
        largest = max(enriched, key=lambda x: x.weight)
        largest.weight = round(largest.weight + diff, 2)
    return enriched


class AIAdvisorService:
    def __init__(self, quant: QuantEngine) -> None:
        self.quant = quant

    def design_portfolio(self, req: AIDesignRequest) -> AIDesignResponse:
        provider_order: list[str]
        if req.provider == "gemini":
            provider_order = ["gemini", "rule"]
        elif req.provider == "claude":
            provider_order = ["claude", "rule"]
        elif req.provider == "rule":
            provider_order = ["rule"]
        else:
            provider_order = ["gemini", "claude", "rule"]

        prompt = self._build_prompt(req)
        raw_payload: dict | None = None
        used_label = "rule"

        for prov in provider_order:
            if prov == "gemini":
                out = self._invoke_gemini(prompt, req.gemini_model)
                if out:
                    raw_payload = out
                    used_label = f"Gemini CLI ({req.gemini_model or 'default'})"
                    break
                out = self._invoke_gemini_api(prompt, req.gemini_model)
                if out:
                    raw_payload = out
                    used_label = f"Gemini API ({req.gemini_model or 'gemini-2.5-flash'})"
                    break
            elif prov == "claude":
                out = self._invoke_claude(prompt, req.claude_model)
                if out:
                    raw_payload = out
                    used_label = f"Claude CLI ({req.claude_model or 'default'})"
                    break
            elif prov == "rule":
                resp = self._build_rule_based_response(req)
                self._attach_backtest_metrics(resp.proposals, req.profile)
                return resp

        if not raw_payload:
            resp = self._build_rule_based_response(req)
            self._attach_backtest_metrics(resp.proposals, req.profile)
            return resp

        try:
            return self.payload_to_response(raw_payload, used_label, req.profile)
        except Exception as exc:
            logger.warning("Failed to parse CLI response (%s), falling back to rule architect: %s", used_label, exc)
            resp = self._build_rule_based_response(req)
            self._attach_backtest_metrics(resp.proposals, req.profile)
            return resp

    def payload_to_response(
        self,
        raw_payload: dict,
        used_label: str,
        profile: InvestorProfile,
    ) -> AIDesignResponse:
        proposals: list[PortfolioProposal] = []
        for p_raw in raw_payload.get("proposals", [])[:3]:
            alloc_items = [
                AllocationItem(
                    ticker=str(a.get("ticker", "")),
                    name=str(a.get("name", "")),
                    weight=float(a.get("weight", 0)),
                    rationale=str(a.get("rationale", "")),
                )
                for a in p_raw.get("allocations", [])
                if a.get("ticker") and float(a.get("weight", 0)) > 0
            ]
            norm_allocs = _normalize_proposal_weights(alloc_items)
            if not norm_allocs:
                continue
            reb = str(p_raw.get("rebalance_freq", "QUARTERLY")).upper()
            if reb not in ("NONE", "MONTHLY", "QUARTERLY", "YEARLY", "BAND_5"):
                reb = "QUARTERLY"
            default_bench = "360750" if all(a.market == "KR" for a in norm_allocs) else "SPY"
            proposals.append(
                PortfolioProposal(
                    title=str(p_raw.get("title", "맞춤형 자산배분 포트폴리오")),
                    style_tag=str(p_raw.get("style_tag", "균형형")),
                    summary=str(p_raw.get("summary", "")),
                    rebalance_freq=reb,  # type: ignore[arg-type]
                    benchmark=str(p_raw.get("benchmark") or default_bench),
                    allocations=norm_allocs,
                    key_risks=[str(r) for r in p_raw.get("key_risks", [])][:4],
                )
            )

        if not proposals:
            raise ValueError("응답 JSON에서 유효한 포트폴리오 제안(proposals)을 찾을 수 없습니다.")

        self._attach_backtest_metrics(proposals, profile)
        return AIDesignResponse(
            provider_used=used_label,
            advisor_commentary=str(
                raw_payload.get("advisor_commentary", "투자 프로필에 맞춰 포트폴리오 초안을 설계했습니다.")
            ),
            follow_up_questions=[str(q) for q in raw_payload.get("follow_up_questions", [])][:3],
            proposals=proposals,
        )

    def parse_raw_cli_response(
        self,
        raw_text: str,
        used_label: str,
        profile: InvestorProfile,
    ) -> AIDesignResponse:
        if not raw_text or not raw_text.strip():
            raise ValueError("CLI 출력 결과가 비어 있습니다.")
        raw_payload = _extract_json_object(raw_text)
        return self.payload_to_response(raw_payload, used_label, profile)

    def build_prompt_and_commands(self, req: AIDesignRequest) -> AIPromptResponse:
        prompt = self._build_prompt(req)
        # Ensure heredoc / here-string delimiters cannot collide with user notes
        safe_prompt_bash = prompt.replace("PORTFOLIOLAB_EOF", "PORTFOLIOLAB_END")
        safe_prompt_ps = re.sub(r"(?m)^'@", " '@", prompt)

        gem_flag_bash = f"-m {shlex.quote(req.gemini_model.strip())} " if req.gemini_model.strip() else ""
        cld_flag_bash = f"--model {shlex.quote(req.claude_model.strip())} " if req.claude_model.strip() else ""

        def _ps_quote(val: str) -> str:
            return "'" + val.replace("'", "''") + "'"

        gem_flag_ps = f"-m {_ps_quote(req.gemini_model.strip())} " if req.gemini_model.strip() else ""
        cld_flag_ps = f"--model {_ps_quote(req.claude_model.strip())} " if req.claude_model.strip() else ""

        bash_gemini_cmd = (
            f"cat << 'PORTFOLIOLAB_EOF' | gemini {gem_flag_bash}-p \"\" -o text -e none\n"
            f"{safe_prompt_bash}\n"
            f"PORTFOLIOLAB_EOF"
        )
        bash_claude_cmd = (
            f"cat << 'PORTFOLIOLAB_EOF' | claude {cld_flag_bash}-p --no-session-persistence --tools \"\" --output-format text\n"
            f"{safe_prompt_bash}\n"
            f"PORTFOLIOLAB_EOF"
        )
        ps_gemini_cmd = (
            f"@'\n{safe_prompt_ps}\n'@ | gemini {gem_flag_ps}-p \"\" -o text -e none"
        )
        ps_claude_cmd = (
            f"@'\n{safe_prompt_ps}\n'@ | claude {cld_flag_ps}-p --no-session-persistence --tools \"\" --output-format text"
        )
        return AIPromptResponse(
            prompt=prompt,
            bash_gemini_cmd=bash_gemini_cmd,
            bash_claude_cmd=bash_claude_cmd,
            ps_gemini_cmd=ps_gemini_cmd,
            ps_claude_cmd=ps_claude_cmd,
        )

    def _build_prompt(self, req: AIDesignRequest) -> str:
        p = req.profile
        kr_only = p.market_preference == "KR_ONLY" or p.account_type in ("PENSION", "IRP", "ISA")
        filtered_catalog = [
            f"{c.ticker} ({c.name} | {c.market} | {c.asset_class} | 배당≈{c.dividend_yield_est or 0}%)"
            for c in CURATED_INSTRUMENTS
            if (not kr_only or c.market == "KR")
        ]
        holdings_txt = (
            ", ".join(f"{h.ticker}({h.name}) {h.quantity}주" for h in req.holdings[:15]) if req.holdings else "없음"
        )
        convo_txt = (
            "\n".join(f"- {m.role.upper()}: {m.content}" for m in req.messages[-8:]) if req.messages else "추가 인터뷰 대화 없음"
        )

        market_rule = (
            "중요 제약: 연금저축/IRP/ISA 또는 국내상장 전용 선호이므로 반드시 6자리 한국 상장 종목/ETF(예: 360750, 458730, 133690, 305080, 365780, 411060, 329200, 459580, 069500 등)로만 구성하세요."
            if kr_only
            else (
                "미국 상장 주식/ETF(예: VOO, QQQ, SCHD, TLT, IEF, GLD, SGOV, VXUS 등) 중심으로 구성하세요."
                if p.market_preference == "US_ONLY"
                else "한국 상장 ETF/주식과 미국 상장 ETF/주식을 목적에 맞게 조합하거나 각 안별로 비교 제안하세요."
            )
        )

        anti_overlap_rule = (
            "\n- 중복 ETF 쪼개기 금지 원칙 (매우 중요): ETF는 그 자체로 이미 수십~수백 종목이 분산된 바스켓입니다. "
            "따라서 구성 종목이 크게 겹치는 동일 계열 주식 ETF 여러 개(예: S&P500 + 나스닥100 + 미국테크TOP10 동시 편입, 또는 QQQ + 빅테크 개별주 중복 편입)로 "
            "의미 없이 또 쪼개지 마세요. 서로 상관관계가 다른 자산군(주식·채권·금·리츠 등)끼리만 조합하되 각 자산군 내에서는 대표 ETF 1종목만 깔끔하게 선택하세요."
            "\n- 표현 원칙: ETF·채권·CD금리·MMF 등 어떤 상품도 예금자보호 대상이 아니므로 '원금 보장', '원금 손실 없음', "
            "'무위험', '변동성 전혀 없음' 같은 단정 표현을 쓰지 마세요. 대신 '원금 변동이 매우 작은', '가격 변동이 작은'처럼 정도로 표현하세요."
        )
        risk_instruction = (
            "\n- 특별 지침(수익률 위주 MAX_RETURN): 단기 변동성·낙폭 방어보다 장기 복리 수익률(CAGR) 극대화를 최우선으로 합니다. "
            + (
                "퇴직연금 IRP 계좌 규정상 고성장 주식 ETF 단 1종목(70%) + 안전자산 채권 ETF 단 1종목(30%)의 깔끔한 2종 구성으로 제안하세요."
                if p.account_type == "IRP"
                else "여러 ETF를 중복으로 쪼개지 말고, ① '단일 고성장 ETF 1종목 100% 올인 안(예: QQQ 100% 또는 381180 100% 또는 133690 100%)'과 "
                "② (개별주 매수 가능 계좌인 경우) 'ETF를 전혀 섞지 않은 순수 핵심 개별 주도주 3~5종목 직접 집중 안'으로 명확히 구분해 제안하세요."
            )
            if p.risk_tolerance == "MAX_RETURN"
            else ""
        )

        return f"""당신은 한국·미국 주식 및 ETF 자산배분 전문 퀀트 포트폴리오 아키텍트입니다.
도구(파일 읽기/쓰기/쉘 실행)를 절대 호출하지 말고, 오직 아래 스키마를 따르는 순수 JSON 객체 하나만 한국어로 출력하세요.

[투자자 프로필]
- 투자 목적: {p.goal}
- 투자 기간: {p.horizon_years}년
- 위험 성향: {p.risk_tolerance} (허용 최대낙폭 MDD: -{p.max_drawdown_limit}%)
- 초기 투자금: {p.initial_capital:,.0f} {p.base_currency} / 월 적립금: {p.monthly_contribution:,.0f} {p.base_currency}
- 계좌 유형: {p.account_type} / 선호 시장: {p.market_preference}
- 배당 선호도: {p.dividend_preference}
- 추가 메모: {p.notes or '없음'}
- 현재 보유 자산: {holdings_txt}

[인터뷰 대화 맥락]
{convo_txt}

[시장 제약 조건]
- 암호화폐나 비상장 예적금은 절대 포함하지 마세요. 오직 한국·미국 상장 주식 및 ETF만 사용합니다.
- {market_rule}{anti_overlap_rule}{risk_instruction}
- 각 포트폴리오의 종목 비중(weight) 합계는 정확히 100이 되어야 합니다.
- 서로 성격이 다른 3가지 맞춤형 포트폴리오 안(예: 목표 최적화안 / 방어·안정 강화안 / 배당 또는 성장 특화안)을 제안하세요.

[우선 참고 검증 종목 카탈로그]
{chr(10).join(filtered_catalog)}

[출력 JSON 스키마 - 마크다운 설명 없이 JSON만 출력]
{{
  "advisor_commentary": "투자자의 성향·현재 보유자산·인터뷰 요청사항에 대한 핵심 진단 및 전략 요약 (3~4문장)",
  "follow_up_questions": [
    "포트폴리오를 더 정교하게 다듬기 위해 사용자에게 물어볼 후속 질문 1",
    "후속 질문 2"
  ],
  "proposals": [
    {{
      "title": "포트폴리오 이름",
      "style_tag": "핵심 스타일 태그 (예: 균형 성장형 / MDD 방어형 / 월배당 인컴형)",
      "summary": "이 전략의 작동 원리와 추천 이유 (2문장)",
      "rebalance_freq": "QUARTERLY",
      "benchmark": "SPY",
      "allocations": [
        {{"ticker": "SPY", "name": "SPDR S&P 500 ETF Trust", "weight": 40, "rationale": "편입 근거"}}
      ],
      "key_risks": ["주요 리스크 요인 1", "주요 리스크 요인 2"]
    }}
  ]
}}"""

    @staticmethod
    def _invoke_gemini_api(prompt: str, model: str = "gemini-3-flash") -> dict | None:
        """Cloud fallback (e.g. Hugging Face Spaces) using a Google AI Studio API key."""
        api_key = _gemini_api_key()
        if not api_key:
            return None
        for model_name in [m for m in dict.fromkeys([model, "gemini-2.5-flash"]) if m]:
            try:
                resp = httpx.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent",
                    headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                    json={
                        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.4},
                    },
                    timeout=60.0,
                )
                if resp.status_code != 200:
                    logger.warning("Gemini API %s returned %s: %s", model_name, resp.status_code, resp.text[:250])
                    continue
                parts = resp.json()["candidates"][0]["content"]["parts"]
                return _extract_json_object("".join(p.get("text", "") for p in parts))
            except Exception as exc:
                logger.warning("Gemini API call failed (%s): %s", model_name, exc)
        return None

    @staticmethod
    def _invoke_gemini(prompt: str, model: str = "gemini-3-flash") -> dict | None:
        base_cmd = resolve_gemini_command()
        if not base_cmd:
            return None

        env = os.environ.copy()
        # Add node bin directory to PATH if resolved via nvm
        if len(base_cmd) == 2:
            node_dir = str(Path(base_cmd[0]).parent)
            env["PATH"] = f"{node_dir}:{env.get('PATH', '')}"

        attempts = []
        if model:
            attempts.append(base_cmd + ["-m", model, "-p", prompt, "-o", "text", "-e", "none"])
        attempts.append(base_cmd + ["-p", prompt, "-o", "text", "-e", "none"])

        for cmd in attempts:
            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=55,
                    env=env,
                    cwd=str(Path.home()),
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    return _extract_json_object(proc.stdout)
                logger.warning("Gemini CLI non-zero or empty (rc=%s): %s", proc.returncode, proc.stderr[:250])
            except Exception as exc:
                logger.warning("Gemini CLI attempt failed: %s", exc)
        return None

    @staticmethod
    def _invoke_claude(prompt: str, model: str = "sonnet") -> dict | None:
        base_cmd = resolve_claude_command()
        if not base_cmd:
            return None

        env = os.environ.copy()
        env.pop("CLAUDECODE", None)
        env.pop("CLAUDE_CODE_ENTRYPOINT", None)

        common_args = [
            "-p",
            "--no-session-persistence",
            "--tools",
            "",
            "--output-format",
            "text",
        ]
        attempts: list[list[str]] = []
        if model:
            attempts.append(base_cmd + ["--model", model] + common_args + [prompt])
        attempts.append(base_cmd + common_args + [prompt])

        for cmd in attempts:
            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=60,
                    env=env,
                    cwd=str(Path.home()),
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    return _extract_json_object(proc.stdout)
                logger.warning("Claude CLI non-zero or empty (rc=%s): %s", proc.returncode, proc.stderr[:250])
            except Exception as exc:
                logger.warning("Claude CLI invocation failed: %s", exc)
        return None

    def _attach_backtest_metrics(self, proposals: list[PortfolioProposal], profile: InvestorProfile) -> None:
        lookback = 5 if profile.horizon_years >= 5 else 3
        for prop in proposals:
            try:
                bt = self.quant.run_backtest(
                    BacktestRequest(
                        allocations=prop.allocations,
                        lookback_years=lookback,
                        initial_capital=max(profile.initial_capital, 1_000_000 if profile.base_currency == "KRW" else 1_000),
                        monthly_contribution=profile.monthly_contribution,
                        base_currency=profile.base_currency,
                        rebalance_freq=prop.rebalance_freq,
                        benchmark=prop.benchmark,
                    )
                )
                prop.metrics = bt.portfolio_metrics
            except Exception as exc:
                logger.warning("Auto-backtest skipped for proposal '%s': %s", prop.title, exc)

    def _build_rule_based_response(self, req: AIDesignRequest) -> AIDesignResponse:
        p = req.profile
        chat_blob = " ".join([p.notes] + [m.content for m in req.messages if m.role == "user"]).lower()
        kr_mode = (
            p.market_preference == "KR_ONLY"
            or p.account_type in ("PENSION", "IRP", "ISA")
            or any(k in chat_blob for k in ("연금", "isa", "irp", "국내상장", "한국 etf"))
        )
        wants_div = p.goal == "DIVIDEND" or p.dividend_preference == "HIGH" or "배당" in chat_blob
        wants_max_return = p.risk_tolerance == "MAX_RETURN" or any(
            k in chat_blob for k in ("수익률 위주", "수익률 극대화", "최대 수익", "초고수익")
        )
        wants_safe = (not wants_max_return) and (
            p.risk_tolerance == "CONSERVATIVE" or p.max_drawdown_limit <= 14.0 or "안전" in chat_blob
        )

        if wants_max_return:
            if kr_mode:
                if p.account_type == "IRP":
                    prop_irp1 = PortfolioProposal(
                        title="IRP 70/30 빅테크 단일 ETF + 미국채 2종 집중",
                        style_tag="IRP 수익률 극대화",
                        summary="중복 ETF 분할 없이 위험자산 70% 한도를 미국테크TOP10 단일 ETF 1종목에 몰아주고 의무 안전자산 30%는 미국채 1종목으로 맞춥니다.",
                        rebalance_freq="QUARTERLY",
                        benchmark="360750",
                        allocations=[
                            enrich_allocation(AllocationItem(ticker="381180", weight=70, rationale="위험자산 70% 한도 전액을 미국 빅테크 TOP10 단일 ETF에 집중")),
                            enrich_allocation(AllocationItem(ticker="305080", weight=30, rationale="IRP 의무 안전자산 30% — 달러 노출 미국채 10년")),
                        ],
                        key_risks=["빅테크 조정기에 위험자산 구간의 변동성이 크게 나타날 수 있음"],
                    )
                    prop_irp2 = PortfolioProposal(
                        title="IRP 70/30 나스닥100 단일 ETF + 미국채 2종 집중",
                        style_tag="IRP 나스닥 원픽",
                        summary="위험자산 70% 전액을 나스닥100 ETF 단 1종목으로 채우고 안전자산 30%는 국고채 10년물 단 1종목으로 단순화합니다.",
                        rebalance_freq="QUARTERLY",
                        benchmark="360750",
                        allocations=[
                            enrich_allocation(AllocationItem(ticker="133690", weight=70, rationale="위험자산 70% 전액 나스닥100 단일 ETF 집중")),
                            enrich_allocation(AllocationItem(ticker="365780", weight=30, rationale="IRP 의무 안전자산 30% — 한국 국고채 10년")),
                        ],
                        key_risks=["금리 급등기에 성장주와 채권이 단기 동반 조정받을 수 있음"],
                    )
                    prop_irp3 = PortfolioProposal(
                        title="IRP 70/30 S&P500 단일 ETF + 금리파킹 2종",
                        style_tag="IRP 정통 지수 집중",
                        summary="미국 S&P500 단일 ETF 70%와 가격 변동이 매우 작은 CD금리 파킹 ETF 30% 딱 두 종목으로 운용합니다.",
                        rebalance_freq="YEARLY",
                        benchmark="360750",
                        allocations=[
                            enrich_allocation(AllocationItem(ticker="360750", weight=70, rationale="미국 S&P500 단일 ETF 70% 정통 성장")),
                            enrich_allocation(AllocationItem(ticker="459580", weight=30, rationale="원금 변동이 매우 작은 CD금리 복리 파킹 + 폭락장 리밸런싱 실탄")),
                        ],
                        key_risks=["빅테크 집중형 대비 상승장 폭발력은 다소 완만함"],
                    )
                    return AIDesignResponse(
                        provider_used="정량 규칙 아키텍트 (Offline Fallback)",
                        advisor_commentary="퇴직연금 IRP 규정을 지키면서 겹치는 ETF를 여러 개로 쪼개지 않고, 고성장 ETF 1종(70%) + 안전자산 ETF 1종(30%)의 심플 2종 고수익 전략을 설계했습니다.",
                        follow_up_questions=[
                            "위험자산 70% 단일 종목으로 빅테크 10종 압축(381180)과 나스닥 100(133690) 중 어느 쪽을 선호하시나요?",
                        ],
                        proposals=[prop_irp1, prop_irp2, prop_irp3],
                    )

                prop_kr_single1 = PortfolioProposal(
                    title="TIGER 미국테크TOP10 단일 ETF 100% 올인",
                    style_tag="단일 ETF 100% 원픽",
                    summary="이미 미국 핵심 빅테크 10종목으로 구성된 ETF이므로, 나스닥·S&P500과 겹치게 또 쪼개지 않고 단 1종목에 100% 집중합니다.",
                    rebalance_freq="NONE",
                    benchmark="360750",
                    allocations=[
                        enrich_allocation(AllocationItem(ticker="381180", weight=100, rationale="중복 ETF 분할 없이 미국 빅테크 TOP10 단일 ETF 100% 집중")),
                    ],
                    key_risks=["기술주 약세장에서 -35~40% 이상의 낙폭을 감내해야 함"],
                )
                prop_kr_single2 = PortfolioProposal(
                    title="TIGER 미국나스닥100 단일 ETF 100% 올인",
                    style_tag="단일 지수 ETF 100%",
                    summary="100개 혁신 기업으로 이미 분산된 나스닥 100 ETF 단 1종목만 리밸런싱 비용 없이 순수 적립하여 장기 복리를 극대화합니다.",
                    rebalance_freq="NONE",
                    benchmark="360750",
                    allocations=[
                        enrich_allocation(AllocationItem(ticker="133690", weight=100, rationale="나스닥 100 단일 ETF 100% 장기 적립")),
                    ],
                    key_risks=["미국 성장주 전반 조정 시 단기 방어 자산이 없음"],
                )
                if p.account_type == "PENSION":
                    prop_kr_3 = PortfolioProposal(
                        title="나스닥100 단일 ETF 90% + 미국채 실탄 10% (2종)",
                        style_tag="고성장 + 폭락장 실탄",
                        summary="주식 슬리브는 나스닥100 ETF 1종목으로 통일하고, 자산군이 완전히 다른 미국채 10%만 폭락장 저가매수 실탄으로 둡니다.",
                        rebalance_freq="YEARLY",
                        benchmark="360750",
                        allocations=[
                            enrich_allocation(AllocationItem(ticker="133690", weight=90, rationale="주식 자산은 중복 없이 나스닥100 1종목 집중")),
                            enrich_allocation(AllocationItem(ticker="305080", weight=10, rationale="증시 폭락 시 달러 강세 활용 저가매수 재원")),
                        ],
                        key_risks=["강세장 직진 구간에서는 100% 주식 대비 수익률이 소폭 낮을 수 있음"],
                    )
                else:
                    prop_kr_3 = PortfolioProposal(
                        title="국내 반도체·수출 주도 개별주 3선 직접 집중 (ETF 0%)",
                        style_tag="순수 개별주 (ETF 없음)",
                        summary="ETF를 아예 쓰지 않고 국내 글로벌 메모리 반도체·모빌리티 핵심 대표주 3종목만 직접 보유해 승부합니다.",
                        rebalance_freq="YEARLY",
                        benchmark="069500",
                        allocations=[
                            enrich_allocation(AllocationItem(ticker="000660", weight=45, rationale="SK하이닉스 — AI HBM 메모리 반도체 핵심 성장주")),
                            enrich_allocation(AllocationItem(ticker="005930", weight=35, rationale="삼성전자 — 글로벌 반도체·IT 대표주")),
                            enrich_allocation(AllocationItem(ticker="005380", weight=20, rationale="현대차 — 글로벌 모빌리티 수출·주주환원")),
                        ],
                        key_risks=["반도체 업황 사이클에 따른 높은 실적·주가 변동성"],
                    )
                return AIDesignResponse(
                    provider_used="정량 규칙 아키텍트 (Offline Fallback)",
                    advisor_commentary=(
                        "이미 분산된 ETF를 여러 개로 또 쪼개는 중복 구성을 배제하고, "
                        "'단일 고성장 ETF 1종목 100% 올인 전략'과 '순수 개별 주도주 집중 전략'으로 명확히 구분해 백테스트를 완료했습니다."
                    ),
                    follow_up_questions=[
                        "심플하게 단일 ETF 1종목(미국테크TOP10 또는 나스닥100) 100% 적립이 좋으신가요, 아니면 ETF 없는 순수 개별주 직접 투자가 좋으신가요?",
                    ],
                    proposals=[prop_kr_single1, prop_kr_single2, prop_kr_3],
                )

            # US / Mixed MAX_RETURN: Pure Direct Stocks (ETF 0%) vs Single ETF 100%
            prop_us1 = PortfolioProposal(
                title="미국 AI·빅테크 순수 개별주 4선 집중 (ETF 0%)",
                style_tag="순수 개별주 (ETF 없음)",
                summary="ETF와 섞어 이중 분산하지 않고, 운용보수 없이 엔비디아·마이크로소프트·알파벳·아마존 핵심 AI 주도주 4종목만 직접 보유합니다.",
                rebalance_freq="YEARLY",
                benchmark="QQQ",
                allocations=[
                    enrich_allocation(AllocationItem(ticker="NVDA", weight=30, rationale="AI 인프라·GPU 독보적 성장 엔진 (개별주 직접 보유)")),
                    enrich_allocation(AllocationItem(ticker="MSFT", weight=25, rationale="엔터프라이즈 AI·클라우드 핵심 플랫폼")),
                    enrich_allocation(AllocationItem(ticker="GOOGL", weight=25, rationale="검색·클라우드·AI 풀스택 빅테크")),
                    enrich_allocation(AllocationItem(ticker="AMZN", weight=20, rationale="AWS 클라우드 및 이커머스 이익 성장")),
                ],
                key_risks=["기술주 약세장에서 -40% 이상의 낙폭 가능성", "개별 기업 실적 이벤트 변동성"],
            )
            prop_us2 = PortfolioProposal(
                title="미국 QQQ(나스닥 100) 단일 ETF 100% 올인",
                style_tag="단일 ETF 100% 원픽",
                summary="이미 100개 혁신 기업으로 구성된 QQQ를 다른 ETF와 겹치게 쪼개지 않고 단 1종목에 100% 집중해 심플하게 장기 복리를 추구합니다.",
                rebalance_freq="NONE",
                benchmark="SPY",
                allocations=[
                    enrich_allocation(AllocationItem(ticker="QQQ", weight=100, rationale="불필요한 중복 분할 없는 나스닥 100 단일 ETF 100%")),
                ],
                key_risks=["미국 기술 성장주 전반 조정 시 단기 완충 자산이 없음"],
            )
            if p.market_preference == "MIXED":
                prop_us3 = PortfolioProposal(
                    title="한·미 AI·반도체 순수 개별 주도주 4선 (ETF 0%)",
                    style_tag="한·미 순수 개별주",
                    summary="ETF 없이 글로벌 AI 밸류체인의 핵심인 미국 빅테크 3종목과 한국 HBM 메모리 리더 SK하이닉스만 직접 담습니다.",
                    rebalance_freq="YEARLY",
                    benchmark="QQQ",
                    allocations=[
                        enrich_allocation(AllocationItem(ticker="NVDA", weight=30, rationale="글로벌 AI GPU 설계 리더")),
                        enrich_allocation(AllocationItem(ticker="000660", weight=25, rationale="SK하이닉스 — AI HBM 메모리 핵심 파트너")),
                        enrich_allocation(AllocationItem(ticker="MSFT", weight=25, rationale="글로벌 AI 클라우드 플랫폼")),
                        enrich_allocation(AllocationItem(ticker="GOOGL", weight=20, rationale="AI 모델·인프라·검색 캐시카우")),
                    ],
                    key_risks=["AI·반도체 섹터 사이클 집중에 따른 높은 변동성"],
                )
            else:
                prop_us3 = PortfolioProposal(
                    title="나스닥 단일 ETF(85%) + 장기국채(15%) 심플 2종 바벨",
                    style_tag="자산군 분리 2종 바벨",
                    summary="주식은 QQQ 단 1종목으로 통일하고, 주식과 역상관인 미국 장기국채(TLT) 단 1종목만 붙여 폭락장 리밸런싱 알파를 노립니다.",
                    rebalance_freq="QUARTERLY",
                    benchmark="QQQ",
                    allocations=[
                        enrich_allocation(AllocationItem(ticker="QQQ", weight=85, rationale="주식 자산 단일 ETF 집중")),
                        enrich_allocation(AllocationItem(ticker="TLT", weight=15, rationale="경기침체기 역상관 급등 → QQQ 저가매수 재원")),
                    ],
                    key_risks=["인플레이션·금리 급등기에 주식·채권 동반 조정 가능성"],
                )
            return AIDesignResponse(
                provider_used="정량 규칙 아키텍트 (Offline Fallback)",
                advisor_commentary=(
                    "ETF 위에 비슷한 ETF를 또 쪼개 담는 중복 구성을 제거하고, "
                    "'ETF 없는 순수 개별 주도주 직접 집중안'과 '단일 고성장 ETF 100% 올인안'으로 깔끔하게 설계했습니다."
                ),
                follow_up_questions=[
                    "ETF 보수 없이 핵심 기업 4개만 직접 들고 가는 '순수 개별주 집중'과, 알아서 시총 상위 기술주를 교체해 주는 'QQQ 단일 ETF 100%' 중 어느 쪽이 더 끌리시나요?",
                ],
                proposals=[prop_us1, prop_us2, prop_us3],
            )

        # Determine core equity weight from risk profile & MDD budget
        base_eq = 70 if p.risk_tolerance == "AGGRESSIVE" else (55 if p.risk_tolerance == "MODERATE" else 35)
        if p.max_drawdown_limit <= 12:
            base_eq = min(base_eq, 35)
        elif p.max_drawdown_limit <= 18:
            base_eq = min(base_eq, 55)
        if wants_safe:
            base_eq = max(25, base_eq - 10)

        safe_bucket = 100 - base_eq
        bond_w = round(safe_bucket * 0.6)
        gold_w = round(safe_bucket * 0.25)
        cash_w = safe_bucket - bond_w - gold_w

        if kr_mode:
            bench = "360750"
            core_eq = round(base_eq * (0.45 if wants_div else 0.6))
            sub_eq = base_eq - core_eq
            prop1 = PortfolioProposal(
                title="한국 상장 ETF 맞춤 코어 자산배분",
                style_tag="연금·ISA 맞춤 균형형",
                summary="국내 상장 미국 지수·배당성장 ETF와 미국채·KRX금현물·CD금리를 결합해 절세 계좌 안에서 환율 쿠션과 장기 성장을 동시에 추구합니다.",
                rebalance_freq="QUARTERLY",
                benchmark=bench,
                allocations=_normalize_proposal_weights(
                    [
                        AllocationItem(ticker="360750", weight=core_eq, rationale="미국 S&P500 장기 우상향 핵심 엔진"),
                        AllocationItem(
                            ticker="458730" if wants_div else "133690",
                            weight=sub_eq,
                            rationale="월배당 현금흐름 강화" if wants_div else "나스닥 100 혁신 기술주 초과수익 추구",
                        ),
                        AllocationItem(ticker="305080", weight=bond_w, rationale="위기 시 달러 강세 + 미국 국채 상승 이중 방어"),
                        AllocationItem(ticker="411060", weight=gold_w, rationale="KRX 금현물을 통한 물가·통화 리스크 헤지"),
                        AllocationItem(ticker="459580", weight=max(cash_w, 5), rationale="CD금리 복리 파킹 및 하락장 리밸런싱 재원"),
                    ]
                ),
                key_risks=["원/달러 환율 급락 시 환노출 자산의 단기 평가액 변동 가능성", "글로벌 금리 급등기 주식·채권 동반 조정 가능성"],
            )
            prop2 = PortfolioProposal(
                title="국내 상장 월배당·인컴 캐시플로우",
                style_tag="배당 현금흐름 강화형",
                summary="미국배당다우존스·국내 우량 리츠·장기국채 월배당 ETF를 조합해 매월 꾸준한 분배금 재투자 구조를 만듭니다.",
                rebalance_freq="QUARTERLY",
                benchmark=bench,
                allocations=_normalize_proposal_weights(
                    [
                        AllocationItem(ticker="458730", weight=35, rationale="배당성장 핵심 코어 (한국판 SCHD)"),
                        AllocationItem(ticker="360750", weight=20, rationale="시장 평균 자본 성장 보완"),
                        AllocationItem(ticker="329200", weight=15, rationale="맥쿼리인프라·국내 리츠 고배당 인컴"),
                        AllocationItem(ticker="453850", weight=20, rationale="미국 30년 장기국채 월배당 및 경기침체 방어"),
                        AllocationItem(ticker="411060", weight=10, rationale="실물 금 분산으로 인플레이션 방어"),
                    ]
                ),
                key_risks=["리츠 및 장기채 비중으로 인해 금리 상승기에 민감할 수 있음"],
            )
            prop3 = PortfolioProposal(
                title="한국형 사계절 MDD 방어 올웨더",
                style_tag="저변동 안정형",
                summary=f"허용 최대낙폭(-{p.max_drawdown_limit:.0f}%) 이내 방어를 최우선으로 주식·국고채·미국채·금·단기금리를 고르게 분산합니다.",
                rebalance_freq="BAND_5",
                benchmark=bench,
                allocations=_normalize_proposal_weights(
                    [
                        AllocationItem(ticker="360750", weight=25, rationale="글로벌 대표 주식 성장성 확보"),
                        AllocationItem(ticker="069500", weight=10, rationale="국내 대형주 원화 자산 균형"),
                        AllocationItem(ticker="365780", weight=25, rationale="한국 국고채 10년물 안정 수익"),
                        AllocationItem(ticker="305080", weight=20, rationale="달러 노출 미국채 10년 위기 방어"),
                        AllocationItem(ticker="411060", weight=10, rationale="금 현물 인플레이션 헤지"),
                        AllocationItem(ticker="459580", weight=10, rationale="파킹형 단기 유동성"),
                    ]
                ),
                key_risks=["강세장에서 주식 100% 대비 상승 탄력이 완만함"],
            )
            proposals = [prop2, prop1, prop3] if wants_div else [prop1, prop3, prop2]
        else:
            bench = "SPY"
            core_eq = round(base_eq * 0.55)
            sub_eq = base_eq - core_eq
            prop1 = PortfolioProposal(
                title="미국 코어-위성 맞춤 자산배분",
                style_tag="목표 최적화 균형형",
                summary="S&P 500과 배당성장(또는 나스닥)을 성장 축으로 삼고 미국 국채·금·초단기채로 하락장 낙폭을 제어합니다.",
                rebalance_freq="QUARTERLY",
                benchmark=bench,
                allocations=_normalize_proposal_weights(
                    [
                        AllocationItem(ticker="VOO", weight=core_eq, rationale="저보수 미국 S&P 500 대형주 코어"),
                        AllocationItem(
                            ticker="SCHD" if wants_div else "QQQ",
                            weight=sub_eq,
                            rationale="우량 배당성장 현금흐름" if wants_div else "나스닥 100 혁신 기술 성장 동력",
                        ),
                        AllocationItem(ticker="IEF", weight=bond_w, rationale="미국 중기 국채로 증시 급락 완충"),
                        AllocationItem(ticker="GLD", weight=gold_w, rationale="금 현물 편입으로 달러·물가 리스크 분산"),
                        AllocationItem(ticker="SGOV", weight=max(cash_w, 5), rationale="초단기 국채 이자 수익 및 리밸런싱 대기자금"),
                    ]
                ),
                key_risks=["원/달러 환율 변동에 따른 원화 환산 평가액 변동", "미국 기술·대형주 밸류에이션 조정 리스크"],
            )
            prop2 = PortfolioProposal(
                title="미국 배당성장 & 월배당 인컴 포트폴리오",
                style_tag="현금흐름 특화형",
                summary="SCHD의 배당성장과 JEPI/리츠의 높은 월 분배금에 중장기 국채를 더해 현금흐름과 방어력을 함께 챙깁니다.",
                rebalance_freq="QUARTERLY",
                benchmark=bench,
                allocations=_normalize_proposal_weights(
                    [
                        AllocationItem(ticker="SCHD", weight=35, rationale="배당성장률과 재무건전성이 검증된 미국 배당주 코어"),
                        AllocationItem(ticker="VIG", weight=20, rationale="연속 배당증가 대형주로 성장성 보완"),
                        AllocationItem(ticker="JEPI", weight=15, rationale="커버드콜 전략 기반 고배당 월 현금흐름"),
                        AllocationItem(ticker="IEF", weight=20, rationale="중기 국채 이자 및 하락장 방어"),
                        AllocationItem(ticker="GLD", weight=10, rationale="인플레이션 및 지정학 위기 헤지"),
                    ]
                ),
                key_risks=["커버드콜 ETF 특성상 급격한 상승장에서 상방이 일부 제한됨"],
            )
            prop3 = PortfolioProposal(
                title="글로벌 올웨더 MDD 제어 포트폴리오",
                style_tag="하락 방어 중심형",
                summary=f"목표 허용 낙폭(-{p.max_drawdown_limit:.0f}%) 관리를 위해 글로벌 주식·장중기 국채·금·초단기채에 다각화합니다.",
                rebalance_freq="YEARLY",
                benchmark=bench,
                allocations=_normalize_proposal_weights(
                    [
                        AllocationItem(ticker="VTI", weight=25, rationale="미국 전체 주식시장 분산"),
                        AllocationItem(ticker="VXUS", weight=10, rationale="미국 외 글로벌 선진·신흥국 분산"),
                        AllocationItem(ticker="TLT", weight=25, rationale="경기 침체기 강력한 역상관 장기국채"),
                        AllocationItem(ticker="IEF", weight=15, rationale="중기 국채 변동성 완충"),
                        AllocationItem(ticker="GLD", weight=15, rationale="금 현물 위기·인플레이션 방어"),
                        AllocationItem(ticker="SGOV", weight=10, rationale="가격 변동이 매우 작은 초단기 국채 유동성"),
                    ]
                ),
                key_risks=["금리 급등기에 장기채(TLT) 변동성이 확대될 수 있음"],
            )
            proposals = [prop2, prop1, prop3] if wants_div else ([prop3, prop1, prop2] if wants_safe else [prop1, prop2, prop3])

        mode_desc = "국내 상장(연금/ISA 호환) ETF" if kr_mode else "미국 상장 핵심 ETF"
        return AIDesignResponse(
            provider_used="정량 규칙 아키텍트 (Offline Fallback)",
            advisor_commentary=(
                f"투자 기간 {p.horizon_years}년, 허용 최대낙폭 -{p.max_drawdown_limit:.0f}%, 위험성향({p.risk_tolerance})에 맞춰 "
                f"{mode_desc} 기반의 3가지 전략(주식 비중 약 {base_eq}% : 안전·대체자산 {safe_bucket}%)을 설계하고 실제 과거 시세로 백테스트를 완료했습니다."
            ),
            follow_up_questions=[
                "제안된 3가지 안 중 마음에 드는 포트폴리오를 편집기로 불러온 뒤 특정 종목 비중을 고정(Lock)해 보시겠어요?",
                "월배당 현금흐름 비중을 더 높이고 싶으신가요, 아니면 장기 복리 수익률(CAGR) 극대화가 더 중요하신가요?",
            ],
            proposals=proposals,
        )
