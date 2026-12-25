#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""AI 视觉处理工具集 · 统一启动器（WebUI 版）入口。

启动本地服务（FastAPI + uvicorn）并在默认浏览器打开工具集主页；按 Ctrl+C 或网页右上角 ⏻ 退出。

    python toolkit_launcher.py                 # 默认 http://127.0.0.1:8770
    python toolkit_launcher.py --port 9000
    python toolkit_launcher.py --no-browser    # 不自动开浏览器
    python toolkit_launcher.py --host 0.0.0.0  # 允许局域网访问（注意：可借本机拉起工具）
"""

from __future__ import annotations

import argparse
import json
import logging
import socket
import sys
import threading
import time
import urllib.request
import webbrowser

DEFAULT_PORT = 8770
APP_ID = "toolkit-launcher"


def _port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
            return True
        except OSError:
            return False


def _existing_launcher(host: str, port: int) -> bool:
    """端口被占用时探测是否就是已运行的启动器，是则直接复用不再另起一份。"""
    probe_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    try:
        with urllib.request.urlopen(
            f"http://{probe_host}:{port}/api/ping", timeout=0.5
        ) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return bool(data.get("ok")) and data.get("app") == APP_ID
    except Exception:
        return False


def _pick_port(host: str, preferred: int) -> int:
    for port in range(preferred, preferred + 40):
        if _port_free(host, port):
            return port
    raise SystemExit(f"端口 {preferred}–{preferred + 39} 都被占用，请用 --port 指定其它端口")


def main() -> None:
    parser = argparse.ArgumentParser(description="AI 视觉处理工具集 · 统一启动器（WebUI）")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，默认仅本机 127.0.0.1")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"监听端口，默认 {DEFAULT_PORT}")
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)s  %(message)s", datefmt="%H:%M:%S")
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    display_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host

    # 已在运行：直接打开已有的启动器页面
    if _existing_launcher(args.host, args.port):
        url = f"http://{display_host}:{args.port}/"
        print(f"启动器已在运行：{url}")
        if not args.no_browser:
            webbrowser.open(url)
        return

    port = _pick_port(args.host, args.port)
    url = f"http://{display_host}:{port}/"

    import uvicorn

    from launcher.server import app  # noqa: E402  （放在参数解析 / 端口检测之后）

    print()
    print("  AI 视觉处理工具集 · 启动器")
    print("  " + "-" * 46)
    print(f"  访问地址 : {url}")
    if args.host in ("0.0.0.0", "::"):
        print("  已监听所有网卡：局域网内设备可访问，请注意数据安全")
    print("  停止服务 : 网页右上角 ⏻ 退出，或在此窗口按 Ctrl+C / 直接关闭本窗口")
    print("  " + "-" * 46)
    print()

    if not args.no_browser:
        def _open():
            time.sleep(0.8)
            try:
                webbrowser.open(url)
            except Exception:
                pass

        threading.Thread(target=_open, daemon=True).start()

    logging.getLogger("uvicorn.error").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    try:
        uvicorn.run(app, host=args.host, port=port, log_level="warning", access_log=False)
    except KeyboardInterrupt:
        pass
    finally:
        print("\n已退出启动器。")


if __name__ == "__main__":
    main()