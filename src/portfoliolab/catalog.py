from __future__ import annotations

import re

from portfoliolab.models import AllocationItem, InstrumentInfo, PortfolioRecord

CURATED_INSTRUMENTS: list[InstrumentInfo] = [
    # --- US Equity ETFs ---
    InstrumentInfo(ticker="SPY", name="SPDR S&P 500 ETF Trust", market="US", currency="USD", asset_class="US_EQUITY", expense_ratio=0.09, dividend_yield_est=1.25, description="미국 대형주 S&P 500 대표 지수 추종"),
    InstrumentInfo(ticker="VOO", name="Vanguard S&P 500 ETF", market="US", currency="USD", asset_class="US_EQUITY", expense_ratio=0.03, dividend_yield_est=1.30, description="저보수 미국 S&P 500 지수 추종"),
    InstrumentInfo(ticker="VTI", name="Vanguard Total Stock Market ETF", market="US", currency="USD", asset_class="US_EQUITY", expense_ratio=0.03, dividend_yield_est=1.35, description="미국 전체 주식시장(대·중·소형주) 분산"),
    InstrumentInfo(ticker="QQQ", name="Invesco QQQ Trust (Nasdaq-100)", market="US", currency="USD", asset_class="US_EQUITY", expense_ratio=0.20, dividend_yield_est=0.60, description="미국 나스닥 100 기술·성장 대형주 중심"),
    InstrumentInfo(ticker="SCHD", name="Schwab US Dividend Equity ETF", market="US", currency="USD", asset_class="US_EQUITY", expense_ratio=0.06, dividend_yield_est=3.45, description="미국 배당성장 우량주 100선"),
    InstrumentInfo(ticker="VIG", name="Vanguard Dividend Appreciation ETF", market="US", currency="USD", asset_class="US_EQUITY", expense_ratio=0.06, dividend_yield_est=1.75, description="10년 이상 연속 배당 증가 미국 우량주"),
    InstrumentInfo(ticker="JEPI", name="JPMorgan Equity Premium Income ETF", market="US", currency="USD", asset_class="US_EQUITY", expense_ratio=0.35, dividend_yield_est=7.30, description="저변동 대형주 + 커버드콜 월배당 인컴"),
    InstrumentInfo(ticker="JEPQ", name="JPMorgan Nasdaq Equity Premium Income ETF", market="US", currency="USD", asset_class="US_EQUITY", expense_ratio=0.35, dividend_yield_est=9.10, description="나스닥 대형주 + 커버드콜 월배당 인컴"),
    # --- Global Equity ETFs ---
    InstrumentInfo(ticker="VXUS", name="Vanguard Total International Stock ETF", market="US", currency="USD", asset_class="GLOBAL_EQUITY", expense_ratio=0.07, dividend_yield_est=2.95, description="미국 제외 선진국+신흥국 글로벌 주식"),
    InstrumentInfo(ticker="VT", name="Vanguard Total World Stock ETF", market="US", currency="USD", asset_class="GLOBAL_EQUITY", expense_ratio=0.07, dividend_yield_est=1.95, description="전 세계 주식시장 단일 ETF 분산"),
    # --- US Bond & Cash ETFs ---
    InstrumentInfo(ticker="TLT", name="iShares 20+ Year Treasury Bond ETF", market="US", currency="USD", asset_class="BOND", expense_ratio=0.15, dividend_yield_est=4.20, description="미국 20년 이상 장기 국채 (주식 하락기 헤지)"),
    InstrumentInfo(ticker="IEF", name="iShares 7-10 Year Treasury Bond ETF", market="US", currency="USD", asset_class="BOND", expense_ratio=0.15, dividend_yield_est=3.90, description="미국 7~10년 중기 국채"),
    InstrumentInfo(ticker="BND", name="Vanguard Total Bond Market ETF", market="US", currency="USD", asset_class="BOND", expense_ratio=0.03, dividend_yield_est=4.10, description="미국 투자등급 종합 채권"),
    InstrumentInfo(ticker="TIP", name="iShares TIPS Bond ETF", market="US", currency="USD", asset_class="BOND", expense_ratio=0.19, dividend_yield_est=3.20, description="미국 물가연동국채 (인플레이션 방어)"),
    InstrumentInfo(ticker="SHY", name="iShares 1-3 Year Treasury Bond ETF", market="US", currency="USD", asset_class="CASH_SHORT", expense_ratio=0.15, dividend_yield_est=4.15, description="미국 1~3년 단기 국채"),
    InstrumentInfo(ticker="SGOV", name="iShares 0-3 Month Treasury Bond ETF", market="US", currency="USD", asset_class="CASH_SHORT", expense_ratio=0.09, dividend_yield_est=4.60, description="미국 초단기 국채 파킹형 ETF"),
    # --- Gold / Commodity / REIT (US) ---
    InstrumentInfo(ticker="GLD", name="SPDR Gold Shares", market="US", currency="USD", asset_class="GOLD_COMMODITY", expense_ratio=0.40, dividend_yield_est=0.0, description="국제 금 현물 추종 (통화가치 하락·위기 방어)"),
    InstrumentInfo(ticker="IAU", name="iShares Gold Trust", market="US", currency="USD", asset_class="GOLD_COMMODITY", expense_ratio=0.25, dividend_yield_est=0.0, description="저보수 금 현물 추종 ETF"),
    InstrumentInfo(ticker="DBC", name="Invesco DB Commodity Index Tracking Fund", market="US", currency="USD", asset_class="GOLD_COMMODITY", expense_ratio=0.85, dividend_yield_est=2.50, description="에너지·금속·농산물 종합 원자재"),
    InstrumentInfo(ticker="VNQ", name="Vanguard Real Estate ETF", market="US", currency="USD", asset_class="REIT", expense_ratio=0.12, dividend_yield_est=3.85, description="미국 상장 리츠(부동산) 종합"),
    InstrumentInfo(ticker="O", name="Realty Income Corporation", market="US", currency="USD", asset_class="REIT", expense_ratio=0.0, dividend_yield_est=5.40, description="미국 대표 월배당 상업용 리츠"),
    # --- US Individual Blue-chips ---
    InstrumentInfo(ticker="AAPL", name="Apple Inc.", market="US", currency="USD", asset_class="US_EQUITY", dividend_yield_est=0.45, description="애플"),
    InstrumentInfo(ticker="MSFT", name="Microsoft Corporation", market="US", currency="USD", asset_class="US_EQUITY", dividend_yield_est=0.72, description="마이크로소프트"),
    InstrumentInfo(ticker="NVDA", name="NVIDIA Corporation", market="US", currency="USD", asset_class="US_EQUITY", dividend_yield_est=0.03, description="엔비디아"),
    InstrumentInfo(ticker="GOOGL", name="Alphabet Inc.", market="US", currency="USD", asset_class="US_EQUITY", dividend_yield_est=0.45, description="알파벳(구글)"),
    InstrumentInfo(ticker="AMZN", name="Amazon.com Inc.", market="US", currency="USD", asset_class="US_EQUITY", dividend_yield_est=0.0, description="아마존"),
    InstrumentInfo(ticker="META", name="Meta Platforms Inc.", market="US", currency="USD", asset_class="US_EQUITY", dividend_yield_est=0.35, description="메타(페이스북·AI 플랫폼)"),
    InstrumentInfo(ticker="AVGO", name="Broadcom Inc.", market="US", currency="USD", asset_class="US_EQUITY", dividend_yield_est=1.20, description="브로드컴(AI 네트워크·커스텀 반도체)"),
    InstrumentInfo(ticker="TSLA", name="Tesla Inc.", market="US", currency="USD", asset_class="US_EQUITY", dividend_yield_est=0.0, description="테슬라(자율주행·로보틱스·EV)"),
    InstrumentInfo(ticker="BRK-B", name="Berkshire Hathaway Inc. Class B", market="US", currency="USD", asset_class="US_EQUITY", dividend_yield_est=0.0, description="버크셔 해서웨이"),
    # --- Korean Listed ETFs (KRX - Pension / ISA / General) ---
    InstrumentInfo(ticker="360750", name="TIGER 미국S&P500", market="KR", currency="KRW", asset_class="US_EQUITY", expense_ratio=0.07, dividend_yield_est=1.25, description="국내 상장 미국 S&P 500 (연금저축/ISA 핵심)"),
    InstrumentInfo(ticker="379800", name="KODEX 미국S&P500", market="KR", currency="KRW", asset_class="US_EQUITY", expense_ratio=0.07, dividend_yield_est=1.25, description="국내 상장 미국 S&P 500"),
    InstrumentInfo(ticker="133690", name="TIGER 미국나스닥100", market="KR", currency="KRW", asset_class="US_EQUITY", expense_ratio=0.07, dividend_yield_est=0.55, description="국내 상장 미국 나스닥 100"),
    InstrumentInfo(ticker="379810", name="KODEX 미국나스닥100", market="KR", currency="KRW", asset_class="US_EQUITY", expense_ratio=0.07, dividend_yield_est=0.55, description="국내 상장 미국 나스닥 100"),
    InstrumentInfo(ticker="458730", name="TIGER 미국배당다우존스", market="KR", currency="KRW", asset_class="US_EQUITY", expense_ratio=0.03, dividend_yield_est=3.40, description="한국판 SCHD 월배당 ETF (연금/ISA 인기)"),
    InstrumentInfo(ticker="446720", name="SOL 미국배당다우존스", market="KR", currency="KRW", asset_class="US_EQUITY", expense_ratio=0.03, dividend_yield_est=3.40, description="한국판 SCHD 월배당 ETF"),
    InstrumentInfo(ticker="381180", name="TIGER 미국테크TOP10 INDXX", market="KR", currency="KRW", asset_class="US_EQUITY", expense_ratio=0.49, dividend_yield_est=0.20, description="미국 빅테크 상위 10종목 집중 투자"),
    InstrumentInfo(ticker="069500", name="KODEX 200", market="KR", currency="KRW", asset_class="KR_EQUITY", expense_ratio=0.15, dividend_yield_est=1.90, description="한국 코스피 200 대표 대형주 지수"),
    InstrumentInfo(ticker="161510", name="PLUS 고배당주", market="KR", currency="KRW", asset_class="KR_EQUITY", expense_ratio=0.23, dividend_yield_est=4.80, description="국내 고배당 우량주 포트폴리오"),
    InstrumentInfo(ticker="365780", name="ACE 국고채10년", market="KR", currency="KRW", asset_class="BOND", expense_ratio=0.05, dividend_yield_est=3.30, description="한국 국고채 10년물 추종"),
    InstrumentInfo(ticker="148070", name="KIWOOM 국고채10년", market="KR", currency="KRW", asset_class="BOND", expense_ratio=0.07, dividend_yield_est=3.30, description="한국 국고채 10년물 대표 장기 트랙레코드"),
    InstrumentInfo(ticker="305080", name="TIGER 미국채10년선물", market="KR", currency="KRW", asset_class="BOND", expense_ratio=0.29, dividend_yield_est=3.50, description="달러 노출형 미국채 10년 선물 (위기 시 환차익+채권 상승)"),
    InstrumentInfo(ticker="453850", name="ACE 미국30년국채액티브(H)", market="KR", currency="KRW", asset_class="BOND", expense_ratio=0.05, dividend_yield_est=4.00, description="환헤지형 미국 30년 장기국채 월배당"),
    InstrumentInfo(ticker="411060", name="ACE KRX금현물", market="KR", currency="KRW", asset_class="GOLD_COMMODITY", expense_ratio=0.50, dividend_yield_est=0.0, description="KRX 금현물 추종 (퇴직연금 IRP에서도 투자 가능)"),
    InstrumentInfo(ticker="132030", name="KODEX 골드선물(H)", market="KR", currency="KRW", asset_class="GOLD_COMMODITY", expense_ratio=0.68, dividend_yield_est=0.0, description="환헤지형 국제 금 선물 ETF"),
    InstrumentInfo(ticker="329200", name="TIGER 리츠부동산인프라", market="KR", currency="KRW", asset_class="REIT", expense_ratio=0.08, dividend_yield_est=6.20, description="맥쿼리인프라 및 국내 상장 우량 리츠 월배당"),
    InstrumentInfo(ticker="459580", name="KODEX CD금리액티브(합성)", market="KR", currency="KRW", asset_class="CASH_SHORT", expense_ratio=0.02, dividend_yield_est=3.35, description="원화 파킹형 CD 91일물 금리 매일 복리 반영"),
    # --- Korean Individual Blue-chips ---
    InstrumentInfo(ticker="005930", name="삼성전자", market="KR", currency="KRW", asset_class="KR_EQUITY", dividend_yield_est=2.20, description="대한민국 반도체·IT 대표주"),
    InstrumentInfo(ticker="000660", name="SK하이닉스", market="KR", currency="KRW", asset_class="KR_EQUITY", dividend_yield_est=0.90, description="글로벌 HBM·메모리 반도체"),
    InstrumentInfo(ticker="105560", name="KB금융", market="KR", currency="KRW", asset_class="KR_EQUITY", dividend_yield_est=3.80, description="국내 대표 금융지주·주주환원 밸류업"),
    InstrumentInfo(ticker="005380", name="현대차", market="KR", currency="KRW", asset_class="KR_EQUITY", dividend_yield_est=4.50, description="글로벌 완성차·모빌리티"),
]

CATALOG_BY_TICKER: dict[str, InstrumentInfo] = {item.ticker.upper(): item for item in CURATED_INSTRUMENTS}

PRESET_PORTFOLIOS: list[dict] = [
    {
        "key": "kr-pension-allrounder",
        "name": "한국형 연금저축·ISA 올라운더",
        "guru_or_theme": "한국 절세계좌 표준",
        "tags": ["연금저축", "ISA", "IRP호환", "S&P500", "월배당", "환율쿠션"],
        "goal": "RETIREMENT",
        "risk_level": "MODERATE",
        "expected_mdd_hint": 15.0,
        "description": "연금저축·IRP·ISA 절세 계좌에서 국내 상장 ETF만으로 S&P500·배당성장·국채·금현물·파킹금리를 완성하는 대표 포트폴리오",
        "base_currency": "KRW",
        "benchmark": "360750",
        "rebalance_freq": "QUARTERLY",
        "allocations": [
            {"ticker": "360750", "weight": 35.0, "rationale": "TIGER 미국S&P500 — 장기 복리 성장 코어"},
            {"ticker": "458730", "weight": 25.0, "rationale": "TIGER 미국배당다우존스 — 월배당 재투자 현금흐름"},
            {"ticker": "305080", "weight": 20.0, "rationale": "TIGER 미국채10년선물 — 증시 급락 시 달러+국채 이중 쿠션"},
            {"ticker": "411060", "weight": 10.0, "rationale": "ACE KRX금현물 — 인플레이션 방어"},
            {"ticker": "459580", "weight": 10.0, "rationale": "KODEX CD금리액티브 — 하락장 저가매수용 파킹 대기자금"},
        ],
    },
    {
        "key": "kr-irp-70-rule-growth",
        "name": "퇴직연금 IRP 70/30 심플 2종 성장형",
        "guru_or_theme": "퇴직연금 IRP 맞춤",
        "tags": ["IRP필수규정", "연금저축", "안전자산30%", "S&P500", "심플2종"],
        "goal": "RETIREMENT",
        "risk_level": "MODERATE",
        "expected_mdd_hint": 17.0,
        "description": "중복 ETF 쪼개기 없이 위험자산 한도 70%는 미국 S&P500 ETF 단 1종목으로, 의무 안전자산 30%는 미국채 10년물 단 1종목으로 깔끔하게 맞춘 2종 전략",
        "base_currency": "KRW",
        "benchmark": "360750",
        "rebalance_freq": "QUARTERLY",
        "allocations": [
            {"ticker": "360750", "weight": 70.0, "rationale": "TIGER 미국S&P500 — 위험자산 70% 한도를 대표 지수 ETF 1종으로 집중"},
            {"ticker": "305080", "weight": 30.0, "rationale": "TIGER 미국채10년선물 — IRP 의무 안전자산 30% 및 위기 시 환율·채권 쿠션"},
        ],
    },
    {
        "key": "kr-isa-monthly-dividend",
        "name": "국내 ISA 비과세 월배당 캐시플로우",
        "guru_or_theme": "월배당 인컴 파이프라인",
        "tags": ["ISA", "연금저축", "월배당", "고배당", "리츠", "현금흐름"],
        "goal": "DIVIDEND",
        "risk_level": "MODERATE",
        "expected_mdd_hint": 16.0,
        "description": "ISA 계좌의 배당소득 비과세·분리과세 혜택을 극대화하기 위해 한국판 SCHD·국내 고배당주·인프라리츠·장기채 월배당을 결합한 인컴 전략",
        "base_currency": "KRW",
        "benchmark": "360750",
        "rebalance_freq": "QUARTERLY",
        "allocations": [
            {"ticker": "458730", "weight": 35.0, "rationale": "TIGER 미국배당다우존스 — 배당성장 월분배 코어"},
            {"ticker": "161510", "weight": 20.0, "rationale": "PLUS 고배당주 — 국내 금융·통신 고배당 우량주"},
            {"ticker": "329200", "weight": 15.0, "rationale": "TIGER 리츠부동산인프라 — 맥쿼리인프라·리츠 고인컴"},
            {"ticker": "453850", "weight": 20.0, "rationale": "ACE 미국30년국채액티브(H) — 월배당 + 경기침체 방어"},
            {"ticker": "459580", "weight": 10.0, "rationale": "KODEX CD금리액티브 — 배당 재투자 대기 현금"},
        ],
    },
    {
        "key": "kr-k-allweather",
        "name": "한국형 사계절 K-올웨더 방어형",
        "guru_or_theme": "레이 달리오 한국화",
        "tags": ["연금저축", "IRP호환", "ISA", "초안정", "MDD방어", "올웨더"],
        "goal": "BALANCED",
        "risk_level": "CONSERVATIVE",
        "expected_mdd_hint": 10.0,
        "description": "주식 35%·채권 45%·금 10%·단기금리 10%로 설계하여 큰 하락장에서도 한 자릿수~10% 초반 낙폭 방어를 목표로 하는 국내 상장 올웨더",
        "base_currency": "KRW",
        "benchmark": "069500",
        "rebalance_freq": "BAND_5",
        "allocations": [
            {"ticker": "360750", "weight": 25.0, "rationale": "글로벌 대표 미국 S&P 500 주식"},
            {"ticker": "069500", "weight": 10.0, "rationale": "한국 코스피 200 대형주"},
            {"ticker": "365780", "weight": 25.0, "rationale": "한국 국고채 10년물 이자 및 금리하락 방어"},
            {"ticker": "305080", "weight": 20.0, "rationale": "미국채 10년 선물 달러 쿠션"},
            {"ticker": "411060", "weight": 10.0, "rationale": "KRX 금현물 물가 헤지"},
            {"ticker": "459580", "weight": 10.0, "rationale": "CD금리 단기 파킹"},
        ],
    },
    {
        "key": "kr-young-aggressive-pension",
        "name": "2030·3040 연금저축 나스닥·미국채 85/15 심플 성장형",
        "guru_or_theme": "장기 적립식 성장",
        "tags": ["연금저축", "ISA", "나스닥100", "적립식DCA", "2030추천", "심플2종"],
        "goal": "GROWTH",
        "risk_level": "AGGRESSIVE",
        "expected_mdd_hint": 28.0,
        "description": "겹치는 여러 주식 ETF로 쪼개지 않고 고성장 나스닥100 ETF 1종(85%)과 폭락장 리밸런싱용 미국채 ETF 1종(15%) 딱 두 종목만 운용하는 장기 전략",
        "base_currency": "KRW",
        "benchmark": "360750",
        "rebalance_freq": "YEARLY",
        "allocations": [
            {"ticker": "133690", "weight": 85.0, "rationale": "TIGER 미국나스닥100 — 단일 성장 ETF 집중"},
            {"ticker": "305080", "weight": 15.0, "rationale": "TIGER 미국채10년선물 — 급락장 저가매수 리밸런싱 재원"},
        ],
    },
    {
        "key": "kr-valueup-us-hybrid",
        "name": "코리아 밸류업 금융·배당 + 미국 지수 하이브리드",
        "guru_or_theme": "한·미 밸류·성장 결합",
        "tags": ["ISA", "연금저축", "밸류업", "국내배당", "S&P500"],
        "goal": "BALANCED",
        "risk_level": "MODERATE",
        "expected_mdd_hint": 18.0,
        "description": "국내 주주환원 밸류업 고배당 자산과 미국 S&P500 성장성을 반반씩 담고 국고채로 균형을 잡은 원화 중심 전략",
        "base_currency": "KRW",
        "benchmark": "069500",
        "rebalance_freq": "QUARTERLY",
        "allocations": [
            {"ticker": "360750", "weight": 35.0, "rationale": "미국 S&P500 글로벌 성장 축"},
            {"ticker": "161510", "weight": 25.0, "rationale": "국내 고배당 밸류업 포트폴리오"},
            {"ticker": "105560", "weight": 10.0, "rationale": "KB금융 — 대표 주주환원 금융주"},
            {"ticker": "365780", "weight": 20.0, "rationale": "한국 국고채 10년물 변동성 제어"},
            {"ticker": "411060", "weight": 10.0, "rationale": "금 현물 대체자산 분산"},
        ],
    },
    {
        "key": "all-weather-us",
        "name": "레이 달리오 올웨더 (미국 직투 원본)",
        "guru_or_theme": "레이 달리오 (Bridgewater)",
        "tags": ["올웨더", "대가전략", "미국직투", "사계절방어", "인플레이션헤지"],
        "goal": "BALANCED",
        "risk_level": "CONSERVATIVE",
        "expected_mdd_hint": 12.0,
        "description": "경제 성장·물가 상승/하락 4계절 국면 모두에서 낮은 변동성과 꾸준한 우상향을 추구하는 브리지워터식 고전 자산배분",
        "base_currency": "USD",
        "benchmark": "SPY",
        "rebalance_freq": "YEARLY",
        "allocations": [
            {"ticker": "VTI", "weight": 30.0, "rationale": "경제 성장기 수익 엔진 (미국 전체 주식)"},
            {"ticker": "TLT", "weight": 40.0, "rationale": "디플레이션·경기 침체기 강력한 방어 (미국 장기채)"},
            {"ticker": "IEF", "weight": 15.0, "rationale": "금리 변동 완충용 중기 국채"},
            {"ticker": "GLD", "weight": 7.5, "rationale": "스태그플레이션 및 통화가치 하락 방어 (금)"},
            {"ticker": "DBC", "weight": 7.5, "rationale": "원자재 인플레이션 직접 헤지"},
        ],
    },
    {
        "key": "warren-buffett-90-10",
        "name": "워런 버핏 90/10 유언장 포트폴리오",
        "guru_or_theme": "워런 버핏 (Berkshire)",
        "tags": ["워런버핏", "대가전략", "S&P500", "초단순", "장기성장", "저보수"],
        "goal": "GROWTH",
        "risk_level": "AGGRESSIVE",
        "expected_mdd_hint": 26.0,
        "description": "워런 버핏이 유언장에서 아내의 신탁기금 운용법으로 지목한 '초저보수 S&P 500 지수 90% + 미국 단기국채 10%' 정통 장기 전략",
        "base_currency": "USD",
        "benchmark": "SPY",
        "rebalance_freq": "YEARLY",
        "allocations": [
            {"ticker": "VOO", "weight": 90.0, "rationale": "연 보수 0.03% 미국 S&P 500 우량 기업 장기 보유"},
            {"ticker": "SHY", "weight": 10.0, "rationale": "시장 급락기 생활비·리밸런싱 버퍼용 미국 단기국채"},
        ],
    },
    {
        "key": "permanent-4x25",
        "name": "해리 브라운 영구 포트폴리오 (4×25%)",
        "guru_or_theme": "해리 브라운",
        "tags": ["영구포트폴리오", "대가전략", "초안정", "금25%", "위기방어"],
        "goal": "BALANCED",
        "risk_level": "CONSERVATIVE",
        "expected_mdd_hint": 11.0,
        "description": "주식·장기국채·금·단기현금을 25%씩 균등 배분하여 어떤 경제 위기에서도 극단적 손실을 피하는 초안정 전략",
        "base_currency": "USD",
        "benchmark": "SPY",
        "rebalance_freq": "BAND_5",
        "allocations": [
            {"ticker": "SPY", "weight": 25.0, "rationale": "호황기 수익 담당 (S&P 500)"},
            {"ticker": "TLT", "weight": 25.0, "rationale": "불황·금리 인하기 방어 (장기국채)"},
            {"ticker": "GLD", "weight": 25.0, "rationale": "인플레이션·통화 위기 방어 (금)"},
            {"ticker": "SHY", "weight": 25.0, "rationale": "긴축기 원금 보존 및 리밸런싱 실탄 (단기국채)"},
        ],
    },
    {
        "key": "bogleheads-three-fund",
        "name": "존 보글 3-Fund 글로벌 표준 포트폴리오",
        "guru_or_theme": "존 보글 (Bogleheads)",
        "tags": ["보글헤드", "대가전략", "3펀드", "글로벌분산", "초저보수"],
        "goal": "BALANCED",
        "risk_level": "MODERATE",
        "expected_mdd_hint": 17.0,
        "description": "미국 전체 주식(VTI)·해외 전체 주식(VXUS)·미국 종합채권(BND) 단 3개의 초저보수 인덱스 ETF로 전 세계 자본시장을 소유하는 정석",
        "base_currency": "USD",
        "benchmark": "SPY",
        "rebalance_freq": "YEARLY",
        "allocations": [
            {"ticker": "VTI", "weight": 45.0, "rationale": "미국 대·중·소형 전체 주식시장"},
            {"ticker": "VXUS", "weight": 20.0, "rationale": "미국 외 선진국·신흥국 글로벌 분산"},
            {"ticker": "BND", "weight": 35.0, "rationale": "미국 투자등급 종합채권 안정성"},
        ],
    },
    {
        "key": "growth-dividend-barbell",
        "name": "미국 성장·배당·안전자산 트리오 (QQQ+SCHD)",
        "guru_or_theme": "서학개미 실전 베스트",
        "tags": ["QQQ", "SCHD", "미국직투", "성장+배당", "인기조합"],
        "goal": "BALANCED",
        "risk_level": "MODERATE",
        "expected_mdd_hint": 16.0,
        "description": "나스닥 100의 자본 성장과 SCHD의 배당성장 현금흐름에 중기국채·금을 결합해 수익과 방어를 모두 잡는 실전 인기 조합",
        "base_currency": "USD",
        "benchmark": "SPY",
        "rebalance_freq": "QUARTERLY",
        "allocations": [
            {"ticker": "QQQ", "weight": 35.0, "rationale": "미국 빅테크·AI 혁신 주도 성장 동력"},
            {"ticker": "SCHD", "weight": 35.0, "rationale": "가치·배당성장주로 기술주 조정기 방어 및 배당 증액"},
            {"ticker": "IEF", "weight": 20.0, "rationale": "주식 급락 시 리밸런싱 재원이 되는 미국 중기 국채"},
            {"ticker": "GLD", "weight": 10.0, "rationale": "지정학 위기 및 달러 실질가치 하락 헤지"},
        ],
    },
    {
        "key": "us-monthly-income-pipeline",
        "name": "미국 고배당·월배당 은퇴 현금흐름 파이프라인",
        "guru_or_theme": "은퇴 현금흐름 특화",
        "tags": ["월배당", "은퇴현금흐름", "SCHD", "JEPI", "리얼티인컴", "고배당"],
        "goal": "DIVIDEND",
        "risk_level": "MODERATE",
        "expected_mdd_hint": 15.0,
        "description": "배당성장(SCHD)을 뼈대로 커버드콜 월배당(JEPI·JEPQ), 월배당 리츠(O), 초단기 국채(SGOV)를 결합해 연 5%대 현금흐름을 추구",
        "base_currency": "USD",
        "benchmark": "SPY",
        "rebalance_freq": "QUARTERLY",
        "allocations": [
            {"ticker": "SCHD", "weight": 35.0, "rationale": "물가상승을 이기는 장기 배당성장 코어"},
            {"ticker": "JEPI", "weight": 20.0, "rationale": "저변동 대형주 기반 연 7%대 월 분배금"},
            {"ticker": "JEPQ", "weight": 15.0, "rationale": "나스닥 프리미엄 기반 고배당 월 인컴"},
            {"ticker": "O", "weight": 15.0, "rationale": "리얼티인컴 — 미국 대표 월배당 상업용 리츠"},
            {"ticker": "SGOV", "weight": 15.0, "rationale": "초단기 국채 월 이자 및 원금 변동성 축소"},
        ],
    },
    {
        "key": "us-nasdaq-treasury-barbell",
        "name": "나스닥·장기국채·금 60/30/10 바벨 전략",
        "guru_or_theme": "모멘텀 + 위기 헤지 바벨",
        "tags": ["바벨전략", "QQQ", "TLT", "역상관리밸런싱", "적극성장"],
        "goal": "GROWTH",
        "risk_level": "AGGRESSIVE",
        "expected_mdd_hint": 24.0,
        "description": "고성장 나스닥 100과 경기침체기 강하게 반등하는 20년 이상 미국 장기국채·금을 분기마다 리밸런싱하여 변동성을 수익으로 전환",
        "base_currency": "USD",
        "benchmark": "QQQ",
        "rebalance_freq": "QUARTERLY",
        "allocations": [
            {"ticker": "QQQ", "weight": 60.0, "rationale": "기술주 강세장 초과수익 엔진"},
            {"ticker": "TLT", "weight": 30.0, "rationale": "경기 침체·금리 인하기 강력한 역상관 쿠션"},
            {"ticker": "GLD", "weight": 10.0, "rationale": "인플레이션·화폐가치 하락 보완"},
        ],
    },
    {
        "key": "classic-global-60-40",
        "name": "글로벌 60/40 기관투자가 표준 균형형",
        "guru_or_theme": "글로벌 연기금 벤치마크",
        "tags": ["60/40", "연기금표준", "글로벌균형", "VOO", "채권분산"],
        "goal": "BALANCED",
        "risk_level": "MODERATE",
        "expected_mdd_hint": 15.0,
        "description": "미국·해외 주식 60%와 종합채권·단기채 40%로 구성된 글로벌 기관투자가 표준 벤치마크 전략",
        "base_currency": "USD",
        "benchmark": "SPY",
        "rebalance_freq": "QUARTERLY",
        "allocations": [
            {"ticker": "VOO", "weight": 45.0, "rationale": "미국 대형 우량주 코어"},
            {"ticker": "VXUS", "weight": 15.0, "rationale": "미국 외 선진·신흥국 지역 분산"},
            {"ticker": "BND", "weight": 30.0, "rationale": "미국 투자등급 종합 채권 이자 수익 및 변동성 축소"},
            {"ticker": "SGOV", "weight": 10.0, "rationale": "초단기 국채 유동성 버퍼"},
        ],
    },
    {
        "key": "kr-max-return-nasdaq-single",
        "name": "TIGER 미국나스닥100 단일 ETF 100% 올인 (연금·ISA)",
        "guru_or_theme": "단일 ETF 100% 집중",
        "tags": ["수익률위주", "단일ETF올인", "나스닥100", "연금저축", "ISA", "초고성장"],
        "goal": "GROWTH",
        "risk_level": "MAX_RETURN",
        "expected_mdd_hint": 35.0,
        "description": "ETF 자체가 이미 혁신 기업 100개로 분산된 완결형 바스켓이므로, 겹치는 다른 ETF로 또 쪼개지 않고 단일 고성장 ETF 1종목에 100% 집중 적립",
        "base_currency": "KRW",
        "benchmark": "360750",
        "rebalance_freq": "NONE",
        "allocations": [
            {"ticker": "133690", "weight": 100.0, "rationale": "중복 ETF 분할 없이 나스닥 100 단일 ETF 100% 순수 복리 적립"},
        ],
    },
    {
        "key": "kr-max-return-tech10-single",
        "name": "TIGER 미국테크TOP10 단일 ETF 100% 올인 (연금·ISA)",
        "guru_or_theme": "단일 ETF 100% 집중",
        "tags": ["수익률위주", "단일ETF올인", "빅테크집중", "연금저축", "ISA", "초고성장"],
        "goal": "GROWTH",
        "risk_level": "MAX_RETURN",
        "expected_mdd_hint": 40.0,
        "description": "S&P500·나스닥과 중복 편입하지 않고, 미국 빅테크 상위 10개 기업만 압축한 단일 ETF 1종목에 100% 집중하여 최고 수익률을 추구",
        "base_currency": "KRW",
        "benchmark": "360750",
        "rebalance_freq": "NONE",
        "allocations": [
            {"ticker": "381180", "weight": 100.0, "rationale": "미국 빅테크 TOP10 압축 ETF 단 1종목 100% 집중"},
        ],
    },
    {
        "key": "us-max-return-qqq-single",
        "name": "미국 QQQ(나스닥 100) 단일 ETF 100% 올인",
        "guru_or_theme": "단일 ETF 100% 집중",
        "tags": ["수익률위주", "단일ETF올인", "미국직투", "QQQ", "나스닥100", "초고성장"],
        "goal": "GROWTH",
        "risk_level": "MAX_RETURN",
        "expected_mdd_hint": 35.0,
        "description": "이미 100개 기술 우량주로 분산된 QQQ를 다른 ETF나 개별주와 중복 분할하지 않고 단일 ETF 1종목만으로 장기 복리를 극대화",
        "base_currency": "USD",
        "benchmark": "SPY",
        "rebalance_freq": "NONE",
        "allocations": [
            {"ticker": "QQQ", "weight": 100.0, "rationale": "나스닥 100 대표 ETF 단 1종목 100% 장기 보유"},
        ],
    },
    {
        "key": "us-max-return-direct-stocks",
        "name": "미국 AI·빅테크 순수 개별주 4선 직접 집중 (ETF 0%)",
        "guru_or_theme": "순수 개별주 직접 투자",
        "tags": ["수익률위주", "순수개별주", "ETF없음", "AI반도체", "미국직투", "NVDA", "초고성장"],
        "goal": "GROWTH",
        "risk_level": "MAX_RETURN",
        "expected_mdd_hint": 44.0,
        "description": "ETF를 아예 섞지 않고(운용보수 0%, 지수 내 하위 종목 배제) 엔비디아·마이크로소프트·알파벳·아마존 핵심 AI 주도주 4종목만 직접 보유",
        "base_currency": "USD",
        "benchmark": "QQQ",
        "rebalance_freq": "YEARLY",
        "allocations": [
            {"ticker": "NVDA", "weight": 30.0, "rationale": "AI 가속기·데이터센터 독점적 성장 리더 (개별주 직접 보유)"},
            {"ticker": "MSFT", "weight": 25.0, "rationale": "엔터프라이즈 AI·클라우드 플랫폼 주도주"},
            {"ticker": "GOOGL", "weight": 25.0, "rationale": "AI 인프라·검색·유튜브 독보적 현금창출력"},
            {"ticker": "AMZN", "weight": 20.0, "rationale": "AWS 클라우드·북미 커머스 이익 레버리지"},
        ],
    },
]


def normalize_ticker(raw: str) -> str:
    cleaned = raw.strip().upper()
    if cleaned.endswith(".KS") or cleaned.endswith(".KQ"):
        code = cleaned.rsplit(".", 1)[0]
        if re.fullmatch(r"\d{6}", code):
            return code
    if cleaned.startswith("A") and re.fullmatch(r"A\d{6}", cleaned):
        return cleaned[1:]
    return cleaned


def infer_instrument(ticker: str, name: str = "") -> InstrumentInfo:
    norm = normalize_ticker(ticker)
    if norm in CATALOG_BY_TICKER:
        info = CATALOG_BY_TICKER[norm]
        if name and not info.name:
            return info.model_copy(update={"name": name})
        return info

    is_kr = bool(re.fullmatch(r"\d{6}", norm))
    return InstrumentInfo(
        ticker=norm,
        name=name or norm,
        market="KR" if is_kr else "US",
        currency="KRW" if is_kr else "USD",
        asset_class="KR_EQUITY" if is_kr else "US_EQUITY",
    )


def enrich_allocation(item: AllocationItem) -> AllocationItem:
    info = infer_instrument(item.ticker, item.name)
    return AllocationItem(
        ticker=info.ticker,
        name=item.name or info.name,
        market=info.market,
        currency=info.currency,
        asset_class=item.asset_class if item.ticker.upper() not in CATALOG_BY_TICKER and item.asset_class != "US_EQUITY" else info.asset_class,
        weight=round(float(item.weight), 2),
        rationale=item.rationale or info.description,
    )


def get_presets() -> list[PortfolioRecord]:
    records: list[PortfolioRecord] = []
    for idx, p in enumerate(PRESET_PORTFOLIOS, start=1):
        allocs = [enrich_allocation(AllocationItem(**a)) for a in p["allocations"]]
        records.append(
            PortfolioRecord(
                id=-idx,
                name=p["name"],
                description=p["description"],
                base_currency=p["base_currency"],
                benchmark=p["benchmark"],
                rebalance_freq=p["rebalance_freq"],
                allocations=allocs,
            )
        )
    return records
