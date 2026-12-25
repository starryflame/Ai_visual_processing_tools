"""AI 视觉处理工具集 · 启动器 WebUI 的 FastAPI 服务与 API。"""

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
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import jobs, webtools
from .config import PROJECT_ROOT, TOOLS_CONFIG, USAGE_FILE

BASE_DIR = Path(__file__).resolve().parent
WEBUI_DIR = BASE_DIR / "webui"

APP_ID = "toolkit-launcher"
APP_VERSION = "3.0"

app = FastAPI(title="AI 视觉处理工具集 · 启动器", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=str(WEBUI_DIR)), name="static")

# 子进程与控制台解绑：启动器由 .bat 拉起并常驻控制台窗口，
# 关闭网页不会影响已启动的工具；GUI 工具不创建控制台，CLI 工具给独立控制台。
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
def ok(**payload: Any) -> JSONResponse:
    payload.setdefault("ok", True)
    return JSONResponse(payload)


def fail(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"ok": False, "error": message}, status_code=status)


async def body(request: Request) -> dict:
    try:
        data = await request.json()
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


@app.middleware("http")
async def _no_store(request: Request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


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


def _bump_usage(rel_path: str) -> int:
    with _usage_lock:
        usage = load_usage()
        usage[rel_path] = usage.get(rel_path, 0) + 1
        save_usage(usage)
        return usage[rel_path]


# --------------------------------------------------------------------------- #
# 页面与基础接口
# --------------------------------------------------------------------------- #
def _page(name: str) -> FileResponse:
    return FileResponse(
        str(WEBUI_DIR / name),
        media_type="text/html; charset=utf-8",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/")
def index():
    return _page("index.html")


@app.get("/t/{tool_id}")
def tool_page(tool_id: str):
    if webtools.get(tool_id) is None:
        raise HTTPException(status_code=404, detail="未知的 Web 工具")
    return _page("tool.html")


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
                    "webTool": webtools.tool_id_for_path(rel_path),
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
# 启动工具（有状态：GUI / CLI / 独立 HTML 页面）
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
async def api_launch(request: Request):
    payload = await body(request)
    rel_path = str(payload.get("path", "")).strip()
    if not rel_path or rel_path not in TOOL_INDEX:
        return fail("未知的工具：不在工具清单中", 404)

    _cat, tool = TOOL_INDEX[rel_path]
    tool_path = PROJECT_ROOT / rel_path
    if not tool_path.exists():
        return fail(f"工具文件不存在：{tool_path}", 404)

    used = _bump_usage(rel_path)
    try:
        if tool_path.suffix.lower() == ".html":
            _open_html(tool_path)
        else:
            _spawn_python(tool, tool_path)
    except Exception as exc:
        return fail(f"启动失败：{exc}", 500)

    return ok(name=tool["name"], path=rel_path, usage=used)


# --------------------------------------------------------------------------- #
# Web 工具（无状态纯脚本）：元信息、运行、任务查询/取消、记录访问
# --------------------------------------------------------------------------- #
@app.get("/api/webtools/{tool_id}")
def api_webtool_meta(tool_id: str):
    tool = webtools.get(tool_id)
    if tool is None:
        return fail(f"未知的 Web 工具：{tool_id}", 404)
    return ok(tool=webtools.public_meta(tool))


@app.post("/api/webtools/{tool_id}/visit")
def api_webtool_visit(tool_id: str):
    tool = webtools.get(tool_id)
    if tool is None:
        return fail(f"未知的 Web 工具：{tool_id}", 404)
    used = _bump_usage(tool["path"])
    return ok(id=tool_id, usage=used)


@app.post("/api/webtools/{tool_id}/run")
async def api_webtool_run(tool_id: str, request: Request):
    tool = webtools.get(tool_id)
    if tool is None:
        return fail(f"未知的 Web 工具：{tool_id}", 404)
    if not (PROJECT_ROOT / tool["path"]).exists():
        return fail(f"工具脚本不存在：{tool['path']}", 404)

    payload = await body(request)
    clean, error = webtools.normalize_params(tool, payload.get("params"))
    if error:
        return fail(error, 400)
    job = jobs.submit_job(tool, clean)  # type: ignore[arg-type]
    return ok(job=job.snapshot())


@app.get("/api/jobs/{job_id}")
def api_job(job_id: str):
    job = jobs.get_job(job_id)
    if job is None:
        return fail("任务不存在或已过期", 404)
    return ok(job=job.snapshot())


@app.post("/api/jobs/{job_id}/cancel")
def api_job_cancel(job_id: str):
    job = jobs.cancel_job(job_id)
    if job is None:
        return fail("任务不存在或已过期", 404)
    return ok(job=job.snapshot())


# --------------------------------------------------------------------------- #
# 本机路径选择对话框（后端弹 Windows 原生对话框）
# --------------------------------------------------------------------------- #
_DIALOG_CODE = r"""
import sys
import tkinter as tk
from tkinter import filedialog

mode = sys.argv[1] if len(sys.argv) > 1 else "dir"
title = sys.argv[2] if len(sys.argv) > 2 else ""

root = tk.Tk()
root.withdraw()
try:
    root.attributes("-topmost", True)
    root.update()
except Exception:
    pass

if mode == "file":
    path = filedialog.askopenfilename(parent=root, title=title or "选择文件")
else:
    path = filedialog.askdirectory(parent=root, title=title or "选择文件夹", mustexist=True)

try:
    root.destroy()
except Exception:
    pass

sys.stdout.write(path or "")
"""


def _run_dialog(mode: str, title: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", _DIALOG_CODE, mode, title],
        capture_output=True,
        timeout=300,
        creationflags=CREATE_NO_WINDOW,
    )


@app.post("/api/dialog/pick")
async def api_dialog_pick(request: Request):
    payload = await body(request)
    mode = str(payload.get("mode", "dir")).strip().lower()
    if mode not in ("dir", "file"):
        return fail("mode 只能是 dir 或 file")
    title = str(payload.get("title", "") or "")
    try:
        from starlette.concurrency import run_in_threadpool

        result = await run_in_threadpool(_run_dialog, mode, title)
    except subprocess.TimeoutExpired:
        return fail("对话框等待超时，请重试", 408)
    except Exception as exc:
        return fail(f"无法打开系统对话框：{exc}", 500)

    out = (result.stdout or b"").decode("utf-8", errors="replace").strip()
    if result.returncode != 0 and not out:
        err = (result.stderr or b"").decode("utf-8", errors="replace").strip().splitlines()
        return fail(f"无法打开系统对话框：{err[-1] if err else '未知错误'}", 500)
    return ok(path=out, cancelled=not out)


# --------------------------------------------------------------------------- #
# 退出本地服务
# --------------------------------------------------------------------------- #
@app.post("/api/shutdown")
def api_shutdown():
    """由网页右上角「退出」调用：先取消运行中的 Web 工具任务，再结束本地服务。"""
    jobs.cancel_all_jobs()

    def _exit_soon():
        time.sleep(0.45)  # 留出时间把响应发回浏览器
        os._exit(0)

    threading.Thread(target=_exit_soon, daemon=True).start()
    return ok(message="服务已停止")


# --------------------------------------------------------------------------- #
# 兜底异常：返回 JSON，方便前端统一提示
# --------------------------------------------------------------------------- #
@app.exception_handler(StarletteHTTPException)
async def _handle_http_exc(request: Request, exc: StarletteHTTPException):
    return JSONResponse(
        {"ok": False, "error": str(exc.detail)},
        status_code=exc.status_code,
        headers=getattr(exc, "headers", None),
    )


@app.exception_handler(RequestValidationError)
async def _handle_validation_exc(request: Request, exc: RequestValidationError):
    return JSONResponse({"ok": False, "error": "请求参数格式不正确"}, status_code=422)


@app.exception_handler(Exception)
async def _handle_unexpected(request: Request, exc: Exception):
    detail = traceback.format_exc()
    print(f"[启动器] 未处理的异常：{exc}\n{detail}", file=sys.stderr)
    return JSONResponse({"ok": False, "error": f"服务内部错误：{exc}"}, status_code=500)