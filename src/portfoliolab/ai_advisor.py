from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from pathlib import Path

import httpx

from portfoliolab.catalog import CURATED_INSTRUMENTS, enrich_allocation
from portfoliolab.models import (
    AIDesignRequest,
    AIDesignResponse,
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
                raise ValueError("유효한 포트폴리오 제안이 비어 있습니다.")

            self._attach_backtest_metrics(proposals, req.profile)
            return AIDesignResponse(
                provider_used=used_label,
                advisor_commentary=str(
                    raw_payload.get("advisor_commentary", "투자 프로필에 맞춰 포트폴리오 초안을 설계했습니다.")
                ),
                follow_up_questions=[str(q) for q in raw_payload.get("follow_up_questions", [])][:3],
                proposals=proposals,
            )
        except Exception as exc:
            logger.warning("Failed to parse CLI response (%s), falling back to rule architect: %s", used_label, exc)
            resp = self._build_rule_based_response(req)
            self._attach_backtest_metrics(resp.proposals, req.profile)
            return resp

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
- {market_rule}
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
        wants_safe = p.risk_tolerance == "CONSERVATIVE" or p.max_drawdown_limit <= 14.0 or "안전" in chat_blob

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
                        AllocationItem(ticker="SGOV", weight=10, rationale="무위험 수준 초단기 국채 유동성"),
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
