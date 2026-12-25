#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""图片配对工具 · WebUI 入口。

启动本地服务并在默认浏览器打开配对台；按 Ctrl+C 退出。

    python main.py                 # 默认 http://127.0.0.1:8767
    python main.py --port 9000
    python main.py --no-browser    # 不自动开浏览器
    python main.py --host 0.0.0.0  # 允许局域网访问（注意文件删除/覆盖权限）
"""

from __future__ import annotations

import argparse
import logging
import os
import socket
import sys
import threading
import time
import webbrowser

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from config import APP_NAME, DEFAULT_HOST, DEFAULT_PORT  # noqa: E402


def _port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if os.name != "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
            return True
        except OSError:
            return False


def _pick_port(host: str, preferred: int) -> int:
    for port in range(preferred, preferred + 40):
        if _port_free(host, port):
            return port
    raise SystemExit(f"端口 {preferred}–{preferred + 39} 都被占用，请用 --port 指定其它端口")


def main() -> None:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} WebUI")
    parser.add_argument("--host", default=DEFAULT_HOST, help=f"监听地址，默认仅本机 {DEFAULT_HOST}")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"监听端口，默认 {DEFAULT_PORT}")
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)s  %(message)s", datefmt="%H:%M:%S")
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    port = _pick_port(args.host, args.port)
    display_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
    url = f"http://{display_host}:{port}/"

    from server import app

    print()
    print(f"  {APP_NAME} · WebUI")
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

    import uvicorn

    try:
        uvicorn.run(app, host=args.host, port=port, log_level="warning", access_log=False)
    except KeyboardInterrupt:
        pass
    finally:
        print("\n已退出图片配对工具。")


if __name__ == "__main__":
    main()