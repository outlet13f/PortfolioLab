from __future__ import annotations

import argparse
import os
import webbrowser
from threading import Timer

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description="PortfolioLab — AI 보조 한·미 주식·ETF 포트폴리오 설계 & 대시보드")
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"), help="바인딩 호스트 (기본값: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8765")), help="바인딩 포트 (기본값: 8765)")
    parser.add_argument("--open", action="store_true", help="실행 시 기본 브라우저에서 대시보드 자동 열기")
    parser.add_argument("--reload", action="store_true", help="개발용 코드 변경 자동 리로드")
    args = parser.parse_args()

    url = f"http://{args.host}:{args.port}"
    print(f"🚀 PortfolioLab 로컬 웹 대시보드 시작: {url}")
    if args.open:
        Timer(1.0, lambda: webbrowser.open(url)).start()

    uvicorn.run("portfoliolab.api:app", host=args.host, port=args.port, reload=args.reload)


if __name__ == "__main__":
    main()
