"""AI 视觉处理工具集 · 启动器 WebUI 的 Flask 服务与 API。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

from .config import PROJECT_ROOT, TOOLS_CONFIG, USAGE_FILE

BASE_DIR = Path(__file__).resolve().parent
WEBUI_DIR = BASE_DIR / "webui"

APP_ID = "toolkit-launcher"
APP_VERSION = "2.0"

app = Flask(__name__, static_folder=str(WEBUI_DIR), static_url_path="/static")
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0
app.json.ensure_ascii = False

# 子进程与控制台解绑：启动器由 .bat 拉起并常驻控制台窗口，
# 关闭网页不会影响已启动的工具；GUI 工具不创建控制台，CLI / 网页应用给独立控制台。
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CREATE_NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)

_usage_lock = threading.Lock()

# 工具索引：相对路径 -> (分类, 工具配置)
TOOL_INDEX: dict[str, tuple[str, dict]] = {}
for _cat, _items in TOOLS_CONFIG.items():
    for _tool in _items:
        TOOL_INDEX[_tool["path"]] = (_cat, _tool)


# --------------------------------------------------------------------------- #
# 响应辅助
# --------------------------------------------------------------------------- #
def ok(**payload):
    payload.setdefault("ok", True)
    return jsonify(payload)


def fail(message: str, status: int = 400):
    return jsonify({"ok": False, "error": message}), status


def body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


# --------------------------------------------------------------------------- #
# 启动次数记录（排序依据）
# --------------------------------------------------------------------------- #
def load_usage() -> dict[str, int]:
    """读取各工具的启动次数，文件不存在或损坏时当作没有记录。"""
    try:
        data = json.loads(USAGE_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {str(k): int(v) for k, v in data.items()}
    except Exception:
        pass
    return {}


def save_usage(usage: dict[str, int]) -> None:
    """写回启动次数，失败不影响工具本身启动。"""
    try:
        USAGE_FILE.write_text(
            json.dumps(usage, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# 页面与基础接口
# --------------------------------------------------------------------------- #
@app.get("/")
def index():
    resp = send_from_directory(WEBUI_DIR, "index.html")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/api/ping")
def api_ping():
    """供入口脚本探测本机是否已有启动器在运行。"""
    return ok(app=APP_ID, version=APP_VERSION)


@app.get("/api/tools")
def api_tools():
    usage = load_usage()
    categories = list(TOOLS_CONFIG.keys())
    tools = []
    for cat, items in TOOLS_CONFIG.items():
        for tool in items:
            rel_path = tool["path"]
            abs_path = PROJECT_ROOT / rel_path
            tools.append(
                {
                    "category": cat,
                    "name": tool["name"],
                    "desc": tool["desc"],
                    "icon": tool.get("icon", "🧰"),
                    "iconColor": tool.get("icon_color", "#C8512F"),
                    "ui": tool.get("ui", "gui"),
                    "path": rel_path,
                    "exists": abs_path.exists(),
                    "usage": usage.get(rel_path, 0),
                }
            )
    return ok(
        app=APP_ID,
        version=APP_VERSION,
        root=str(PROJECT_ROOT),
        categories=categories,
        tools=tools,
        total=len(tools),
    )


# --------------------------------------------------------------------------- #
# 启动工具
# --------------------------------------------------------------------------- #
def _open_html(tool_path: Path) -> None:
    webbrowser.open(tool_path.resolve().as_uri())


def _spawn_python(tool: dict, tool_path: Path) -> None:
    venv_python = tool.get("venv")
    python_exe = (
        venv_python if venv_python and os.path.exists(venv_python) else sys.executable
    )
    ui_type = tool.get("ui", "gui")
    kwargs: dict = {"cwd": str(PROJECT_ROOT)}
    if ui_type in ("cli", "web"):
        # 独立控制台窗口：可看日志、按 Ctrl+C 停止；与启动器解耦
        kwargs["creationflags"] = CREATE_NEW_CONSOLE
    else:
        # GUI 工具不需要控制台；标准流指向 DEVNULL，避免写已关闭的控制台句柄
        kwargs.update(
            {
                "creationflags": CREATE_NO_WINDOW,
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
            }
        )
    subprocess.Popen([python_exe, str(tool_path)], **kwargs)


@app.post("/api/launch")
def api_launch():
    rel_path = str(body().get("path", "")).strip()
    if not rel_path or rel_path not in TOOL_INDEX:
        return fail("未知的工具：不在工具清单中", 404)

    _cat, tool = TOOL_INDEX[rel_path]
    tool_path = PROJECT_ROOT / rel_path
    if not tool_path.exists():
        return fail(f"工具文件不存在：{tool_path}", 404)

    with _usage_lock:
        usage = load_usage()
        usage[rel_path] = usage.get(rel_path, 0) + 1
        save_usage(usage)
        used = usage[rel_path]

    try:
        if tool_path.suffix.lower() == ".html":
            _open_html(tool_path)
        else:
            _spawn_python(tool, tool_path)
    except Exception as exc:
        return fail(f"启动失败：{exc}", 500)

    return ok(name=tool["name"], path=rel_path, usage=used)


# --------------------------------------------------------------------------- #
# 退出本地服务
# --------------------------------------------------------------------------- #
@app.post("/api/shutdown")
def api_shutdown():
    """由网页右上角「退出」调用：结束本地服务（控制台窗口随之关闭）。"""

    def _exit_soon():
        time.sleep(0.45)  # 留出时间把响应发回浏览器
        os._exit(0)

    threading.Thread(target=_exit_soon, daemon=True).start()
    return ok(message="服务已停止")


# --------------------------------------------------------------------------- #
# 兜底异常：返回 JSON，方便前端统一提示
# --------------------------------------------------------------------------- #
@app.errorhandler(Exception)
def _handle_unexpected(exc: Exception):
    detail = traceback.format_exc()
    print(f"[启动器] 未处理的异常：{exc}\n{detail}", file=sys.stderr)
    return fail(f"服务内部错误：{exc}", 500)