---
title: PortfolioLab
emoji: 📊
colorFrom: blue
colorTo: green
sdk: docker
app_port: 7860
pinned: false
short_description: KR/US ETF portfolio backtest, simulation & rebalancing
---

# PortfolioLab

**나만의 한·미 주식·ETF 자산배분 포트폴리오 검색·추천 · AI 설계 · 정량 백테스트 · 미래 시뮬레이션 · 실전 리밸런싱 대시보드**

로컬에 설치된 **Gemini CLI**(`gemini`) 및 **Claude CLI**(`claude`)를 활용해 별도 유료 API 키 설정 없이 맞춤형 포트폴리오 초안을 설계하고, 실제 과거 시장 시세(네이버 금융 / Yahoo Finance + SQLite 로컬 캐시)와 원/달러 환율(`USD/KRW`)을 반영해 정량 백테스트, 몬테카를로 미래 시뮬레이션, 리밸런싱 주문표를 계산하는 로컬 웹 애플리케이션입니다.

## 주요 기능

1. **포트폴리오 통합 검색 & 내 성향 맞춤 추천 (14종 검증 전략 라이브러리)**
   - 투자 계좌(`일반` / `연금저축` / `ISA` / **`퇴직연금 IRP 안전자산 30% 규정`**), 투자 목적, 위험 성향, 허용 낙폭(MDD), 배당 선호도 기반 **매칭도(%) 점수 및 TOP 3 실시간 추천**
   - 투자 대가 전략(레이 달리오 올웨더, 워런 버핏 90/10, 존 보글 3-Fund, 해리 브라운 영구 포트폴리오 등) 및 한국 절세계좌 특화 전략 + 내 저장 포트폴리오 키워드·티커·필터 통합 검색
2. **AI 포트폴리오 아키텍트 & 대화형 인터뷰 (서버 배포 시 접속자 PC CLI 연동 지원)**
   - 로컬 **`Gemini CLI`** (`gemini-3-flash`, `gemini-3-pro`, `gemini-2.5-pro` 등 모델 선택 지원) 및 **`Claude CLI`** (`sonnet`, `opus`, `haiku` 등 모델 선택 지원) 연동 + 오프라인 정량 규칙 엔진 자동 Fallback
   - **원격 배포 환경 내 PC CLI 연동**: 서버(Render, Hugging Face Spaces 등)에 유료 API 키 없이 배포한 상태에서도 접속자가 **`curl -fsSL <배포URL>/bridge.py | python3`** 한 줄로 본인 PC의 CLI를 실시간 연결(`127.0.0.1` 자동 감지 및 6자리 페어링 릴레이 동시 지원)하거나, **터미널 명령어 복사·결과 붙여넣기 모드**로 무료 설계 가능
   - 제안된 모든 포트폴리오에 실제 과거 시세 백테스트 지표(CAGR, MDD, Sharpe, 예상 배당수익률) 자동 검증·첨부
3. **실시간 비중 편집 & 정량 백테스트 대시보드**
   - 한국(6자리 종목코드)·미국 티커 통합 검색, 비중 슬라이더(특정 종목 잠금 `Lock` + `100%` 자동 정규화)
   - 원화(`원` / `만원` / `억원`) 및 달러(`USD $` / `천 달러 $K`) 자금 단위 실시간 전환 및 환율 연동
   - 1클릭 정량 최적화: `동일 비중`, `변동성 역가중`, `최소 변동성(Min-Vol)`, `최대 샤프(Max-Sharpe)`
   - 거치식 + 월 적립식(DCA), 시간가중수익률(TWR) 기반 누적 수익률·낙폭(Drawdown)·연도별 수익률·상관관계 히트맵
4. **보유 자산 연동 & 실전 리밸런싱 주문표**
   - 직접 입력 또는 증권사 잔고 CSV 업로드 (`UTF-8` / `CP949` 자동 인식)
   - 실시간 `USD/KRW` 환율 반영 **표준 매수·매도 리밸런싱** 및 **무매도(신규 입금액 전용) 리밸런싱** 정수 주수 계산
5. **다중 미래 예상 시뮬레이션 비교 & 은퇴 인출(FIRE) 분석 (각 1,000회 확률 경로)**
   - **4종 예측 모델 동시 비교**: ① **정규분포 몬테카를로(평균회귀 보정)** · ② **역사적 블록 부트스트랩(장기 프록시 연장 및 연속 하락 군집 반영)** · ③ **팻테일·위기 국면전환(Regime-Switching + Student-t 블랙스완 반영)** · ④ **초반 대폭락 스트레스(투자 직후 위기 순서 리스크 검증)**
   - 보수적(P10) ~ 기대 중앙값(P50) ~ 낙관적(P90) 분포, 경로 내 중간/최악 최대낙폭(MDD), 물가상승 반영 실질가치, 목표 자산 달성 확률 및 예상 월 배당금 나란히 비교
   - **은퇴 인출(FIRE) 생애주기 시뮬레이션**: 적립 종료 후 매월 목표 생활비(물가연동 실질 구매력 기준) 인출 시 모델별 자산 비고갈 생존 확률 및 90% 생존 안전 월 인출 한도 역산
   - 투자 계획서 HTML / PDF 인쇄 · Markdown(`.md`) 및 리밸런싱 주문표 CSV 내보내기

## 빠른 실행 방법

```bash
# 1. Python 가상환경 및 패키지 설치 (uv 사용)
uv sync --extra dev

# 2. 로컬 웹 대시보드 서버 실행 (기본 http://127.0.0.1:8765)
uv run portfoliolab --open

# (선택) 프론트엔드 코드 수정 시 재빌드
cd frontend && npm install && npm run build && cd ..
```

## Hugging Face Spaces 무료 배포

이 저장소는 Docker Space로 바로 배포할 수 있습니다 (`Dockerfile`, 포트 `7860`).

1. [huggingface.co/new-space](https://huggingface.co/new-space)에서 **SDK: Docker → Blank**, 하드웨어 **CPU basic (Free)** 으로 `PortfolioLab` Space를 만듭니다.
2. [Access Tokens](https://huggingface.co/settings/tokens)에서 **Write** 권한 토큰을 발급합니다.
3. GitHub 저장소에 토큰과 Space 이름을 등록합니다.
   ```bash
   gh secret set HF_TOKEN            # 발급한 토큰 붙여넣기
   gh variable set HF_SPACE --body "<HF사용자명>/PortfolioLab"
   gh workflow run "Sync to Hugging Face Space"
   ```
4. 이후 `main` 브랜치에 push할 때마다 Space에 자동 배포됩니다.

**선택 설정 (Space → Settings)**
- `GEMINI_API_KEY` Secret: 클라우드에서 AI 설계를 Gemini API로 실행합니다. 없으면 내장 정량 규칙 엔진이 자동으로 동작합니다.
- Persistent Storage: 켜면 `/data/portfoliolab.db`에 저장 목록과 시세 캐시가 유지됩니다. 끄면 재시작할 때 초기화됩니다.

## Render 무료 배포

같은 `Dockerfile`과 `render.yaml` Blueprint로 Render 무료 Web Service에 배포할 수 있습니다. 포트는 Render가 넣어 주는 `PORT`를 따릅니다.

1. [dashboard.render.com](https://dashboard.render.com)에 GitHub 계정으로 로그인합니다.
2. **New → Blueprint**에서 이 저장소를 연결하면 `render.yaml`대로 `portfoliolab` 서비스가 만들어집니다.
3. 입력 창에 `GEMINI_API_KEY`를 넣습니다. 비워 두면 내장 정량 규칙 엔진이 동작합니다.
4. 이후 `main` 브랜치에 push할 때마다 자동으로 다시 배포됩니다. 헬스 체크 경로는 `/api/health`입니다.

**무료 플랜 참고**
- 15분 동안 요청이 없으면 잠들고, 다음 접속 때 깨어나는 데 30~60초 정도 걸립니다.
- 디스크가 유지되지 않아 저장 목록과 시세 캐시는 재배포하거나 재시작하면 초기화됩니다.

## 테스트 및 코드 검사

```bash
uv run pytest
uv run ruff check src tests
```
