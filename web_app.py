"""Entry point for the Web Real-Time Switch Screen Translator."""

from __future__ import annotations

import argparse
import threading
import time
import webbrowser

import uvicorn

from core.config import load_settings


def _open_browser_later(url: str) -> None:
    time.sleep(1.2)
    try:
        webbrowser.open(url)
    except Exception:
        pass


def main() -> None:
    settings = load_settings()
    parser = argparse.ArgumentParser(description="Switch Screen Real-Time Translator (Web Mode)")
    parser.add_argument("--host", default=settings.web_host)
    parser.add_argument("--port", type=int, default=settings.web_port)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    url = f"http://{args.host}:{args.port}"
    print(f"[Switch 实时屏幕翻译器 · 网页版] 已启动: {url}")
    if not args.no_browser:
        threading.Thread(target=_open_browser_later, args=(url,), daemon=True).start()

    uvicorn.run("web.server:app", host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
