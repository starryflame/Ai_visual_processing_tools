#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
图片配对工具 · FastAPI 本地服务

启动方式见 main.py（默认 http://127.0.0.1:8767）。
本模块只做参数解析、并发调度与文件响应，业务逻辑在 core/ 下：
    core/session.py   会话状态（双面板、标记、删除/覆盖、乱序读取）
    core/exporter.py  导出（当前配对 / 一键自动配对批量导出）
    core/thumbs.py    预览缩略图缓存
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from config import APP_ID, APP_NAME, APP_VERSION, WEBUI_DIR
from core import exporter, resolver, thumbs
from core.session import Session, ToolError

session = Session()
app = FastAPI(title=APP_NAME, version=APP_VERSION, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=str(WEBUI_DIR)), name="static")

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def ok(**payload) -> dict:
    payload.setdefault("ok", True)
    return payload


def fail(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"ok": False, "error": message}, status_code=status)


async def body(request: Request) -> dict:
    try:
        data = await request.json()
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


# --------------------------------------------------------------------------- #
# 页面与静态资源
# --------------------------------------------------------------------------- #
@app.get("/")
def index():
    return FileResponse(WEBUI_DIR / "index.html",
                        headers={"Cache-Control": "no-store, must-revalidate"})


@app.get("/favicon.ico")
def favicon():
    return FileResponse(WEBUI_DIR / "favicon.svg", media_type="image/svg+xml")


@app.get("/api/ping")
def api_ping():
    return ok(app=APP_ID, name=APP_NAME, version=APP_VERSION)


@app.get("/api/state")
def api_state():
    return ok(state=session.snapshot())


# --------------------------------------------------------------------------- #
# 文件夹与面板操作
# --------------------------------------------------------------------------- #
@app.post("/api/folder/open")
async def api_folder_open(request: Request):
    data = await body(request)
    message = await run_in_threadpool(
        session.open_folder,
        data.get("folder"),
        str(data.get("side", "auto")),
        bool(data.get("smart", True)),
    )
    return ok(message=message, state=session.snapshot())


@app.post("/api/folder/resolve")
async def api_folder_resolve(request: Request):
    """按名称定位浏览器拖入的文件夹（浏览器拿不到绝对路径，只能拿到名称）。"""
    data = await body(request)
    result = await run_in_threadpool(
        resolver.resolve_by_name,
        session,
        str(data.get("name", "") or ""),
        str(data.get("kind", "dir") or "dir"),
    )
    return ok(resolved=result.get("resolved"), via=result.get("via"), hintDir=result.get("hintDir", ""))


@app.post("/api/folder/refresh")
async def api_folder_refresh(request: Request):
    data = await body(request)
    message = await run_in_threadpool(
        session.refresh, str(data.get("side", "left")), bool(data.get("preserve", False)))
    return ok(message=message, state=session.snapshot())


@app.post("/api/select")
async def api_select(request: Request):
    data = await body(request)
    await run_in_threadpool(session.select, str(data.get("side", "left")), data.get("index", 0))
    return ok(state=session.snapshot())


@app.post("/api/navigate")
async def api_navigate(request: Request):
    data = await body(request)
    await run_in_threadpool(session.navigate, str(data.get("side", "left")), data.get("action"))
    return ok(state=session.snapshot())


@app.post("/api/sync/step")
async def api_sync_step(request: Request):
    data = await body(request)
    message, noop = await run_in_threadpool(session.sync_step, data.get("direction"))
    return ok(message=message, noop=noop, state=session.snapshot())


@app.post("/api/settings")
async def api_settings(request: Request):
    data = await body(request)

    def apply():
        if "exportFolder" in data:
            session.set_export_folder(data.get("exportFolder"))
        if "shuffleRead" in data:
            session.set_shuffle(bool(data.get("shuffleRead")))
        if "onlyMarked" in data:
            with session.lock:
                session.only_marked = bool(data.get("onlyMarked"))
        return session.snapshot()

    state = await run_in_threadpool(apply)
    return ok(state=state)


@app.post("/api/mark")
async def api_mark(request: Request):
    data = await body(request)
    message = await run_in_threadpool(session.toggle_mark, data.get("action"))
    return ok(message=message, state=session.snapshot())


@app.post("/api/delete")
async def api_delete(request: Request):
    data = await body(request)
    message = await run_in_threadpool(session.delete, str(data.get("scope", "both")))
    return ok(message=message, state=session.snapshot())


@app.post("/api/copy-left-to-right")
async def api_copy_left_to_right():
    message = await run_in_threadpool(session.copy_left_to_right)
    return ok(message=message, state=session.snapshot())


@app.post("/api/crop")
async def api_crop(request: Request):
    data = await body(request)

    def apply():
        session.set_crop(data)
        return session.snapshot()

    state = await run_in_threadpool(apply)
    return ok(state=state)


# --------------------------------------------------------------------------- #
# 导出
# --------------------------------------------------------------------------- #
@app.post("/api/export/current")
async def api_export_current(request: Request):
    data = await body(request)
    result = await run_in_threadpool(exporter.export_current, session, data)
    return ok(message=result.get("message", ""), result=result, state=session.snapshot())


@app.post("/api/auto-pair/plan")
async def api_auto_plan():
    plan = await run_in_threadpool(exporter.plan_auto, session)
    return ok(plan=plan)


@app.post("/api/export/auto")
async def api_export_auto(request: Request):
    data = await body(request)
    job = await run_in_threadpool(exporter.start_auto_export, session, data)
    return ok(job=job)


@app.get("/api/export/auto/status")
def api_export_auto_status(jobId: str = ""):
    job = exporter.get_job(jobId)
    if job is None:
        return fail("任务不存在或已过期", 404)
    state = None
    if job.get("status") != "running":
        state = session.snapshot()
    return ok(job=job, state=state)


# --------------------------------------------------------------------------- #
# 图片响应（缩略图 / 原图）
# --------------------------------------------------------------------------- #
@app.get("/api/image/{side}")
def api_image(side: str, i: int = -1, w: int = 0, h: int = 0, full: int = 0):
    path = session.image_path_at(side, i)
    if not path:
        raise HTTPException(status_code=404, detail="图片不存在或尚未选择文件夹")
    if full or (w <= 0 and h <= 0):
        return FileResponse(
            path,
            media_type=thumbs.guess_media_type(path),
            headers={"Cache-Control": "private, max-age=600"},
        )
    try:
        data, media = thumbs.render_thumb(path, w, h)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="图片文件不存在")
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"无法读取图片：{exc}")
    return Response(content=data, media_type=media,
                    headers={"Cache-Control": "private, max-age=3600"})


# --------------------------------------------------------------------------- #
# 本机路径选择对话框（后端弹 Windows 原生对话框）
# --------------------------------------------------------------------------- #
_DIALOG_CODE = r"""
import sys
import tkinter as tk
from tkinter import filedialog

mode = sys.argv[1] if len(sys.argv) > 1 else "dir"
title = sys.argv[2] if len(sys.argv) > 2 else ""
initialdir = sys.argv[3] if len(sys.argv) > 3 else ""

root = tk.Tk()
root.withdraw()
try:
    root.attributes("-topmost", True)
    root.update()
except Exception:
    pass

kwargs = {"parent": root, "title": title or ("选择文件" if mode == "file" else "选择文件夹")}
if initialdir:
    kwargs["initialdir"] = initialdir
if mode == "file":
    path = filedialog.askopenfilename(**kwargs)
else:
    path = filedialog.askdirectory(mustexist=True, **kwargs)

try:
    root.destroy()
except Exception:
    pass

sys.stdout.write(path or "")
"""


def _run_dialog(mode: str, title: str, initialdir: str = "") -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", _DIALOG_CODE, mode, title, initialdir],
        capture_output=True,
        timeout=300,
        creationflags=CREATE_NO_WINDOW,
    )


@app.post("/api/dialog/pick")
async def api_dialog_pick(request: Request):
    data = await body(request)
    mode = str(data.get("mode", "dir")).strip().lower()
    if mode not in ("dir", "file"):
        return fail("mode 只能是 dir 或 file")
    title = str(data.get("title", "") or "")
    initialdir = str(data.get("initialDir", "") or "").strip()
    if initialdir and not os.path.isdir(initialdir):
        initialdir = ""
    try:
        result = await run_in_threadpool(_run_dialog, mode, title, initialdir)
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
async def api_shutdown():
    def _exit_soon():
        time.sleep(0.45)
        os._exit(0)

    threading.Thread(target=_exit_soon, daemon=True).start()
    return ok(message="服务已停止")


# --------------------------------------------------------------------------- #
# 统一异常响应
# --------------------------------------------------------------------------- #
@app.exception_handler(ToolError)
async def _handle_tool_error(_request: Request, exc: ToolError):
    return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


@app.exception_handler(StarletteHTTPException)
async def _handle_http_exc(_request: Request, exc: StarletteHTTPException):
    return JSONResponse({"ok": False, "error": str(exc.detail)}, status_code=exc.status_code,
                        headers=getattr(exc, "headers", None))


@app.exception_handler(RequestValidationError)
async def _handle_validation_exc(_request: Request, _exc: RequestValidationError):
    return JSONResponse({"ok": False, "error": "请求参数格式不正确"}, status_code=422)


@app.exception_handler(Exception)
async def _handle_unexpected(_request: Request, exc: Exception):
    detail = traceback.format_exc()
    print(f"[图片配对] 未处理的异常：{exc}\n{detail}", file=sys.stderr)
    return JSONResponse({"ok": False, "error": f"服务内部错误：{exc}"}, status_code=500)