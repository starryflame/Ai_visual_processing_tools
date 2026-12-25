#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
批量动漫转写实 · 网页版（控制台 + 对比查看器）

把原桌面版与局域网查看器的全部功能集成到浏览器：选择输入/输出文件夹、
提示词与预设、工作流 / LoRA / 步数 /
缩放 / 分辨率 / 起始索引、开始 / 暂停 / 继续 / 停止、进度与日志、实时双图预览，
以及全部对比组浏览功能。

处理核心位于 anime2real_core.py（不依赖 tkinter），网页服务与前端在
tools/comfyui 下运行。参数沿用原桌面版文件格式：
    batch_anime2real_state.json   全部界面参数 + 断点（原子写入）
    prompt_presets.json           提示词预设
    viewer_state.json             上次浏览的对比图根目录

批处理任务在服务端只有一个实例，多个浏览器会共享同一个运行状态；
只读浏览互不影响，开始/暂停/停止会对同一个任务生效。

输出目录结构：
    output/control/<原名>             原图副本（保留原扩展名）
    output/target/<主文件名>.<扩展名>   ComfyUI 生成的图片（原样写入字节）

浏览历史对比图时可以点「⏭ 重生成」，把当前原图插入待执行列表：
运行中排到当前图片之后优先处理，空闲时立即启动；结果直接覆盖该
对比组原有的 target 图。插队运行不改动主批次的断点。

用法:
    python batch_anime2real_viewer.py [--port 8765] [--no-browser]
                                     [--comfy 127.0.0.1:8188]
                                     [--host 0.0.0.0] [--http-log]

Web 框架为 FastAPI（Uvicorn 启动）。启动后浏览器访问 /docs 可查看
自动生成的接口文档并直接调试；原 Flask 版完整备份在
tools/comfyui/backups/flask_20261216/，需要回退时覆盖回来即可。

从启动器启动时会保留控制台窗口：显示启动信息与批处理日志，
按 Ctrl+C 或关闭窗口即可停止服务。HTTP 轮询日志默认关闭。

平板/手机连同一 Wi-Fi 后，浏览器访问 http://<本机局域网IP>:8765
(如无法访问,请检查 Windows 防火墙是否放行 Python)

环境变量（一般用于测试或自定义部署）:
    ANIME2REAL_STATE_FILE         覆盖参数状态文件路径
    ANIME2REAL_PRESETS_FILE       覆盖提示词预设文件路径
    ANIME2REAL_KEYWORD_PRESETS_FILE 覆盖重生成弹窗追加词预设文件路径
    ANIME2REAL_VIEWER_STATE_FILE  覆盖查看器状态文件路径
    ANIME2REAL_MODELS_ROOT        覆盖模型根目录（默认 J:\\models）
    ANIME2REAL_COMFY              ComfyUI 地址（同 --comfy）
    ANIME2REAL_DEFAULT_OUTPUT_ROOT 输出文件夹留空时的默认根目录
                                  （默认 J:\\save\\现实\\test，用输入文件夹同名作子目录）
    ANIME2REAL_THUMB_CACHE        缩略图缓存目录（默认 <项目>/.cache/thumbs）
    ANIME2REAL_THUMB_WORKERS      缩略图并发解码路数（默认 CPU 核数的一半）
    ANIME2REAL_THUMB_TTL_DAYS     缩略图保留天数（默认 7，<=0 不清理）
"""

import argparse
import copy
import errno
import hashlib
import json
import mimetypes
import os
import re
import shutil
import socket
import string
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path

import requests
import uvicorn
from fastapi import APIRouter, Depends, FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

# ComfyUI 处理器、工作流节点映射、预设/状态默认位置统一放在共享核心
# anime2real_core.py（纯处理层，不依赖 tkinter）。
from anime2real_core import (
    ComfyUIBatchProcessor,
    ControlPool,
    DEFAULT_PRESETS,
    INPUT_EXTENSIONS,
    PRESETS_FILE as CORE_PRESETS_FILE,
    STATE_FILE as CORE_STATE_FILE,
    cleanup_staged_inputs,
    list_input_images,
)

# ============================================================
# 常量
# ============================================================
SCRIPT_DIR = Path(__file__).resolve().parent
WEBUI_DIR = SCRIPT_DIR / "webui"

STATE_FILE = Path(os.environ.get("ANIME2REAL_STATE_FILE")
                  or CORE_STATE_FILE)
PRESETS_FILE = Path(os.environ.get("ANIME2REAL_PRESETS_FILE")
                    or CORE_PRESETS_FILE)
# 重生成弹窗用的「追加词语」预设（如 闭眼 / 异色瞳），与主页整段替换预设分开保存
KEYWORD_PRESETS_FILE = Path(os.environ.get("ANIME2REAL_KEYWORD_PRESETS_FILE")
                            or PRESETS_FILE.with_name("prompt_keyword_presets.json"))
VIEWER_STATE_FILE = Path(os.environ.get("ANIME2REAL_VIEWER_STATE_FILE")
                         or (SCRIPT_DIR / "viewer_state.json"))
MODELS_ROOT = Path(os.environ.get("ANIME2REAL_MODELS_ROOT") or r"J:\models")
LORAS_ROOT = MODELS_ROOT / "loras"
CKPT_ROOT = MODELS_ROOT / "checkpoints"
# ComfyUI 的 input 目录：输入图以临时链接放进去、跑完立刻删除。
# 可在网页「文件夹」设置里修改；这里给默认值，开箱即用。
DEFAULT_COMFY_INPUT_FOLDER = os.environ.get(
    "ANIME2REAL_COMFY_INPUT",
    r"J:\ComfyUI_Mie_2026_V9.0_Base_cu130\ComfyUI\input")
# 统一原图库：所有任务的 control 原图都收在这里，任务里只放指向库的链接。
DEFAULT_CONTROL_POOL_FOLDER = os.environ.get(
    "ANIME2REAL_CONTROL_POOL", r"J:\save\control_pool")
# 输出文件夹留空时的默认根目录：<根目录>/<输入文件夹同名>
DEFAULT_OUTPUT_ROOT = (os.environ.get("ANIME2REAL_DEFAULT_OUTPUT_ROOT")
                       or r"J:\save\现实\test")
# 每个任务输出目录里的说明文件（记录启动时间、模型、提示词等，随参数实时更新）
TASK_INFO_FILE = "task_info.json"

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}
INPUT_EXTS = tuple(INPUT_EXTENSIONS)
RUNNING_EDITABLE = {"prompt", "lora", "checkpoint",
                    "resize_longest_edge", "resolution", "steps"}
SETTINGS_KEYS = {"input_folder", "output_folder", "prompt", "workflow",
                 "lora", "checkpoint",
                 "resize_longest_edge", "resolution", "steps",
                 "start_index", "shuffle_order",
                 "comfy_input_folder", "control_pool_folder",
                 "control_pool_enabled",
                 "folder_queue",
                 "last_run"}
FOLDER_QUEUE_MAX = 200

DEFAULT_PORT = 8765
DEFAULT_PROMPT = "transform the image to realistic photograph"
SERVER_EPOCH = time.time_ns()

# ============================================================
# FastAPI 应用与生命周期
# ============================================================
# 原 Flask 版备份在 tools/comfyui/backups/flask_20261216/。
# 迁移要点：
#   - 路由函数保持同步 def（磁盘扫描、图片解码、tkinter 弹窗都是阻塞操作），
#     FastAPI 会把 def 路由放进线程池执行，不阻塞事件循环；不要改成 async def。
#   - RUNNER / STORE / 信号量都是模块级单例，uvicorn 只能单进程单 worker 运行。
#   - 前端 webui 未做任何改动：接口路径、响应 JSON、状态码与旧版保持一致。

@asynccontextmanager
async def lifespan(app: FastAPI):
    """服务启动/关闭钩子（替代原 Flask 版 main() 里的启动初始化）。"""
    # 缩略图缓存：把旧版本留在系统临时目录的缓存搬到项目侧，清掉过期文件，
    # 之后每 6 小时自动清理一次（默认保留 7 天，可用环境变量调整）。
    moved = _migrate_legacy_thumb_cache()
    pruned, freed = _prune_thumb_cache()
    start_thumb_cache_janitor()
    if moved:
        _console_write(f"           已从系统临时目录迁移 {moved} 个旧缩略图")
    if pruned:
        _console_write(
            f"           已清理 {pruned} 个过期缩略图，释放 {freed / 1048576:.1f} MB")
    yield


app = FastAPI(
    title="漫转写实 · 网页控制台 API",
    description="批量动漫转写实 WebUI 的 HTTP 接口（由 Flask 版迁移到 FastAPI）",
    version="1.0.0",
    lifespan=lifespan,
)

# 路由按功能分组（APIRouter），在自动文档 /docs 里会按标签分栏
config_router = APIRouter(prefix="/api", tags=["配置与参数"])
run_router = APIRouter(prefix="/api", tags=["运行控制与图片"])
viewer_router = APIRouter(prefix="/api", tags=["对比查看器"])


# ============================================================
# 通用工具
# ============================================================

def _console_write(text):
    """把日志同步输出到控制台；无控制台或编码不支持时安全忽略。

    启动器以 CLI 方式启动时会创建独立控制台窗口，方便查看日志并用
    Ctrl+C / 关闭窗口退出。某些 Windows 控制台编码不认识 emoji，
    此时退化为 '?' 而不是让处理线程抛 UnicodeEncodeError。
    """
    stream = sys.stdout
    if stream is None:
        return
    try:
        print(text, file=stream, flush=True)
    except Exception:
        try:
            encoding = getattr(stream, "encoding", None) or "utf-8"
            safe = text.encode(encoding, "replace").decode(encoding, "replace")
            print(safe, file=stream, flush=True)
        except Exception:
            pass


def atomic_write_json(path, data):
    """原子写入 JSON：断电/崩溃时不会留下写坏的半截文件。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data
    except (OSError, ValueError):
        return default


def _first_workflow():
    available = ComfyUIBatchProcessor.available_workflow_names()
    if available:
        return available[0]
    return next(iter(ComfyUIBatchProcessor.WORKFLOW_CONFIGS))


def _as_int(value, default):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value, default):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def default_settings():
    return {
        "input_folder": "",
        "output_folder": "",
        # 附加文件夹队列：[{input_folder, output_folder}, ...]，当前文件夹
        # 跑完一组后自动按顺序接续下一组
        "folder_queue": [],
        "prompt": DEFAULT_PROMPT,
        "workflow": _first_workflow(),
        "lora": "",
        "checkpoint": "",
        "steps": 9,
        "resize_longest_edge": 2048,
        "resolution": 1536,
        "shuffle_order": False,
        "start_index": 0,
        "comfy_input_folder": DEFAULT_COMFY_INPUT_FOLDER,
        "control_pool_folder": DEFAULT_CONTROL_POOL_FOLDER,
        "control_pool_enabled": True,
        "resume_file": "",
        # 上一次（或正在进行的）运行摘要，供空闲时展示历史进度
        "last_run": None,
        "updated": "",
    }


def _norm_folder_path(p):
    """统一用反斜杠存目录，避免拖拽/手输混出 C:/a\\b 这种写法。"""
    p = (p or "").strip()
    if not p:
        return ""
    if os.name == "nt" and (re.match(r"^[A-Za-z]:[/\\]", p) or p.startswith("\\\\")):
        p = p.replace("/", "\\")
    return p.rstrip("\\/")


def normalize_settings(data):
    """把任意来源的参数字典校验/裁剪成安全值。"""
    s = default_settings()
    if not isinstance(data, dict):
        return s

    for key in ("input_folder", "output_folder", "comfy_input_folder",
                "control_pool_folder", "lora", "checkpoint"):
        value = data.get(key)
        if isinstance(value, str):
            s[key] = value.strip()
    # 附加文件夹队列：只保留输入/输出都非空的条目，去重并限制长度
    raw_queue = data.get("folder_queue")
    queue = []
    if isinstance(raw_queue, list):
        for item in raw_queue:
            if not isinstance(item, dict):
                continue
            qin = item.get("input_folder")
            qout = item.get("output_folder")
            qin = _norm_folder_path(qin) if isinstance(qin, str) else ""
            qout = _norm_folder_path(qout) if isinstance(qout, str) else ""
            if not qin or not qout:
                continue
            pair = {"input_folder": qin, "output_folder": qout}
            if pair in queue:
                continue
            queue.append(pair)
            if len(queue) >= FOLDER_QUEUE_MAX:
                break
    s["folder_queue"] = queue
    prompt = data.get("prompt")
    if isinstance(prompt, str):
        s["prompt"] = prompt
    workflow = data.get("workflow")
    if workflow in ComfyUIBatchProcessor.WORKFLOW_CONFIGS:
        s["workflow"] = workflow
    s["steps"] = min(200, max(1, _as_int(data.get("steps"), 9)))
    s["resize_longest_edge"] = min(
        8192, max(256, _as_int(data.get("resize_longest_edge"), 2048)))
    s["resolution"] = min(4096, max(0, _as_int(data.get("resolution"), 1536)))
    raw_shuffle = data.get("shuffle_order", False)
    if isinstance(raw_shuffle, str):
        s["shuffle_order"] = raw_shuffle.strip().lower() in (
            "1", "true", "yes", "on")
    else:
        s["shuffle_order"] = bool(raw_shuffle)
    # 统一原图库开关；兼容早期保存的 control_dedup 键。
    raw_pool = data.get("control_pool_enabled",
                        data.get("control_dedup", True))
    if isinstance(raw_pool, str):
        s["control_pool_enabled"] = raw_pool.strip().lower() in (
            "1", "true", "yes", "on")
    else:
        s["control_pool_enabled"] = bool(raw_pool)
    s["start_index"] = max(0, _as_int(data.get("start_index"), 0))
    resume_file = data.get("resume_file")
    if isinstance(resume_file, str):
        s["resume_file"] = resume_file
    raw_last = data.get("last_run")
    if isinstance(raw_last, dict):
        s["last_run"] = {
            "success": max(0, _as_int(raw_last.get("success"), 0)),
            "fail": max(0, _as_int(raw_last.get("fail"), 0)),
            "total": max(0, _as_int(raw_last.get("total"), 0)),
            "resumed_at": max(0, _as_int(raw_last.get("resumed_at"), 0)),
            "completed": bool(raw_last.get("completed")),
            "finished_at": max(
                0.0, _as_float(raw_last.get("finished_at"), 0.0)),
            "avg_seconds": max(
                0.0, _as_float(raw_last.get("avg_seconds"), 0.0)),
            # 这次运行对应的输入文件夹，用来判断「当前文件夹是否已跑完」
            "folder": (raw_last.get("folder")
                       if isinstance(raw_last.get("folder"), str) else ""),
        }
    return s


# ============================================================
# 请求体依赖（FastAPI Depends）
# ============================================================

class JsonBodyRequired(Exception):
    """POST 接口需要 JSON 请求体；统一由下面的异常处理器转成旧版的 415。"""


def _request_is_json(request: Request) -> bool:
    """等价于 Flask 的 request.is_json：只认 application/json 或 *+json。"""
    ctype = (request.headers.get("content-type") or "").split(";", 1)[0]
    ctype = ctype.strip().lower()
    return ctype == "application/json" or ctype.endswith("+json")


async def optional_json_body(request: Request) -> dict | None:
    """和旧版 _json_body() 一致：非 JSON 请求返回 None，JSON 但不是对象返回 {}。"""
    if not _request_is_json(request):
        return None
    try:
        data = await request.json()
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


async def require_json_body(request: Request) -> dict:
    """只接受 JSON 请求，避免其他网页用表单跨站触发处理动作。"""
    data = await optional_json_body(request)
    if data is None:
        raise JsonBodyRequired()
    return data


@app.exception_handler(JsonBodyRequired)
async def _json_body_required_handler(request: Request, exc: JsonBodyRequired):
    return JSONResponse(status_code=415,
                        content={"ok": False, "error": "需要 JSON 请求"})


# 请求体由上面的 Depends 手动读取（保留旧版对非 JSON 请求的 415 语义）。
# FastAPI 看不到依赖内部读的 body，所以给 /docs 补一份 requestBody 描述，
# 这样在 Swagger UI 里可以直接填 JSON 调试 POST 接口。
JSON_BODY_OPENAPI = {
    "requestBody": {
        "required": True,
        "content": {"application/json": {
            "schema": {"type": "object", "additionalProperties": True}}},
    }
}
JSON_BODY_OPTIONAL_OPENAPI = {
    "requestBody": {
        "required": False,
        "content": {"application/json": {
            "schema": {"type": "object", "additionalProperties": True}}},
    }
}


def compute_resume_index(input_folder, output_folder, shuffle=False):
    """扫描输出文件夹的 target/，算继续执行该从哪一张开始。

    判定规则：
    - 输入顺序与批处理完全一致（含固定乱序）；
    - target/ 中存在同名主文件名（stem）+ 图片扩展名、且大小 > 0 的文件，
      视为该输入已生成；
    - 续跑位置取「已生成的最后一张之后」（last_processed_index + 1），
      而不是第一个缺口。输出文件夹里的缺口通常是用户主动删掉的组，
      从最早那个缺口重新开始会把中间几千张已生成的图全部重做一遍；
    - 缺口数量单独报出来（gaps / first_missing），前端只提示不改变位置。

    只读操作，不创建/修改任何文件。
    """
    images = list_input_images(input_folder, shuffle=shuffle)
    base = {
        "ok": False, "total": len(images), "processed": 0, "index": 0,
        "all_done": False, "first_missing": "", "last_processed": "",
        "last_processed_index": -1, "gaps": 0, "gap_indexes": [],
        "at_end": False,
    }
    if not images:
        base["error"] = "输入文件夹中没有图片"
        return base

    stems = set()
    target_dir = Path(output_folder) / "target" if output_folder else None
    if target_dir is not None and target_dir.is_dir():
        try:
            with os.scandir(str(target_dir)) as it:
                for e in it:
                    try:
                        if e.is_symlink() or not e.is_file(
                                follow_symlinks=False):
                            continue
                        if Path(e.name).suffix.lower() not in IMAGE_EXTS:
                            continue
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if st.st_size > 0:
                        stems.add(Path(e.name).stem.lower())
        except OSError:
            pass

    total = len(images)
    processed = 0
    last_index = -1
    gap_indexes = []
    for i, name in enumerate(images):
        if Path(name).stem.lower() in stems:
            processed += 1
            last_index = i
        else:
            gap_indexes.append(i)

    # 续跑位置 = 已生成的最后一张之后；输出里的缺口多半是用户主动删掉的组，
    # 不能拿最早那个缺口当起点（会把中间上千张重做）
    resume = last_index + 1
    all_done = processed >= total
    at_end = (not all_done) and resume >= total
    # 续跑位置之前的缺口这一轮不会被处理（用户删掉的组），单独报出来
    skipped = [i for i in gap_indexes if i < resume]
    return {
        "ok": True,
        "total": total,
        "processed": processed,
        "index": min(resume, total),
        "all_done": all_done,
        "at_end": at_end,
        "first_missing": images[gap_indexes[0]] if gap_indexes else "",
        "first_missing_index": gap_indexes[0] if gap_indexes else -1,
        "gaps": len(gap_indexes),
        "skipped": len(skipped),
        # 缺口最多报 20 个，够前端提示用了
        "gap_indexes": skipped[:20],
        "last_processed": images[last_index] if last_index >= 0 else "",
        "last_processed_index": last_index,
    }


def safe_file_in(base_dir, name, allow_symlink=False):
    """在 base_dir 内安全解析文件，阻止目录穿越。非法/不存在返回 None。

    allow_symlink=True 时允许 base_dir 里的符号链接指向别处——control 图默认
    用链接存储（指向输入文件夹），必须能读出来。name 仍只能是纯文件名，
    不会引入路径穿越；对比图入口还会额外限制图片扩展名。
    """
    if not base_dir:
        return None
    if not name or name != os.path.basename(name) or ".." in name:
        return None
    try:
        base = Path(base_dir).resolve()
        if allow_symlink:
            f = base / name
            return f if f.is_file() else None
        f = (base / name).resolve()
        if os.path.commonpath([os.path.normcase(str(base)),
                               os.path.normcase(str(f))]) \
                != os.path.normcase(str(base)):
            return None
    except (OSError, ValueError):
        return None
    return f if f.is_file() else None


# ============================================================
# 参数状态（沿用原桌面版格式 batch_anime2real_state.json）
# ============================================================

class BatchStore:
    """线程安全的参数/断点存储；沿用原参数格式。"""

    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.settings = self._load()

    def _load(self):
        raw = read_json(self.path, None)
        s = normalize_settings(raw if isinstance(raw, dict) else None)
        images = list_input_images(s["input_folder"],
                                   shuffle=s["shuffle_order"])
        if images:
            # 优先按断点文件名定位，文件增删后仍能接上
            resume_file = s.get("resume_file")
            if isinstance(resume_file, str) and resume_file in images:
                s["start_index"] = images.index(resume_file)
            if s["start_index"] >= len(images):
                s["start_index"] = 0
        return s

    def _refresh_resume_locked(self):
        """根据当前 start_index 重算 resume_file（不反向修改索引）。"""
        images = list_input_images(
            self.settings["input_folder"],
            shuffle=bool(self.settings.get("shuffle_order")))
        i = self.settings["start_index"]
        self.settings["resume_file"] = (
            images[i] if 0 <= i < len(images) else ""
        )
        return images

    def _save_locked(self):
        self._refresh_resume_locked()
        data = copy.deepcopy(self.settings)
        data["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        atomic_write_json(self.path, data)

    def get(self):
        with self.lock:
            return copy.deepcopy(self.settings)

    def payload(self):
        with self.lock:
            images = list_input_images(
                self.settings["input_folder"],
                shuffle=bool(self.settings.get("shuffle_order")))
            i = self.settings["start_index"]
            data = copy.deepcopy(self.settings)
            data["input_count"] = len(images)
            data["start_max"] = max(0, len(images) - 1)
            data["resume_file"] = images[i] if 0 <= i < len(images) else ""
            # 输出文件夹留空时的默认输出目录（按当前输入文件夹同名推算）
            data["default_output_folder"] = default_output_for_input(
                self.settings.get("input_folder") or "")
            return data

    def update(self, patch, save=True):
        with self.lock:
            prev_shuffle = bool(self.settings.get("shuffle_order"))
            prev_index = _as_int(self.settings.get("start_index"), 0)
            prev_resume = self.settings.get("resume_file") or ""
            if isinstance(patch, dict):
                for key, value in patch.items():
                    if key in SETTINGS_KEYS:
                        self.settings[key] = value
            self.settings = normalize_settings(self.settings)
            new_shuffle = bool(self.settings.get("shuffle_order"))
            if new_shuffle != prev_shuffle and prev_index > 0:
                # 切换顺序时，让断点仍指向同一张图，避免漏掉或重复处理
                images = list_input_images(
                    self.settings["input_folder"], shuffle=new_shuffle)
                if prev_resume in images:
                    self.settings["start_index"] = images.index(prev_resume)
            if save:
                self._save_locked()
            return copy.deepcopy(self.settings)

    def reload(self):
        """重新读取状态文件（用于加载外部修改或手动恢复的参数）。"""
        with self.lock:
            self.settings = self._load()
            return copy.deepcopy(self.settings)


STORE = BatchStore(STATE_FILE)


# ============================================================
# 模型扫描（LoRA / Checkpoint）
# ============================================================
_MODEL_CACHE = {}
_MODEL_CACHE_LOCK = threading.Lock()
_MODEL_CACHE_TTL = 60.0


def _walk_models(folder, base, exts):
    folder = Path(folder)
    if not folder.is_dir():
        return [], f"模型文件夹不存在：{folder}"
    files = []
    try:
        for root, _dirs, names in os.walk(folder):
            for name in names:
                if Path(name).suffix.lower() in exts:
                    files.append(os.path.relpath(
                        os.path.join(root, name), str(base)))
    except OSError as e:
        return [], f"扫描模型失败：{e}"
    files.sort(key=str.lower)
    return files, ""


def scan_lora_models(workflow_name, force=False):
    cfg = ComfyUIBatchProcessor.WORKFLOW_CONFIGS.get(workflow_name) or {}
    if not cfg.get("has_lora"):
        return [], ""
    key = ("lora", workflow_name)
    now = time.time()
    with _MODEL_CACHE_LOCK:
        hit = _MODEL_CACHE.get(key)
        if hit and not force and now - hit["t"] < _MODEL_CACHE_TTL:
            return hit["files"], hit["warning"]
    folder = LORAS_ROOT / cfg.get("lora_search_subdir", "")
    files, warning = _walk_models(
        folder, LORAS_ROOT, {".safetensors", ".pt", ".pth"})
    with _MODEL_CACHE_LOCK:
        _MODEL_CACHE[key] = {"t": now, "files": files, "warning": warning}
    return files, warning


def scan_checkpoint_models(force=False):
    key = ("checkpoint", "")
    now = time.time()
    with _MODEL_CACHE_LOCK:
        hit = _MODEL_CACHE.get(key)
        if hit and not force and now - hit["t"] < _MODEL_CACHE_TTL:
            return hit["files"], hit["warning"]
    files, warning = _walk_models(
        CKPT_ROOT, CKPT_ROOT, {".safetensors", ".ckpt", ".pt"})
    with _MODEL_CACHE_LOCK:
        _MODEL_CACHE[key] = {"t": now, "files": files, "warning": warning}
    return files, warning


# ============================================================
# 提示词预设（沿用 prompt_presets.json）
# ============================================================
_PRESETS_LOCK = threading.Lock()


def load_presets():
    with _PRESETS_LOCK:
        data = read_json(PRESETS_FILE, None)
    if isinstance(data, list):
        presets = [x for x in data if isinstance(x, str) and x.strip()]
        if presets:
            return presets
    return list(DEFAULT_PRESETS)


def _save_presets(presets):
    with _PRESETS_LOCK:
        atomic_write_json(PRESETS_FILE, presets)


def update_presets(action, text):
    text = (text or "").strip()
    presets = load_presets()
    if action == "add":
        if not text:
            return False, "预设内容不能为空", presets
        if text not in presets:
            presets.append(text)
            _save_presets(presets)
        return True, "", presets
    if action == "delete":
        if text in presets:
            presets.remove(text)
            _save_presets(presets)
        return True, "", presets
    return False, "无效操作", presets


# ---- 重生成弹窗：追加词语预设（与整段替换预设分开存储） ----

def load_keyword_presets():
    with _PRESETS_LOCK:
        data = read_json(KEYWORD_PRESETS_FILE, None)
    if isinstance(data, list):
        return [x for x in data if isinstance(x, str) and x.strip()]
    return []


def _save_keyword_presets(presets):
    with _PRESETS_LOCK:
        atomic_write_json(KEYWORD_PRESETS_FILE, presets)


def update_keyword_presets(action, text):
    text = (text or "").strip()
    presets = load_keyword_presets()
    if action == "add":
        if not text:
            return False, "预设内容不能为空", presets
        if text not in presets:
            presets.append(text)
            _save_keyword_presets(presets)
        return True, "", presets
    if action == "delete":
        if text in presets:
            presets.remove(text)
            _save_keyword_presets(presets)
        return True, "", presets
    return False, "无效操作", presets


# ============================================================
# 批量处理引擎
# ============================================================

def _read_image_size(path):
    """只解析文件头读取图片宽高，不依赖 PIL；识别失败返回 None。

    支持 PNG / JPEG（批量输入最常见的格式），WebP 交给调用方退回全局平均。
    """
    try:
        with open(path, "rb") as f:
            head = f.read(64)
            if head.startswith(b"\x89PNG\r\n\x1a\n"):
                if head[12:16] == b"IHDR" and len(head) >= 24:
                    w = int.from_bytes(head[16:20], "big")
                    h = int.from_bytes(head[20:24], "big")
                    if w and h:
                        return w, h
                return None
            if not head.startswith(b"\xff\xd8"):
                return None
            f.seek(2)
            while True:
                marker = f.read(2)
                if len(marker) < 2 or marker[0] != 0xFF:
                    return None
                code = marker[1]
                if code == 0xD8 or code == 0x01 or 0xD0 <= code <= 0xD7:
                    continue
                if code == 0xD9 or code == 0xDA:
                    return None
                seg = f.read(2)
                if len(seg) < 2:
                    return None
                seg_len = int.from_bytes(seg, "big")
                if seg_len < 2:
                    return None
                if code in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                            0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    data = f.read(5)
                    if len(data) < 5:
                        return None
                    h = int.from_bytes(data[1:3], "big")
                    w = int.from_bytes(data[3:5], "big")
                    return (w, h) if w and h else None
                f.seek(seg_len - 2, 1)
    except OSError:
        return None


# 生成时间按“输出分辨率”分组统计。工作流只把最长边缩放到固定值
# （如 2048），另一条边随原图比例变化；因此只需对能变的短边按区间
# 分桶，避免每张不同比例都自成一组、样本过于稀疏。
_RES_BUCKET_STEP = 128


def _resolution_bucket(path, longest_edge):
    """按图片实际生成分辨率分组：输入图按工作流的“最长边缩放”规则
    推算输出尺寸，短边向下取整到 _RES_BUCKET_STEP 的区间作为分组键
    （键形如 "2048x1152"，覆盖短边 1152–1279）。失败返回空串。"""
    size = _read_image_size(path)
    if not size:
        return ""
    w, h = size
    try:
        longest = int(longest_edge)
    except (TypeError, ValueError):
        longest = 0
    if longest < 64:
        return f"{w}x{h}"
    if w >= h:
        short = max(1, round(h * longest / w))
    else:
        short = max(1, round(w * longest / h))
    bucket = (short // _RES_BUCKET_STEP) * _RES_BUCKET_STEP
    return f"{longest}x{bucket}"


class BatchRunner:
    """在后台线程里跑批量任务，提供线程安全的快照与运行控制。"""

    def __init__(self, store, comfy_address):
        self.store = store
        self.comfy_address = comfy_address
        self.lock = threading.RLock()
        self._thread = None

        self.running = False
        self.paused = False
        self.stopping = False
        self.stop_event = threading.Event()
        self.pause_event = threading.Event()
        self.pause_event.set()

        self.index = 0
        self.total = 0
        self.current_file = ""
        self.current_started = None
        self.success = 0
        self.fail = 0
        # 本次运行已完成图片的生成耗时累计，用于预测下一张的完成时间；
        # 按输出分辨率分组统计，同分辨率的预测更准确
        self.gen_seconds = 0.0
        self.gen_count = 0
        self.gen_stats = {}
        # 上次运行保存下来的平均生成耗时：本进程还没实测样本时拿来兜底，
        # 让刚启动服务后直接点重生成也有一份估算时间
        saved_last = store.get().get("last_run") if store else None
        saved_avg = (_as_float(saved_last.get("avg_seconds"), 0.0)
                     if isinstance(saved_last, dict) else 0.0)
        if saved_avg > 0:
            self.gen_seconds = saved_avg
            self.gen_count = 1
        self.current_res_key = ""
        self.started_at = None
        self.finished_at = None
        self.last_result = None
        self.last_summary = ""
        self.completed = False

        self.input_folder = ""
        self.output_folder = ""
        self.processor = None

        # 插队重生成队列：浏览历史对比图时把原图加进来，当前图片完成后
        # 优先处理；空闲时则自动启动一次只消费该队列的运行。
        self.priority = deque()
        self.priority_active = None
        self.priority_done = 0
        self.priority_fail = 0
        self.priority_only = False
        # 仅重生成运行期间排队的批量任务：等插队队列清空后自动接手开始
        self.queued_batch = None
        self._priority_seq = 0

        self.logs = deque(maxlen=1000)
        self.log_seq = 0
        self._run_id = 0
        # 任务信息文件（task_info.json）：记录主批次启动时间与参数，随界面
        # 参数改动实时同步；插队重生成不写也不更新它。
        self.task_info_folder = ""
        self.task_info_input_folder = ""
        self.task_info_started_ts = None
        self.task_info_started_text = ""
        self.task_info_total = None
        self.task_info_start_index = 0
        self.task_info_sig = ""

    # ---------- 日志与状态 ----------
    def log(self, text, kind="info"):
        now = time.time()
        with self.lock:
            self.log_seq += 1
            self.logs.append({
                "seq": self.log_seq,
                "t": now,
                "text": text,
                "kind": kind,
            })
        # 同步到启动器/终端控制台，方便直接看日志
        stamp = time.strftime("%H:%M:%S", time.localtime(now))
        _console_write(f"[{stamp}] {text}")

    def _phase_locked(self):
        if not self.running:
            return "idle"
        if self.stopping:
            return "stopping"
        if self.paused:
            return "paused"
        return "running"

    def snapshot(self, since=0):
        try:
            since = int(since)
        except (TypeError, ValueError):
            since = 0
        with self.lock:
            logs = [x for x in self.logs if x["seq"] > since]
            progress = 0.0
            if self.total:
                progress = min(self.index + 1, self.total) / self.total * 100
            global_avg = (self.gen_seconds / self.gen_count
                          if self.gen_count else None)
            # 当前图片优先用相同分辨率的平均值，没有样本再退回全局平均
            hit = (self.gen_stats.get(self.current_res_key)
                   if self.current_res_key else None)
            res_avg = (hit[0] / hit[1]) if hit and hit[1] else None
            avg = res_avg if res_avg is not None else global_avg
            avg_seconds = round(avg, 2) if avg is not None else None
            current_elapsed = (
                round(max(0.0, time.time() - self.current_started), 2)
                if self.current_started is not None else None)
            priority = [
                {
                    "id": it["id"],
                    "name": it["name"],
                    "job": it["job"],
                    "control_name": it["control_name"],
                    "from_input": it["from_input"],
                    "prompt": it.get("prompt", ""),
                }
                for it in self.priority
            ]
            priority_active = copy.deepcopy(self.priority_active)
            queued_batch = None
            if self.queued_batch:
                qb = self.queued_batch
                queued_batch = {
                    "total": len(qb["images"]),
                    "start": qb["start"],
                    "input_folder": qb["settings"].get("input_folder", ""),
                    "output_folder": qb["settings"].get("output_folder", ""),
                }
            return {
                "ok": True,
                "server_epoch": SERVER_EPOCH,
                "run_id": self._run_id,
                "phase": self._phase_locked(),
                "running": self.running,
                "paused": self.paused,
                "stopping": self.stopping,
                "completed": self.completed,
                "comfy": self.comfy_address,
                "index": self.index,
                "total": self.total,
                "progress": progress,
                "current_file": self.current_file,
                "current_started": self.current_started,
                "current_elapsed": current_elapsed,
                "avg_seconds": avg_seconds,
                "success": self.success,
                "fail": self.fail,
                "started_at": self.started_at,
                "finished_at": self.finished_at,
                "last_result": copy.deepcopy(self.last_result),
                "last_summary": self.last_summary,
                "input_folder": self.input_folder,
                "output_folder": self.output_folder,
                "folder_queue": copy.deepcopy(
                    self.store.get().get("folder_queue") or []),
                "priority": priority,
                "priority_active": priority_active,
                "priority_only": self.priority_only,
                "queued_batch": queued_batch,
                "priority_done": self.priority_done,
                "priority_fail": self.priority_fail,
                "logs": logs,
                "last_seq": self.log_seq,
            }

    # ---------- 控制 ----------
    def _launch_batch_locked(self, s, images, start, processor,
                             control_pool, comfy_input_folder,
                             comfy_input_ok, queued=False, from_queue=False):
        """启动主批次运行（调用方须持有 self.lock）。"""
        input_folder = s["input_folder"]
        output_folder = s["output_folder"]
        self.running = True
        self.paused = False
        self.stopping = False
        self.stop_event.clear()
        self.pause_event.set()
        self.queued_batch = None

        self.processor = processor
        self.input_folder = input_folder
        self.output_folder = output_folder
        self.comfy_input_folder = comfy_input_folder if comfy_input_ok else ""
        self.control_pool = control_pool
        self.index = start
        self.total = len(images)
        self.success = 0
        self.fail = 0
        self.gen_seconds = 0.0
        self.gen_count = 0
        self.gen_stats = {}
        self.current_res_key = ""
        self.current_file = images[start]
        self.current_started = None
        self.started_at = time.time()
        self.finished_at = None
        self.last_result = None
        self.last_summary = ""
        self.completed = False
        self.priority_only = False
        self.priority_active = None
        self.priority_done = 0
        self.priority_fail = 0
        self._run_id += 1

        # 任务说明：写入输出目录（started_at 记本次批次启动时间）
        started_ts = self.started_at or time.time()
        self.task_info_folder = output_folder
        self.task_info_input_folder = input_folder
        self.task_info_started_ts = started_ts
        self.task_info_started_text = time.strftime(
            "%Y-%m-%d %H:%M:%S", time.localtime(started_ts))
        self.task_info_total = len(images)
        self.task_info_start_index = start
        self.task_info_sig = ""
        try:
            self._write_task_info_locked(
                s, output_folder, started_ts, self.task_info_started_text,
                len(images), started_ts, force=True)
        except OSError as e:
            self.log(f"⚠ 写入任务信息失败：{e}", "warn")

        if from_queue:
            self.log("─" * 20 + " 新的处理任务（文件夹队列接续） " + "─" * 20)
        elif queued:
            self.log("─" * 20 + " 新的处理任务（排队后自动开始） " + "─" * 20)
        else:
            self.log("─" * 20 + " 新的处理任务 " + "─" * 20)
        self.log(f"▶ 开始处理：共 {len(images)} 张，从索引 {start} 开始")
        self.log(f"   输入：{input_folder}")
        self.log(f"   输出：{output_folder}")
        if comfy_input_folder:
            self.log("   ComfyUI input：" + comfy_input_folder
                     + ("" if comfy_input_ok else "（不可用，将退回旧版上传）"))
        pool_enabled = bool(s.get("control_pool_enabled", True))
        pool_folder = (s.get("control_pool_folder") or "").strip()
        if control_pool is not None and control_pool.enabled:
            self.log(f"   原图库：{pool_folder}"
                     f"（已收录 {len(control_pool.entries)} 个内容）")
        elif pool_enabled:
            self.log("   原图库：路径为空，control 图将按普通副本保存",
                     "warn")
        else:
            self.log("   原图库：未启用，control 图按普通副本保存")
        if s.get("shuffle_order"):
            self.log("   顺序：固定乱序（文件名哈希，每次一致）")
        params = []
        if processor.config.get("steps_node"):
            params.append(f"步数 {s['steps']}")
        params.append(f"缩放最长边 {s['resize_longest_edge']}px")
        if processor.config.get("resolution_node"):
            params.append(f"分辨率 {s['resolution']}")
        self.log(f"   工作流：{s['workflow']} · " + " · ".join(params))
        if processor.has_lora_node:
            self.log(f"   LoRA：{s['lora']}")
        if self.priority:
            self.log(f"⏭ 待执行列表有 {len(self.priority)} 张插队任务，"
                     "将优先处理", "warn")

        self._thread = threading.Thread(
            target=self._run,
            args=(dict(s), images, start, processor),
            daemon=True,
            name="a2r-batch",
        )
        self._thread.start()

    def start(self, patch=None):
        """开始批量处理；若当前正在做仅插队重生成，则排队等它结束后自动开始。

        返回 (ok, error, queued)。
        """
        with self.lock:
            if self.running:
                if not self.priority_only or self.stopping:
                    return False, "已有任务在运行，请先停止或等待完成", False
                if self.queued_batch:
                    return False, "批量任务已排队，等待插队重生成结束后自动开始", False

        if isinstance(patch, dict):
            safe_patch = {k: v for k, v in patch.items()
                          if k in SETTINGS_KEYS}
            self.store.update(safe_patch, save=True)

        s = self.store.get()

        # 当前文件夹已完整跑完且队列里还有下一个：点「开始处理」直接从
        # 队列接续，不把上一个文件夹的最后一张重跑一遍
        if self._should_promote_queue_on_start(s):
            with self.lock:
                can_promote = (not self.running) or (
                    self.priority_only and not self.queued_batch
                    and not self.stopping)
                promoted = (self._take_next_folder_locked()
                            if can_promote else None)
            if promoted is not None:
                s = self.store.get()

        input_folder = s["input_folder"]
        output_folder = s["output_folder"]

        if not input_folder or not os.path.isdir(input_folder):
            return False, "请选择有效的输入文件夹", False
        if not output_folder:
            # 输出文件夹留空：默认 <DEFAULT_OUTPUT_ROOT>/<输入文件夹同名>
            output_folder = default_output_for_input(input_folder)
            if not output_folder:
                return False, "请选择输出文件夹", False
            try:
                self.store.update({"output_folder": output_folder}, save=True)
            except OSError as e:
                return False, f"保存输出文件夹失败：{e}", False
            s["output_folder"] = output_folder

        comfy_input_folder = (s.get("comfy_input_folder") or "").strip()
        comfy_input_ok = bool(comfy_input_folder) and os.path.isdir(
            comfy_input_folder)

        images = list_input_images(input_folder,
                                   shuffle=bool(s.get("shuffle_order")))
        if not images:
            return False, "输入文件夹中没有图片（支持 .jpg / .jpeg / .png / .webp）", False

        start = s["start_index"]
        if start < 0 or start >= len(images):
            return False, f"起始索引超出范围（0–{len(images) - 1}）", False

        processor = ComfyUIBatchProcessor(
            server_address=self.comfy_address,
            workflow_name=s["workflow"],
        )
        if not processor.workflow_file_exists:
            return False, (
                "工作流文件不存在："
                f"{os.path.basename(processor.workflow_path)}"
                "（请检查 工作流 目录，或换一个工作流）"), False
        if processor.has_lora_node and not s["lora"]:
            return False, "当前工作流需要 LoRA，请先选择 LoRA 模型", False
        if processor.has_checkpoint and not s["checkpoint"]:
            return False, "当前工作流需要 Checkpoint，请先选择模型", False

        try:
            Path(output_folder).mkdir(parents=True, exist_ok=True)
            (Path(output_folder) / "control").mkdir(parents=True, exist_ok=True)
            (Path(output_folder) / "target").mkdir(parents=True, exist_ok=True)
        except OSError as e:
            return False, f"无法创建输出目录：{e}", False

        # 统一原图库：control 图按 SHA-256 入库，任务里只放指向库的链接。
        pool_enabled = bool(s.get("control_pool_enabled", True))
        pool_folder = (s.get("control_pool_folder") or "").strip()
        control_pool = None
        if pool_enabled and pool_folder:
            try:
                control_pool = ControlPool(pool_folder)
            except Exception:
                control_pool = None

        # ComfyUI 未连接时直接拒绝启动。否则每张图都会瞬间连接失败、
        # 被记为失败并推进断点，相当于把整批图片白白“烧”掉。
        try:
            requests.get(f"http://{self.comfy_address}/system_stats",
                         timeout=2)
        except requests.RequestException:
            return False, (
                f"ComfyUI 未连接（{self.comfy_address}），"
                "请先启动 ComfyUI 再开始处理"), False

        with self.lock:
            if self.running:
                if not self.priority_only or self.stopping:
                    return False, "已有任务在运行", False
                if self.queued_batch:
                    return False, "批量任务已排队，等待插队重生成结束后自动开始", False
                # 仅插队重生成运行期间：先把批量任务排上，等当前插队队列
                # 全部处理完、原运行正常结束后自动开始，不打断重生成
                self.queued_batch = {
                    "settings": dict(s),
                    "images": images,
                    "start": start,
                    "processor": processor,
                    "control_pool": control_pool,
                    "comfy_input_folder": comfy_input_folder,
                    "comfy_input_ok": comfy_input_ok,
                }
                self.log(
                    f"⏳ 批量任务已排队：共 {len(images)} 张，"
                    f"从索引 {start} 开始；"
                    "插队重生成结束后自动开始", "warn")
                return True, "", True

            self._launch_batch_locked(
                s, images, start, processor, control_pool,
                comfy_input_folder, comfy_input_ok, queued=False)
        return True, "", False

    def pause(self):
        with self.lock:
            if not self.running:
                return False, "当前没有任务在运行"
            if self.paused:
                return False, "已经是暂停状态"
            self.paused = True
            self.pause_event.clear()
            self.log("⏸ 已暂停：当前图片完成后生效", "warn")
        return True, ""

    def resume(self):
        with self.lock:
            if not self.running:
                return False, "当前没有任务在运行"
            if not self.paused:
                return False, "当前不是暂停状态"
            self.paused = False
            self.pause_event.set()
            self.log("▶ 已继续", "info")
        return True, ""

    def stop(self):
        with self.lock:
            if not self.running:
                return False, "当前没有任务在运行"
            if self.stopping:
                return True, ""
            cancelled_queue = self.queued_batch is not None
            self.queued_batch = None
            self.stopping = True
            self.stop_event.set()
            self.pause_event.set()
            if cancelled_queue:
                self.log("⏹ 正在停止…（排队中的批量任务已取消）", "warn")
            else:
                self.log("⏹ 正在停止…（等待当前 ComfyUI 请求结束）", "warn")
        return True, ""

    # ---------- 任务信息文件（task_info.json） ----------
    def _write_task_info_locked(self, s, output_folder, started_ts,
                                started_text, total_images, updated_ts,
                                force=False):
        """写入/更新输出目录下的任务说明文件（调用方须持有 self.lock）。

        内容与当前界面参数一致；参数未变时跳过写入，避免无谓改动 mtime。
        """
        folder = _norm_folder_path(output_folder)
        if not folder:
            return
        doc = _task_info_document(
            s, started_ts, started_text, updated_ts, total_images,
            self.comfy_address)
        doc["output_folder"] = folder
        doc["start_index"] = self.task_info_start_index
        sig = json.dumps(
            {k: v for k, v in doc.items()
             if k not in ("updated_at", "updated_at_ts")},
            ensure_ascii=False, sort_keys=True, default=str)
        if not force and sig == self.task_info_sig:
            return
        if not Path(folder).is_dir():
            return
        atomic_write_json(Path(folder) / TASK_INFO_FILE, doc)
        self.task_info_sig = sig

    def _sync_task_info_locked(self):
        """把当前界面参数同步进本任务说明文件（实时跟随改动）。"""
        if self.priority_only:
            return  # 重生成的信息不用管
        folder = self.task_info_folder
        started_ts = self.task_info_started_ts
        if not folder or not started_ts:
            return
        s = self.store.get()
        out = (s.get("output_folder") or "").strip()
        resolved = (_norm_folder_path(out) if out
                    else default_output_for_input(s.get("input_folder") or ""))
        if not resolved or not _same_path(resolved, folder):
            return
        # 输入文件夹已切到别的目录时不再改这份说明（避免旧任务的记录被改乱）
        if not _same_path(s.get("input_folder") or "",
                          self.task_info_input_folder):
            return
        try:
            self._write_task_info_locked(
                s, folder, started_ts, self.task_info_started_text,
                self.task_info_total, time.time())
        except OSError as e:
            self.log(f"⚠ 更新任务信息失败：{e}", "warn")

    def sync_task_info(self):
        with self.lock:
            self._sync_task_info_locked()

    # ---------- 附加文件夹队列 ----------
    def folder_queue(self):
        with self.lock:
            return copy.deepcopy(self.store.get().get("folder_queue") or [])

    def add_folder_queue(self, input_folder, output_folder):
        """把一组附加输入/输出文件夹加入队列。

        输出文件夹留空时默认用 <DEFAULT_OUTPUT_ROOT>/<输入文件夹同名>。
        空闲且当前没有要先跑的主任务时，加入后会自动开始处理。
        返回 (ok, error, queue, auto_started, auto_error)。
        """
        inp = _norm_folder_path(
            input_folder if isinstance(input_folder, str) else "")
        out = _norm_folder_path(
            output_folder if isinstance(output_folder, str) else "")
        with self.lock:
            queue = list(self.store.get().get("folder_queue") or [])
            if not inp:
                return (False, "请先填写要加入队列的输入文件夹",
                        copy.deepcopy(queue), False, "")
            if not out:
                out = default_output_for_input(inp)
            if not out:
                return (False, "请填写输出文件夹",
                        copy.deepcopy(queue), False, "")
            if not os.path.isdir(inp):
                return (False, f"输入文件夹不存在：{inp}",
                        copy.deepcopy(queue), False, "")
            for i, item in enumerate(queue):
                if (_same_path(item.get("input_folder", ""), inp)
                        and _same_path(item.get("output_folder", ""), out)):
                    return (False, f"这组文件夹已在队列中（第 {i + 1} 项）",
                            copy.deepcopy(queue), False, "")
            if (self.running and self.input_folder
                    and _same_path(self.input_folder, inp)
                    and _same_path(self.output_folder, out)):
                return (False, "这组文件夹就是当前正在处理的任务，无需加入队列",
                        copy.deepcopy(queue), False, "")
            if len(queue) >= FOLDER_QUEUE_MAX:
                return (False, f"队列已满（最多 {FOLDER_QUEUE_MAX} 个）",
                        copy.deepcopy(queue), False, "")
            queue.append({"input_folder": inp, "output_folder": out})
            try:
                self.store.update({"folder_queue": queue}, save=True)
            except OSError as e:
                return (False, f"保存文件夹队列失败：{e}", copy.deepcopy(
                    self.store.get().get("folder_queue") or []), False, "")
            self.log(f"＋ 已加入文件夹队列：{inp} → {out}"
                     f"（第 {len(queue)} 位）", "info")
            was_running = self.running

        # 空闲且当前没有要先跑的主任务（已跑完 / 无图片 / 目录无效）时，
        # 加入后自动开始，不必再手动点「开始处理」
        auto_started = False
        auto_error = ""
        if not was_running:
            if self._should_promote_queue_on_start(self.store.get()):
                ok2, err2, _queued = self.start()
                if ok2:
                    auto_started = True
                elif not self.running:
                    auto_error = err2 or "自动开始失败"
                    self.log(f"⚠ 文件夹队列自动开始失败：{auto_error}", "warn")
        return (True, "", copy.deepcopy(
            self.store.get().get("folder_queue") or []), auto_started,
            auto_error)

    def remove_folder_queue(self, index):
        """移除队列中指定项，返回 (ok, error, queue)。"""
        try:
            index = int(index)
        except (TypeError, ValueError):
            with self.lock:
                return (False, "无效的队列序号",
                        copy.deepcopy(self.store.get().get("folder_queue") or []))
        with self.lock:
            queue = list(self.store.get().get("folder_queue") or [])
            if index < 0 or index >= len(queue):
                return False, "队列项不存在", copy.deepcopy(queue)
            removed = queue.pop(index)
            try:
                self.store.update({"folder_queue": queue}, save=True)
            except OSError as e:
                return False, f"保存文件夹队列失败：{e}", copy.deepcopy(queue)
            self.log(
                f"－ 已从文件夹队列移除：{removed.get('input_folder', '')}"
                f" → {removed.get('output_folder', '')}", "info")
            return True, "", copy.deepcopy(queue)

    def clear_folder_queue(self):
        with self.lock:
            count = len(self.store.get().get("folder_queue") or [])
            if count:
                try:
                    self.store.update({"folder_queue": []}, save=True)
                except OSError as e:
                    return (False, f"保存文件夹队列失败：{e}",
                            copy.deepcopy(self.store.get().get("folder_queue") or []))
                self.log(f"已清空文件夹队列（{count} 个）", "info")
            return True, "", []

    def _take_next_folder_locked(self):
        """取出队列里下一个可用文件夹并切换为当前任务（调用方须持有 self.lock）。

        无效项（输入目录不存在 / 没有图片 / 输出目录无法创建）会记录日志并
        跳过；全部无效或队列为空时返回 None。成功时返回 (settings, images)。
        """
        while True:
            s = self.store.get()
            queue = list(s.get("folder_queue") or [])
            if not queue:
                return None
            pair = queue.pop(0)
            inp = (pair.get("input_folder") or "").strip() \
                if isinstance(pair, dict) else ""
            out = (pair.get("output_folder") or "").strip() \
                if isinstance(pair, dict) else ""
            if inp and not out:
                out = default_output_for_input(inp)
            error = ""
            images = []
            if not inp or not os.path.isdir(inp):
                error = "输入文件夹不存在"
            elif not out:
                error = "缺少输出文件夹"
            else:
                images = list_input_images(
                    inp, shuffle=bool(s.get("shuffle_order")))
                if not images:
                    error = "输入文件夹中没有图片"
                else:
                    try:
                        Path(out).mkdir(parents=True, exist_ok=True)
                        (Path(out) / "control").mkdir(
                            parents=True, exist_ok=True)
                        (Path(out) / "target").mkdir(
                            parents=True, exist_ok=True)
                    except OSError as e:
                        error = f"无法创建输出目录：{e}"
            if error:
                try:
                    self.store.update({"folder_queue": queue}, save=True)
                except OSError as e:
                    self.log(f"⚠ 保存文件夹队列失败：{e}", "warn")
                    return None
                self.log(
                    f"⚠ 跳过队列中的文件夹（{error}）：{inp} → {out}", "warn")
                continue
            try:
                self.store.update({
                    "folder_queue": queue,
                    "input_folder": inp,
                    "output_folder": out,
                    "start_index": 0,
                }, save=True)
            except OSError as e:
                self.log(f"⚠ 切换队列文件夹失败：{e}", "err")
                return None
            self.log(f"📁 切换文件夹：{inp} → {out}", "info")
            return self.store.get(), images

    def _should_promote_queue_on_start(self, s):
        """当前没有要先跑的主任务（已跑完 / 无图片 / 输入目录无效）且队列非空时，
        开始处理应直接接续队列里的下一个文件夹。"""
        if not s.get("folder_queue"):
            return False
        cur_in = (s.get("input_folder") or "").strip()
        if not cur_in or not os.path.isdir(cur_in):
            return True
        images = list_input_images(
            cur_in, shuffle=bool(s.get("shuffle_order")))
        if not images:
            return True
        last = s.get("last_run")
        if not isinstance(last, dict) or not last.get("completed"):
            return False
        last_in = last.get("folder") or ""
        return bool(last_in and _same_path(cur_in, last_in))

    # ---------- 插队重生成 ----------
    def _resolve_regenerate_source(self, job, name, control_name=None,
                                   from_input=False):
        """定位重新生成要用的原图，返回 (job 路径, 原图路径, 错误)。

        优先用任务目录 control/ 里的图；尚未生成 target 的对比组
        （control_from_input）退回当前输入文件夹找原图。
        """
        if not isinstance(job, str) or not job.strip():
            return None, None, "缺少任务文件夹"
        job_path = Path(job)
        if not job_path.is_dir():
            return None, None, "任务文件夹不存在"
        if not isinstance(name, str) or not name.strip():
            return None, None, "缺少对比组名称"
        stem = Path(name.strip()).stem
        if not stem:
            return None, None, "对比组名称无效"

        picked = None
        control_dir = job_path / "control"
        if isinstance(control_name, str) and control_name.strip():
            f = safe_file_in(control_dir, control_name.strip(),
                             allow_symlink=True)
            if (f is not None and f.suffix.lower() in INPUT_EXTS
                    and f.stem == stem):
                picked = f
        if picked is None and control_dir.is_dir():
            try:
                for p in control_dir.iterdir():
                    if p.suffix.lower() not in INPUT_EXTS:
                        continue
                    if p.stem == stem and p.is_file():
                        picked = p
                        break
            except OSError:
                pass
        if picked is None and from_input:
            folder = (self.store.get().get("input_folder") or "").strip()
            if folder:
                try:
                    for p in Path(folder).iterdir():
                        if (p.suffix.lower() in INPUT_EXTS
                                and p.stem == stem and p.is_file()):
                            picked = p
                            break
                except OSError:
                    pass
        if picked is None:
            return None, None, "找不到这张原图（control 或输入文件夹）"
        return job_path, picked, ""

    def enqueue_regenerate(self, job, name, control_name=None,
                           from_input=False, prompt=None):
        """把对比组的原图加入插队队列，返回 (ok, error, info)。

        运行中：排到当前图片之后优先处理；空闲：立即启动一次只处理
        队列的运行，生成结果直接覆盖该对比组原有的 target 图。
        prompt 非空时只对这一张生效，不写回界面参数；为空则沿用执行时的
        当前提示词。
        """
        override_prompt = prompt.strip() if isinstance(prompt, str) else ""
        override_prompt = override_prompt or None
        job_path, input_path, error = self._resolve_regenerate_source(
            job, name, control_name, from_input)
        if error:
            return False, error, {}
        stem = Path(name.strip()).stem
        key = os.path.normcase(os.path.abspath(str(input_path)))

        with self.lock:
            if self.stopping:
                return False, "任务正在停止，请稍后再试", {}
            for i, queued in enumerate(self.priority):
                if os.path.normcase(os.path.abspath(
                        queued["input_path"])) == key:
                    return True, "", {
                        "message": f"「{stem}」已在待执行列表中（第 {i + 1} 位）",
                        "position": i + 1,
                        "duplicate": True,
                    }
            # 这一张正在重新生成（插队当前张）或正被主批次生成：同样不重复添加，
            # 否则会白跑一次并覆盖同一张 target
            if self.pair_busy(str(job_path), stem):
                active = self.priority_active
                if active and active.get("name") == stem:
                    message = f"「{stem}」正在重新生成，不会重复添加"
                else:
                    message = f"「{stem}」正在生成中，不会重复添加"
                return True, "", {"message": message, "duplicate": True}
            self._priority_seq += 1
            item = {
                "id": self._priority_seq,
                "name": stem,
                "job": str(job_path),
                "input_path": str(input_path),
                "control_name": input_path.name,
                "from_input": bool(from_input),
                "prompt": override_prompt or "",
                "added_at": time.time(),
            }
            self.priority.append(item)
            position = len(self.priority)
            running = self.running
            if running:
                extra = "（本次使用单独修改的提示词）" if override_prompt else ""
                self.log(f"⏭ 已加入待执行：{stem}（第 {position} 位）{extra}",
                         "warn")

        if running:
            message = f"已插队：{stem} 将在当前图片完成后优先处理"
            return True, "", {"message": message, "position": position}

        ok, error = self.start_priority_run()
        if not ok:
            with self.lock:
                kept = [x for x in self.priority if x["id"] != item["id"]]
                self.priority.clear()
                self.priority.extend(kept)
            return False, error, {}
        return True, "", {"message": f"已开始重新生成：{stem}", "position": 0}

    def remove_priority(self, item_id):
        try:
            item_id = int(item_id)
        except (TypeError, ValueError):
            return False, "无效的任务编号"
        with self.lock:
            kept = [x for x in self.priority if x["id"] != item_id]
            if len(kept) == len(self.priority):
                return False, "任务不在待执行列表中"
            self.priority.clear()
            self.priority.extend(kept)
        return True, ""

    def pair_busy(self, job, stem):
        """这一对比组是否正在生成（主批次或插队），删除前用来避让。"""
        if not stem:
            return False
        with self.lock:
            active = self.priority_active
            if active and active.get("name") == stem:
                return True
            current = self.current_file or ""
            if current and Path(current).stem == stem:
                return True
        return False

    def drop_priority_for(self, job, stem):
        """删除对比组时顺手移除指向它的待执行项，避免删完又被重新生成。

        正在生成的那一张不在这里处理（pair_busy 已让删除请求避让）。
        """
        key = os.path.normcase(os.path.abspath(str(job)))
        with self.lock:
            kept, dropped = [], 0
            for item in self.priority:
                same_job = os.path.normcase(
                    os.path.abspath(item.get("job", ""))) == key
                if item.get("name") == stem and same_job:
                    dropped += 1
                else:
                    kept.append(item)
            if dropped:
                self.priority.clear()
                self.priority.extend(kept)
        return dropped

    def clear_priority(self):
        with self.lock:
            count = len(self.priority)
            self.priority.clear()
        return count

    def start_priority_run(self):
        """空闲时立即启动一次只消费插队队列的运行。

        插队任务自带原图与输出目录，不依赖输入文件夹/断点，也不会
        改动主批次的断点与上次运行摘要。
        """
        with self.lock:
            if self.running:
                return True, ""
            if not self.priority:
                return False, "待执行列表为空"

        s = self.store.get()
        processor = ComfyUIBatchProcessor(
            server_address=self.comfy_address,
            workflow_name=s["workflow"],
        )
        if not processor.workflow_file_exists:
            return False, (
                "工作流文件不存在："
                f"{os.path.basename(processor.workflow_path)}"
                "（请检查 工作流 目录，或换一个工作流）")
        if processor.has_lora_node and not s["lora"]:
            return False, "当前工作流需要 LoRA，请先选择 LoRA 模型"
        if processor.has_checkpoint and not s["checkpoint"]:
            return False, "当前工作流需要 Checkpoint，请先选择模型"

        comfy_input_folder = (s.get("comfy_input_folder") or "").strip()
        comfy_input_ok = bool(comfy_input_folder) and os.path.isdir(
            comfy_input_folder)
        pool_enabled = bool(s.get("control_pool_enabled", True))
        pool_folder = (s.get("control_pool_folder") or "").strip()
        control_pool = None
        if pool_enabled and pool_folder:
            try:
                control_pool = ControlPool(pool_folder)
            except Exception:
                control_pool = None

        try:
            requests.get(f"http://{self.comfy_address}/system_stats",
                         timeout=2)
        except requests.RequestException:
            return False, (
                f"ComfyUI 未连接（{self.comfy_address}），"
                "请先启动 ComfyUI 再重新生成")

        with self.lock:
            if self.running:
                return True, ""
            if not self.priority:
                return False, "待执行列表为空"
            self.running = True
            self.paused = False
            self.stopping = False
            self.stop_event.clear()
            self.pause_event.set()

            self.processor = processor
            self.input_folder = s.get("input_folder", "")
            self.output_folder = s.get("output_folder", "")
            self.comfy_input_folder = (comfy_input_folder
                                       if comfy_input_ok else "")
            self.control_pool = control_pool
            self.index = 0
            self.total = 0
            self.success = 0
            self.fail = 0
            # 不在这里清空 gen_seconds/gen_count/gen_stats：保留上次运行
            # 已测得的平均生成耗时，这样空闲后点重生成也能立刻显示估算时间
            self.current_res_key = ""
            self.current_file = ""
            self.current_started = None
            self.started_at = time.time()
            self.finished_at = None
            self.last_result = None
            self.last_summary = ""
            self.completed = False
            self.queued_batch = None
            self.priority_only = True
            self.priority_active = None
            self.priority_done = 0
            self.priority_fail = 0
            self._run_id += 1

            queued = len(self.priority)
            self.log("─" * 20 + " 插队重生成 " + "─" * 20)
            self.log(f"▶ 开始重新生成 {queued} 张原图（覆盖对应的生成图）")
            self.log(f"   工作流：{s['workflow']}")
            if self.priority[0]["name"]:
                self.log(f"   下一张：{self.priority[0]['name']}")

            self._thread = threading.Thread(
                target=self._run,
                args=(dict(s), [], 0, processor),
                daemon=True,
                name="a2r-priority",
            )
            self._thread.start()
        return True, ""

    def _priority_count(self):
        with self.lock:
            return len(self.priority)

    def _pop_priority(self):
        with self.lock:
            if self.priority:
                return self.priority.popleft()
            return None

    def _process_priority_item(self, item, live, processor):
        """处理一条插队任务，结果直接写入该对比组所在目录。

        返回 "ok" / "fail" / "stopped" / "conn"；连接中断会让调用方
        中止本次运行，避免后面的任务连续失败。
        """
        override_prompt = (item.get("prompt") or "").strip()
        prompt = override_prompt or (live.get("prompt") or "").strip()
        lora = live.get("lora", "") if processor.has_lora_node else None
        checkpoint = (live.get("checkpoint", "")
                      if processor.has_checkpoint else None)
        steps = live.get("steps", 9)
        resize = live.get("resize_longest_edge", 2048)
        resolution = live.get("resolution", 1536)

        name = item["name"]
        job = item["job"]
        input_path = item["input_path"]
        control_dir = os.path.join(job, "control")
        target_dir = os.path.join(job, "target")
        try:
            os.makedirs(control_dir, exist_ok=True)
            os.makedirs(target_dir, exist_ok=True)
        except OSError as e:
            self.log(f"✗ 插队失败：{name} - 无法创建输出目录：{e}", "err")
            with self.lock:
                self.priority_fail += 1
            return "fail"

        started_ts = time.time()
        res_key = _resolution_bucket(input_path, resize)
        with self.lock:
            self.priority_active = {
                "id": item["id"], "name": name, "job": job,
                "prompt": override_prompt,
            }
            self.current_started = started_ts
            self.current_res_key = res_key
        self.log(
            f"⏭ 插队重生成 {name}"
            + ("（本次使用单独修改的提示词）" if override_prompt else ""),
            "warn")

        ok, result = False, ""
        try:
            workflow = processor.load_workflow()
            ok, result = processor.process_image(
                workflow,
                input_path,
                job,
                control_dir,
                target_dir,
                prompt,
                lora,
                checkpoint,
                resize,
                resolution_value=resolution,
                steps_value=steps,
                stop_check=self.stop_event.is_set,
                comfy_input_folder=getattr(self, "comfy_input_folder", ""),
                control_pool=getattr(self, "control_pool", None),
            )
        except Exception as e:  # 单张异常不拖垮整个运行
            ok, result = False, f"处理异常：{e}"

        stopped = (not ok) and str(result) == "用户停止"
        conn = (not ok) and str(result).startswith("ComfyUI 连接失败")
        with self.lock:
            if ok:
                # 插队完成也计入生成耗时统计，供下一张估算时间使用
                duration = max(0.0, time.time() - started_ts)
                self.gen_seconds += duration
                self.gen_count += 1
                stat = self.gen_stats.get(res_key)
                if stat is None:
                    self.gen_stats[res_key] = [duration, 1]
                else:
                    stat[0] += duration
                    stat[1] += 1
            self.priority_active = None
            self.current_started = None
            self.current_res_key = ""
            if ok:
                self.priority_done += 1
            elif not stopped:
                self.priority_fail += 1
        if ok:
            self.log(f"✓ 插队完成：{name} → {Path(result).name}", "ok")
            return "ok"
        if stopped:
            self.log(f"⏹ 插队已停止：{name}", "warn")
            return "stopped"
        self.log(f"✗ 插队失败：{name} - {result}", "err")
        return "conn" if conn else "fail"

    # ---------- 主循环 ----------
    def _record_result(self, filename, ok, result):
        data = {
            "input_name": filename,
            "ok": bool(ok),
            "message": str(result),
            "ts": time.time(),
        }
        if ok:
            path = Path(result)
            data["output_name"] = path.name
            data["output_path"] = str(path)
            try:
                data["output_mtime"] = path.stat().st_mtime
            except OSError:
                data["output_mtime"] = None
            control_path = Path(self.output_folder) / "control" / filename
            if control_path.is_file():
                data["control_name"] = filename
                try:
                    data["control_mtime"] = control_path.stat().st_mtime
                except OSError:
                    data["control_mtime"] = None
        with self.lock:
            self.last_result = data

    def _save_progress(self, index):
        # 断点和运行摘要一起落盘：服务中断/重启后仍能看到已有进度
        with self.lock:
            summary = {
                "success": self.success,
                "fail": self.fail,
                "total": self.total,
                "resumed_at": index,
                "completed": False,
                "finished_at": 0.0,
            }
        try:
            self.store.update(
                {"start_index": index, "last_run": summary}, save=True)
        except OSError as e:
            self.log(f"⚠ 保存断点失败：{e}", "warn")

    def _run(self, settings, images, start, processor):
        total = len(images)
        i = start
        reason = "done"

        # 清理上次异常退出可能留在 ComfyUI input 的本工具临时文件
        comfy_input = getattr(self, "comfy_input_folder", "")
        if comfy_input:
            try:
                stale = cleanup_staged_inputs(comfy_input)
            except Exception:
                stale = 0
            if stale:
                self.log(f"清理 ComfyUI input 残留临时文件 {stale} 个", "warn")

        try:
            while i < total or self._priority_count():
                if self.stop_event.is_set():
                    reason = "stopped"
                    break

                # 暂停点：图片之间才生效
                while not self.pause_event.is_set():
                    if self.stop_event.wait(0.2):
                        break
                if self.stop_event.is_set():
                    reason = "stopped"
                    break

                live = self.store.get()
                prompt = (live.get("prompt") or "").strip()
                lora = live.get("lora", "") if processor.has_lora_node else None
                checkpoint = (live.get("checkpoint", "")
                              if processor.has_checkpoint else None)
                steps = live.get("steps", 9)
                resize = live.get("resize_longest_edge", 2048)
                resolution = live.get("resolution", 1536)

                # 插队任务优先：处理完直接回到循环，不推进主批次索引
                item = self._pop_priority()
                if item is not None:
                    status = self._process_priority_item(
                        item, live, processor)
                    if status == "conn":
                        reason = "error"
                        break
                    if status == "stopped":
                        reason = "stopped"
                        break
                    continue

                if i >= total:
                    break

                filename = images[i]
                input_path = os.path.join(self.input_folder, filename)
                # 用本张实际生效的缩放设置推算输出分辨率，作为统计分组
                res_key = _resolution_bucket(input_path, resize)
                with self.lock:
                    self.index = i
                    self.current_file = filename
                    self.current_started = time.time()
                    self.current_res_key = res_key

                # 断点先落盘：处理这张时若断电，下次启动会从这张重新开始
                self._save_progress(i)
                self.log(f"[{i + 1}/{total}] 处理 {filename}", "info")

                ok, result = False, ""
                try:
                    workflow = processor.load_workflow()
                    ok, result = processor.process_image(
                        workflow,
                        input_path,
                        self.output_folder,
                        os.path.join(self.output_folder, "control"),
                        os.path.join(self.output_folder, "target"),
                        prompt,
                        lora,
                        checkpoint,
                        resize,
                        resolution_value=resolution,
                        steps_value=steps,
                        stop_check=self.stop_event.is_set,
                        comfy_input_folder=getattr(
                            self, "comfy_input_folder", ""),
                        control_pool=getattr(self, "control_pool", None),
                    )
                except Exception as e:  # 单张异常不拖垮整个批次
                    ok, result = False, f"处理异常：{e}"

                if self.stop_event.is_set():
                    with self.lock:
                        self.current_started = None
                        self.current_res_key = ""
                        if ok:
                            # 停止请求发出时这张刚好生成完成，仍计入成功
                            self.success += 1
                    self._record_result(filename, ok, result)
                    if ok:
                        self.log(f"✓ {filename} → {Path(result).name}"
                                 "（停止前已完成）", "ok")
                    else:
                        self.log("⏹ 处理已停止", "warn")
                    reason = "stopped"
                    break

                # ComfyUI 在运行中断线：中止批次但不推进断点，
                # ComfyUI 恢复后从这张继续，避免整批图片被连续标记失败
                if not ok and str(result).startswith("ComfyUI 连接失败"):
                    with self.lock:
                        self.current_started = None
                        self.current_res_key = ""
                        self.fail += 1
                    self._record_result(filename, False, result)
                    self.log(f"✗ {filename} - {result}", "err")
                    self.log("⏸ ComfyUI 连接中断，批次已中止；"
                             "断点保留，恢复后将从这张继续", "warn")
                    reason = "error"
                    break

                if ok:
                    now = time.time()
                    with self.lock:
                        self.success += 1
                        if self.current_started is not None:
                            duration = max(0.0, now - self.current_started)
                            self.gen_seconds += duration
                            self.gen_count += 1
                            key = self.current_res_key or ""
                            item = self.gen_stats.get(key)
                            if item is None:
                                self.gen_stats[key] = [duration, 1]
                            else:
                                item[0] += duration
                                item[1] += 1
                        self.current_started = None
                        self.current_res_key = ""
                    self._record_result(filename, True, result)
                    self.log(f"✓ {filename} → {Path(result).name}", "ok")
                else:
                    with self.lock:
                        self.fail += 1
                        self.current_started = None
                    self._record_result(filename, False, result)
                    self.log(f"✗ {filename} - {result}", "err")

                i += 1
        except Exception as e:
            self.log(f"✗ 批次异常终止：{e}", "err")
            reason = "error"
        finally:
            self._finish(i, total, reason)

    def _finish(self, i, total, reason):
        resumed_at = 0
        if i < total:
            resumed_at = max(0, min(i, total - 1))

        finished_normally = (i >= total) and reason != "error"
        with self.lock:
            priority_only = self.priority_only
            pending_batch = self.queued_batch
            launch_pending = None
            cancelled_pending = False
            if pending_batch is not None:
                self.queued_batch = None
                # 只有插队重生成正常跑完才自动接上排队的批量任务；
                # 被停止或异常中断则取消，避免在异常状态下直接开整批
                if (reason == "done" and not self.stopping
                        and not self.stop_event.is_set()):
                    launch_pending = pending_batch
                else:
                    cancelled_pending = True

            # 收尾瞬间可能有新任务加入待执行列表（入队时本次运行还没
            # 标记结束）。在这里同一把锁内检查并续跑，避免任务被落下。
            # 若有排队的批量任务，直接交给批量运行处理（循环里插队仍优先）。
            if (launch_pending is None
                    and reason == "done" and self.priority
                    and not self.stopping
                    and not self.stop_event.is_set()):
                self.log("⏭ 继续处理新加入的插队任务", "warn")
                self._thread = threading.Thread(
                    target=self._run,
                    args=(self.store.get(), [], 0, self.processor),
                    daemon=True,
                    name="a2r-priority",
                )
                self._thread.start()
                return

            self.running = False
            self.paused = False
            self.stopping = False
            self.current_started = None
            self.current_res_key = ""
            self.finished_at = time.time()
            self.completed = finished_normally
            # priority_only 保留到下一次 start()：空闲时界面仍能显示
            # 上一次是插队运行及其摘要
            if self.total:
                self.index = min(self.index, self.total - 1)
            self.pause_event.set()
            if priority_only:
                self.last_summary = (
                    f"插队成功 {self.priority_done} · "
                    f"失败 {self.priority_fail}")
            else:
                summary = (f"成功 {self.success} · 失败 {self.fail} · "
                           f"共 {self.total} 张")
                if self.priority_done or self.priority_fail:
                    summary += (f" · 插队成功 {self.priority_done}"
                                f" / 失败 {self.priority_fail}")
                self.last_summary = summary
            finish_summary = self.last_summary
            last_run = {
                "success": self.success,
                "fail": self.fail,
                "total": self.total,
                "resumed_at": resumed_at,
                "completed": finished_normally,
                "finished_at": self.finished_at,
                "avg_seconds": round(self.gen_seconds / self.gen_count, 2)
                if self.gen_count else 0.0,
                "folder": self.input_folder,
            }
            queued = len(self.priority)

            # 只处理插队任务的运行不是主批次，不改动断点与上次运行摘要
            if not priority_only:
                try:
                    self.store.update(
                        {"start_index": resumed_at, "last_run": last_run},
                        save=True)
                except OSError as e:
                    self.log(f"⚠ 保存断点失败：{e}", "warn")

            if finished_normally:
                self.log(f"🎉 处理完成：{finish_summary}", "ok")
            elif reason == "error":
                self.log(f"✗ 批次异常结束：{finish_summary}", "err")
            elif priority_only:
                self.log(f"⏹ 已停止：{finish_summary}", "warn")
            else:
                self.log(
                    f"⏹ 已停止：{finish_summary}；"
                    f"下次将从第 {resumed_at + 1} 张（索引 {resumed_at}）继续",
                    "warn",
                )
            if cancelled_pending:
                self.log(
                    "⚠ 已取消排队中的批量任务"
                    f"（共 {len(pending_batch['images'])} 张），"
                    "请重新点击「开始处理」", "warn")
            if queued:
                if launch_pending is not None:
                    self.log(f"⏭ 待执行列表仍有 {queued} 张，"
                             "将在批量任务中优先处理", "warn")
                else:
                    self.log(f"⏭ 待执行列表仍有 {queued} 张，"
                             "将在下次开始时优先处理", "warn")

            if launch_pending is not None:
                pb = launch_pending
                self.log(
                    f"⏳ 排队的批量任务自动开始：共 {len(pb['images'])} 张，"
                    f"从索引 {pb['start']} 开始", "ok")
                self._launch_batch_locked(
                    pb["settings"], pb["images"], pb["start"],
                    pb["processor"], pb["control_pool"],
                    pb["comfy_input_folder"], pb["comfy_input_ok"],
                    queued=True)
                return

            # 文件夹队列：当前文件夹正常跑完（且没有待处理插队任务）时，
            # 自动接续队列里的下一个输入/输出文件夹；仅插队重生成结束时，
            # 若当前主任务已完成/无有效任务且队列非空，也同样自动接续
            next_task = None
            should_try_next = (
                finished_normally
                and reason == "done"
                and not self.stopping
                and not self.stop_event.is_set()
                and (not priority_only
                     or self._should_promote_queue_on_start(
                         self.store.get())))
            if should_try_next:
                try:
                    next_task = self._take_next_folder_locked()
                except Exception as e:
                    self.log(f"⚠ 读取文件夹队列失败：{e}", "warn")
                    next_task = None

            if next_task is None:
                return

            s2, images2 = next_task
            remaining = len(s2.get("folder_queue") or [])
            self.log(
                f"📁 文件夹队列自动接续：共 {len(images2)} 张，从索引 0 开始"
                f"（队列还剩 {remaining} 个）", "ok")
            cif = (s2.get("comfy_input_folder") or "").strip()
            self._launch_batch_locked(
                s2, images2, 0, self.processor, self.control_pool,
                cif, bool(cif) and os.path.isdir(cif),
                queued=True, from_queue=True)

RUNNER = BatchRunner(
    STORE,
    os.environ.get("ANIME2REAL_COMFY") or "127.0.0.1:8188",
)

_COMFY_STATUS_LOCK = threading.Lock()
_COMFY_STATUS = {"t": 0.0, "data": None}


# ============================================================
# 对比组扫描（沿用原查看器逻辑）
# ============================================================

def scan_pairs(job_path):
    """按主文件名配对 control/ 与 target/ 中的图片。

    只返回已经生成 target 的对比组：control 已复制但还没出图的条目、
    以及输入文件夹里尚未处理的原图，都不再提前出现在列表里。

    顺序完全按生成时间（target 的修改时间，旧→新；同时间按文件名），
    不再维护固定浏览顺序：重新生成的组按新的生成时间排到末尾。
    """
    job_path = Path(job_path)
    control_dir = job_path / "control"
    target_dir = job_path / "target"

    cinfo, tinfo = {}, {}
    for d, info in ((control_dir, cinfo), (target_dir, tinfo)):
        if d.is_dir():
            try:
                for p in d.iterdir():
                    if p.is_file() and p.suffix.lower() in IMAGE_EXTS:
                        info.setdefault(p.stem, p)
            except OSError:
                pass

    all_stems = set(cinfo) | set(tinfo)
    pairs = []
    for stem in all_stems:
        c, t = cinfo.get(stem), tinfo.get(stem)
        try:
            c_m = c.stat().st_mtime if c else None
            t_m = t.stat().st_mtime if t else None
        except OSError:
            continue
        max_m = max((x for x in (c_m, t_m) if x is not None), default=0.0)
        pairs.append({
            "name": stem,
            "control_name": c.name if c else None,
            "target_name": t.name if t else None,
            "has_control": c is not None,
            "has_target": t is not None,
            "control_from_input": False,
            "control_mtime": c_m,
            "target_mtime": t_m,
            "max_mtime": max_m,
        })

    # 只保留已经出图的对比组；control 已复制但 target 还没写入的条目跳过，
    # 等生成完成后再随列表刷新出现。顺序完全按生成时间（旧→新）。
    pairs = [p for p in pairs if p["has_target"]]
    pairs.sort(key=lambda p: ((p["target_mtime"] or 0.0), p["name"].lower()))
    return pairs


def pair_image_files(job, stem):
    """列出 output/control 与 output/target 中主文件名为 stem 的图片。

    删除对比组时按主文件名清理，因此同一个名字即使换过扩展名也能一起删掉。
    control 常是指向统一原图库的硬链接/符号链接，unlink 只去掉这一条链接，
    库里的原图不受影响。
    """
    files = []
    base = Path(job)
    for side in ("control", "target"):
        d = base / side
        if not d.is_dir():
            continue
        try:
            for p in d.iterdir():
                if p.suffix.lower() in IMAGE_EXTS and p.stem == stem \
                        and (p.is_file() or p.is_symlink()):
                    files.append(p)
        except OSError:
            continue
    return files


def safe_image_file(job, side, name):
    """解析对比图路径，并阻止目录穿越。允许 control 图是链接。"""
    if side not in ("control", "target"):
        return None
    if not job:
        return None
    if Path(name).suffix.lower() not in IMAGE_EXTS:
        return None
    return safe_file_in(Path(job) / side, name, allow_symlink=True)


# 正在读取这个文件的进程会让删除失败：Windows 报 WinError 32/33/5，
# 其它平台多是 EBUSY / EACCES / EAGAIN。
_BUSY_WINERRORS = {5, 32, 33}
_BUSY_ERRNOS = {errno.EACCES, errno.EBUSY, errno.EAGAIN}


def is_file_busy(err):
    """这个 OSError 是不是「文件正被别的进程读/写」。"""
    if not isinstance(err, OSError):
        return False
    if getattr(err, "winerror", None) in _BUSY_WINERRORS:
        return True
    if err.errno in _BUSY_ERRNOS:
        return True
    # 有些删除封装（回收站 / 安全删除）不保留 errno，只能看文案
    text = f"{getattr(err, 'strerror', '') or ''} {err}".lower()
    return any(hint in text for hint in (
        "being used", "in use", "aborted", "locked", "正在使用", "占用", "被锁定"))


def unlink_with_retry(path, attempts=6, base_delay=0.06):
    """删除一个文件，失败时退避重试。

    浏览器刚打开一张大图、服务端还在 send_file 或生成缩略图时，Windows 上
    这个文件是有读句柄的，立刻删除会报「另一个程序正在使用此文件」。
    这类占用通常只持续几百毫秒，退避重试几次就过去了。
    不按 errno 过滤：有的删除封装不保留 errno，宁多重试一会儿也不误报失败。
    返回 (是否已不存在, 最后一次异常)；删除成功或本来就不存在都算成功。
    """
    delay = base_delay
    last = None
    for idx in range(max(1, attempts)):
        try:
            path.unlink()
            return True, None
        except FileNotFoundError:
            return True, None
        except OSError as e:
            last = e
            if idx == attempts - 1:
                break
            time.sleep(delay)
            delay = min(delay * 1.7, 0.5)
    return False, last


# 图片 URL 自带 t=mtime，文件变化时 URL 会变，因此可以长期缓存；
# 同一张历史图片重复浏览时浏览器直接使用缓存，不再走网络。
IMAGE_CACHE_CONTROL = "private, max-age=604800, immutable"

# 远程/慢网络下的分级投递：首次给原图，重试一次就降到 1600，之后逐级变小。
# 3072px 的 PNG 动辄 3~6MB，走隧道时经常传到一半被掐断、再从头重传；
# 换成 1600px 的 JPEG（约 200~350KB）基本一次就能传完。
# 客户端也会显式带 w 参数（见 app.js 的 previewWidths），这里是兜底。
IMAGE_RETRY_MAX_SIDE = (None, 1600, 1200, 900, 720)

# 远程访问时「分辨率不变、只换编码」的 JPEG 质量。生成图要按原分辨率判质量，
# 所以不缩像素，只把 8MB 的 PNG 转成 q95 的 JPEG（约 1.2~1.6MB），
# 肉眼几乎无差，但传输体量降 4~5 倍——慢链路下这一条最能救命。
JPEG_REENCODE_QUALITY = 95
# 原图小于这个体积就没必要重编码了，省一次解码
JPEG_REENCODE_MIN_BYTES = 150 * 1024
# 远程访问标记，写进响应头方便排查「这次到底发的是原图还是降档图」
DELIVERY_HEADER = "X-A2R-Delivery"


def _parse_retry_n(raw):
    try:
        return max(0, min(9, int(raw)))
    except (TypeError, ValueError):
        return 0


def _deliver_image(f, retry_raw="", raw_w="", allow_downscale=True,
                   request: Request | None = None):
    """投递图片：本机原样发送；远程按需改编码 / 改尺寸。

    返回 (响应, 档位像素或 None, 实际发送的文件)。

    - 本机（回环 / 本机网卡）：永远发原始文件，格式和尺寸都不动。
    - 远程 + allow_downscale=False（生成图 target）：像素尺寸不动，
      只把 PNG 重编码成 q95 的 JPEG；这样"按原分辨率判质量"的前提不变，
      但体积从 ~8MB 降到 ~1.3MB，慢链路才有可能传完。
    - 远程 + allow_downscale=True（control / 输入原图）：先按显式 w 或
      重试档位缩小，缩不了再退到"原尺寸 JPEG"。

    降档 / 重编码的结果都落在缩略图缓存里，同一张只做一次。
    """
    if client_is_local(request):
        return send_image_file(f, "orig", request=request), None, f

    max_side = None
    if allow_downscale:
        if raw_w:
            try:
                max_side = max(320, min(3072, int(raw_w)))
            except ValueError:
                max_side = None
        if max_side is None and IMAGE_RETRY_MAX_SIDE:
            idx = min(_parse_retry_n(retry_raw), len(IMAGE_RETRY_MAX_SIDE) - 1)
            max_side = IMAGE_RETRY_MAX_SIDE[idx]

    served = f
    delivery = "orig"
    if max_side:
        small = _downscale_for_delivery(f, max_side)
        if small is not None:
            served = small
            delivery = f"jpeg-{max_side}px"

    if served is f:
        # 不需要缩像素（target 或原图本来就不大）：只换编码
        shrunk = _reencode_jpeg(f)
        if shrunk is not None:
            served = shrunk
            delivery = f"jpeg-q{JPEG_REENCODE_QUALITY}"

    return send_image_file(served, delivery, request=request), max_side, served


def _reencode_jpeg(src, quality=JPEG_REENCODE_QUALITY):
    """原分辨率重编码为 JPEG，返回缓存文件路径；不值得转时返回 None。

    不改像素尺寸，所以生成图仍按原始分辨率呈现；只去掉 PNG 的无损体积
    和元数据。重编码后反而更大（源本来就是高压缩 JPEG）就不转，
    让调用方继续发原文件。
    """
    try:
        st = os.stat(src)
    except OSError:
        return None
    if st.st_size < JPEG_REENCODE_MIN_BYTES:
        return None

    tag = f"jpeg{quality}"
    cache_path = _thumbnail_cache_path(src, tag)
    if cache_path is None:
        return None
    try:
        if cache_path.is_file() and cache_path.stat().st_size > 0:
            _touch_thumb_cache(cache_path)
            if cache_path.stat().st_size < st.st_size:
                return cache_path
            return None
    except OSError:
        pass

    try:
        from PIL import Image, ImageOps
    except ImportError:
        return None

    with _THUMB_GEN_SLOTS:
        try:
            if cache_path.is_file() and cache_path.stat().st_size > 0:
                _touch_thumb_cache(cache_path)
                if cache_path.stat().st_size < st.st_size:
                    return cache_path
                return None
        except OSError:
            pass
        tmp = None
        try:
            THUMB_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            with Image.open(str(src)) as im:
                im = ImageOps.exif_transpose(im)
                if im.mode in ("RGBA", "LA") or (
                        im.mode == "P" and "transparency" in im.info):
                    rgba = im.convert("RGBA")
                    bg = Image.new("RGB", rgba.size, (7, 11, 16))
                    bg.paste(rgba, mask=rgba.getchannel("A"))
                    im = bg
                else:
                    im = im.convert("RGB")
                fd, tmp = tempfile.mkstemp(
                    prefix=".thumb-", suffix=".jpg",
                    dir=str(THUMB_CACHE_DIR))
                with os.fdopen(fd, "wb") as fh:
                    # subsampling=2（4:2:0）对照片类生成图肉眼无差，体积再省三成
                    im.save(fh, "JPEG", quality=quality, optimize=True,
                            subsampling=2)
            if os.path.getsize(tmp) >= st.st_size:
                # 转完更大就没意义，直接放弃
                os.unlink(tmp)
                tmp = None
                return None
            os.replace(tmp, cache_path)
            tmp = None
            return cache_path
        except Exception:
            return None
        finally:
            if tmp:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass


def _downscale_for_delivery(src, max_side):
    """按需生成不超过 max_side 的 JPEG（复用缩略图缓存）。

    原图本身就不大于 max_side 时返回 None，让调用方直接发原图，
    避免无谓的重编码损失。
    """
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        with Image.open(str(src)) as im:
            width, height = im.size
    except Exception:
        return None
    if max(width, height) <= max_side:
        return None
    return _build_thumbnail(src, max_side)


# 有些 Python 的 mimetypes 表里 webp 是空的，这里补一份兜底
_FALLBACK_MIME = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
    ".webp": "image/webp", ".bmp": "image/bmp", ".gif": "image/gif",
}


def _image_mimetype(path):
    mime = mimetypes.guess_type(str(path))[0] or ""
    if mime.startswith("image/"):
        return mime
    return _FALLBACK_MIME.get(Path(path).suffix.lower(), "application/octet-stream")


# 单张图超过这个体积才走流式发送（避免单张超大图把内存吃掉）
INLINE_IMAGE_LIMIT = 64 * 1024 * 1024


def send_image_file(path, delivery=None, request: Request | None = None):
    """发送图片。

    绝大多数图先整个读进内存再响应：流式发送会在**整个响应周期**持有
    文件句柄，浏览器慢慢收图（或并发请求多）时文件一直处于「被占用」状态，
    用户紧接着点删除就会失败。读进内存只持有几十毫秒，删除基本不会撞上。
    超大文件仍走流式（Starlette FileResponse 支持 Range / 304），避免内存被
    单张图吃满。

    响应同时带上强缓存头与 ETag；小图在内存里处理 If-None-Match → 304，
    与旧版 Flask 的 make_conditional 行为保持一致。
    """
    p = Path(path)
    headers = {"Cache-Control": IMAGE_CACHE_CONTROL}
    if delivery:
        headers[DELIVERY_HEADER] = delivery
    try:
        size = p.stat().st_size
    except OSError:
        size = 0
    if size > INLINE_IMAGE_LIMIT:
        return FileResponse(p, media_type=_image_mimetype(p), headers=headers)
    try:
        data = p.read_bytes()
        st = p.stat()
    except OSError:
        return Response("Not Found", status_code=404, media_type="text/plain")

    etag = f"{st.st_mtime_ns:x}-{len(data):x}"
    headers["ETag"] = f'"{etag}"'
    if request is not None:
        inm = request.headers.get("if-none-match") or ""
        if inm:
            candidates = [c.strip() for c in inm.split(",")]
            if ("*" in candidates or f'"{etag}"' in candidates
                    or etag in candidates or f'W/"{etag}"' in candidates):
                return Response(status_code=304, headers=headers)
    return Response(content=data, media_type=_image_mimetype(p), headers=headers)


# 对比组抽屉的缩略图缓存。首屏只请求几个 192px 小图，避免一次拉取
# 大量 3072px 原图/生成图；缓存按“路径 + 修改时间 + 尺寸”寻址，
# 重新生成后 mtime 变化会自动生成新的缩略图。
#
# 放在项目侧 .cache/thumbs 而不是系统临时目录：Temp 会被磁盘清理 /
# 存储感知清空，那样每次重启都得把已经生成过的缩略图重做一遍。
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_LEGACY_THUMB_CACHE = Path(tempfile.gettempdir()) / "a2r_webui_thumbs"
THUMB_CACHE_DIR = Path(os.environ.get("ANIME2REAL_THUMB_CACHE")
                       or (_PROJECT_ROOT / ".cache" / "thumbs"))
THUMB_MAX_SIDE = 512



def _thumb_cache_ttl_seconds():
    """缩略图保留时长，默认 7 天；<=0 表示不按时间清理。"""
    raw = (os.environ.get("ANIME2REAL_THUMB_TTL_DAYS") or "").strip()
    try:
        days = float(raw) if raw else 7.0
    except ValueError:
        days = 7.0
    return max(0.0, days) * 86400.0


THUMB_CACHE_TTL = _thumb_cache_ttl_seconds()


def _default_thumb_workers():
    """并发解码路数：默认取本机逻辑核数的一半。

    3072px 原图解码 + LANCZOS 缩放基本全在 C 层跑（PIL 会释放 GIL），
    实测在 24 核机器上 1/4/12 路吞吐分别约 6/24/41 张每秒，
    接近线性扩展，所以按核数分而不是写死 4 路。
    """
    try:
        cores = os.cpu_count() or 4
    except Exception:
        cores = 4
    return max(2, min(32, cores // 2))


def _thumb_workers_setting():
    """允许用环境变量 ANIME2REAL_THUMB_WORKERS 覆盖（1~64）。"""
    raw = (os.environ.get("ANIME2REAL_THUMB_WORKERS") or "").strip()
    if raw:
        try:
            return max(1, min(64, int(raw)))
        except ValueError:
            pass
    return _default_thumb_workers()


_THUMB_GEN_SLOTS = threading.BoundedSemaphore(_thumb_workers_setting())


def _touch_thumb_cache(path):
    """命中时刷新 mtime，让清理按「最近使用」而不是「生成时间」算。

    浏览器对图片有 7 天强缓存，实际请求很少，所以这里只在超过 1 小时
    才真的写一次 utime，避免每次请求都落一次元数据写。
    """
    try:
        if time.time() - path.stat().st_mtime > 3600:
            os.utime(path, None)
    except OSError:
        pass


def _migrate_legacy_thumb_cache():
    """把旧版本存在系统临时目录里的缩略图搬到项目侧，避免重新生成。"""
    try:
        if _LEGACY_THUMB_CACHE.resolve() == THUMB_CACHE_DIR.resolve():
            return 0
        if not _LEGACY_THUMB_CACHE.is_dir():
            return 0
        legacy = list(_LEGACY_THUMB_CACHE.glob("*.jpg"))
        if not legacy:
            return 0
        THUMB_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        moved = 0
        for src in legacy:
            dst = THUMB_CACHE_DIR / src.name
            if dst.exists():
                continue  # 键相同即内容相同，直接丢掉旧副本
            try:
                os.replace(src, dst)  # 同盘是原子重命名
            except OSError:
                try:
                    shutil.copy2(src, dst)
                    os.unlink(src)
                except OSError:
                    continue
            moved += 1
        return moved
    except Exception:
        return 0


def _prune_thumb_cache(max_age=None, now=None):
    """删除超过保留期没再用过的缩略图，以及写入失败留下的临时文件。

    返回 (删除个数, 释放字节数)。默认按 THUMB_CACHE_TTL（7 天）判定。
    """
    max_age = THUMB_CACHE_TTL if max_age is None else max_age
    now = time.time() if now is None else now
    removed = 0
    freed = 0
    try:
        if not THUMB_CACHE_DIR.is_dir():
            return 0, 0
        entries = list(THUMB_CACHE_DIR.iterdir())
    except OSError:
        return 0, 0
    for p in entries:
        try:
            if not p.is_file():
                continue
            if p.name.startswith(".thumb-"):
                limit = 3600.0        # 崩溃残留的临时文件，给 1 小时宽限
            elif p.suffix.lower() == ".jpg":
                if max_age <= 0:
                    continue          # 关闭清理
                limit = max_age
            else:
                continue
            st = p.stat()
            if now - st.st_mtime <= limit:
                continue
            size = st.st_size
            p.unlink()
            removed += 1
            freed += size
        except OSError:
            continue
    return removed, freed


_thumb_janitor_lock = threading.Lock()
_thumb_janitor_started = False


def start_thumb_cache_janitor(interval=6 * 3600):
    """后台线程定期清理过期缩略图（daemon，不影响进程退出）。"""
    global _thumb_janitor_started
    with _thumb_janitor_lock:
        if _thumb_janitor_started:
            return False
        _thumb_janitor_started = True

    def loop():
        while True:
            time.sleep(interval)
            try:
                removed, freed = _prune_thumb_cache()
                if removed:
                    _console_write(
                        f"🧹 缩略图缓存清理：{removed} 个过期文件"
                        f"，释放 {freed / 1048576:.1f} MB")
            except Exception:
                pass

    threading.Thread(target=loop, daemon=True, name="thumb-cache-janitor").start()
    return True


def _thumbnail_cache_path(src, max_side):
    try:
        st = os.stat(src)
    except OSError:
        return None
    key = hashlib.sha256(
        f"{os.path.normcase(os.path.abspath(str(src)))}|"
        f"{st.st_mtime_ns}|{st.st_size}|{max_side}".encode("utf-8")
    ).hexdigest()
    return THUMB_CACHE_DIR / f"{key}.jpg"


def _build_thumbnail(src, max_side):
    """生成（或复用）缩略图，返回缓存文件路径；不可用时返回 None。"""
    cache_path = _thumbnail_cache_path(src, max_side)
    if cache_path is None:
        return None
    try:
        if cache_path.is_file() and cache_path.stat().st_size > 0:
            _touch_thumb_cache(cache_path)   # 命中即记为「最近使用过」
            return cache_path
    except OSError:
        pass
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return None

    # 限制并发解码：滚动时浏览器会同时请求多个缩略图
    with _THUMB_GEN_SLOTS:
        try:
            if cache_path.is_file() and cache_path.stat().st_size > 0:
                _touch_thumb_cache(cache_path)
                return cache_path
        except OSError:
            pass
        tmp = None
        try:
            THUMB_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            with Image.open(str(src)) as im:
                try:
                    im.draft("RGB", (max_side * 2, max_side * 2))
                except Exception:
                    pass
                im = ImageOps.exif_transpose(im)
                if im.mode in ("RGBA", "LA") or (
                        im.mode == "P" and "transparency" in im.info):
                    rgba = im.convert("RGBA")
                    bg = Image.new("RGB", rgba.size, (7, 11, 16))
                    bg.paste(rgba, mask=rgba.getchannel("A"))
                    im = bg
                else:
                    im = im.convert("RGB")
                im.thumbnail((max_side, max_side), Image.LANCZOS)
                fd, tmp = tempfile.mkstemp(
                    prefix=".thumb-", suffix=".jpg",
                    dir=str(THUMB_CACHE_DIR))
                with os.fdopen(fd, "wb") as f:
                    im.save(f, "JPEG", quality=82, optimize=True)
            os.replace(tmp, cache_path)
            tmp = None
            return cache_path
        except Exception:
            return None
        finally:
            if tmp:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass


# ============================================================
# 局域网 IP / 查看器状态
# ============================================================

def get_lan_ips():
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    return sorted(ips)


_LOCAL_ADDRESS_CACHE = {"t": 0.0, "addrs": set()}


def _local_addresses():
    """服务端自身的网卡地址，缓存 60 秒，网络切换后自动刷新。"""
    now = time.time()
    if now - _LOCAL_ADDRESS_CACHE["t"] > 60:
        _LOCAL_ADDRESS_CACHE["addrs"] = set(get_lan_ips())
        _LOCAL_ADDRESS_CACHE["t"] = now
    return _LOCAL_ADDRESS_CACHE["addrs"]


def client_is_local(request: Request | None = None):
    """判断请求是否来自本机：回环地址或服务端自身的网卡 IP。

    远程（平板/手机/其他电脑）访问时返回 False，界面进入省流模式，
    关闭历史目录与对比组浏览，只保留控制台与实时预览。
    原 Flask 版直接读全局 request.remote_addr，这里显式传入请求对象。
    """
    client = getattr(request, "client", None)
    addr = ((getattr(client, "host", "") or "") if client else "")
    addr = addr.strip().lower()
    if not addr:
        return False
    # IPv4-mapped IPv6（如 ::ffff:127.0.0.1 / ::ffff:192.168.x.x）
    plain = addr[7:] if addr.startswith("::ffff:") else addr
    if (plain == "::1" or plain == "localhost"
            or plain.startswith("127.")):
        return True
    try:
        return plain in {ip.lower() for ip in _local_addresses()}
    except Exception:
        return False


def _same_path(a, b):
    """比较两个路径是否指向同一位置（忽略大小写与分隔符差异）。"""
    try:
        return (os.path.normcase(os.path.normpath(a))
                == os.path.normcase(os.path.normpath(b)))
    except (TypeError, ValueError):
        return False


def default_output_for_input(input_folder):
    """输出文件夹留空时的默认输出目录：<DEFAULT_OUTPUT_ROOT>/<输入文件夹同名>。"""
    inp = _norm_folder_path(input_folder)
    if not inp:
        return ""
    name = os.path.basename(inp.rstrip("\\/"))
    if not name:
        return ""
    root = _norm_folder_path(DEFAULT_OUTPUT_ROOT)
    if not root:
        return ""
    return _norm_folder_path(os.path.join(root, name))


def _task_info_document(settings, started_ts, started_text, updated_ts,
                        total_images=None, comfy_address=""):
    """构造任务说明文件内容（JSON 可读格式）。

    包含任务启动时间、所用工作流/模型、提示词、参数与目录信息；重生成
    （插队重生成）不写入也不更新这份说明。
    """
    return {
        "started_at": started_text,
        "started_at_ts": started_ts,
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S",
                                    time.localtime(updated_ts)),
        "updated_at_ts": updated_ts,
        "input_folder": settings.get("input_folder", ""),
        "output_folder": settings.get("output_folder", ""),
        "workflow": settings.get("workflow", ""),
        "lora": settings.get("lora", ""),
        "checkpoint": settings.get("checkpoint", ""),
        "prompt": settings.get("prompt", ""),
        "steps": settings.get("steps", 9),
        "resize_longest_edge": settings.get("resize_longest_edge", 2048),
        "resolution": settings.get("resolution", 1536),
        "shuffle_order": bool(settings.get("shuffle_order")),
        "start_index": _as_int(settings.get("start_index"), 0),
        "total_images": total_images,
        "control_pool_enabled": bool(settings.get("control_pool_enabled", True)),
        "control_pool_folder": settings.get("control_pool_folder", ""),
        "comfy_input_folder": settings.get("comfy_input_folder", ""),
        "comfy_address": comfy_address,
    }


def load_viewer_settings():
    """读取浏览设置。

    新版只有两项：mode = output / custom，custom = 用户指定的目录。
    旧版文件（root / job / manual / extras）在这里一次性迁移过来：
    manual=True 视为自定义目录，路径取旧 root。
    """
    data = read_json(VIEWER_STATE_FILE, {})
    if not isinstance(data, dict):
        data = {}
    mode = data.get("mode")
    if mode not in ("output", "custom"):
        mode = "custom" if data.get("manual") else "output"
    custom = data.get("custom")
    if not isinstance(custom, str):
        custom = ""
    custom = custom.strip()
    if not custom and mode == "custom" and isinstance(data.get("root"), str):
        custom = data["root"].strip()
    return {"mode": mode, "custom": _norm_folder_path(custom)}


def save_viewer_settings(mode, custom=""):
    mode = "custom" if mode == "custom" else "output"
    custom = _norm_folder_path(custom)
    try:
        atomic_write_json(VIEWER_STATE_FILE, {"mode": mode, "custom": custom})
        return True
    except OSError:
        return False


def detect_output_folder():
    """当前输出文件夹，用于查看器自动定位。"""
    out = (STORE.get().get("output_folder") or "").strip()
    if not out:
        return ""
    p = Path(out)
    return str(p) if p.is_dir() else ""


def resolve_viewer_settings():
    cur = load_viewer_settings()
    auto = detect_output_folder()
    # 自定义模式但没存路径（异常残留）：退回输出模式，别留个空浏览目标
    if cur["mode"] == "custom" and cur["custom"]:
        path = cur["custom"]
        return {
            "mode": "custom",
            "custom": path,
            "root": path,
            "job": path,
            "detected": auto,
            "exists": bool(path) and Path(path).is_dir(),
        }
    # 输出模式：始终跟着当前输出文件夹
    return {
        "mode": "output",
        "custom": cur["custom"],
        "root": auto,
        "job": auto,
        "detected": auto,
        "exists": bool(auto),
    }


# ============================================================
# 路由：页面与静态资源
# ============================================================

@app.get("/", include_in_schema=False)
def index():
    index_file = WEBUI_DIR / "index.html"
    if not index_file.is_file():
        return Response(
            "前端资源缺失：请确认 tools/comfyui/webui/index.html 存在",
            status_code=500, media_type="text/plain")
    return FileResponse(index_file, media_type="text/html",
                        headers={"Cache-Control": "no-cache"})


@app.middleware("http")
async def _no_stale_assets(request: Request, call_next):
    """页面与前端脚本每次都要回源校验（304 仍然很快）。

    以前 /static/app.js 没有缓存头，浏览器会按启发式规则自己缓存：
    升级后可能出现新 index.html 配旧 app.js，按钮取不到元素、事件绑不上，
    表现就是「点了没反应」。图片接口有自己的一周强缓存，不受影响。
    """
    response = await call_next(request)
    path = request.url.path or ""
    if path == "/" or path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


# ============================================================
# 路由：网页版配置 / 参数 / 模型 / 预设
# ============================================================

@config_router.get("/config")
def api_config(request: Request, reload: str = ""):
    reload_requested = reload == "1"
    if reload_requested and not RUNNER.running:
        STORE.reload()

    workflows = []
    loras = {}
    lora_warnings = {}
    # 工作流 JSON 被删掉的配置不再下发给界面
    available_workflows = set(
        ComfyUIBatchProcessor.available_workflow_names())
    for name, cfg in ComfyUIBatchProcessor.WORKFLOW_CONFIGS.items():
        if name not in available_workflows:
            continue
        workflows.append({
            "name": name,
            "has_lora": bool(cfg.get("has_lora")),
            "has_checkpoint": bool(cfg.get("has_checkpoint")),
            "has_steps": bool(cfg.get("steps_node")),
            "steps_node": cfg.get("steps_node", ""),
            "has_resolution": bool(cfg.get("resolution_node")),
            "resolution_node": cfg.get("resolution_node", ""),
            "lora_default": cfg.get("lora_default", ""),
            "lora_search_subdir": cfg.get("lora_search_subdir", ""),
        })
        if cfg.get("has_lora"):
            files, warning = scan_lora_models(
                name, force=reload_requested)
            loras[name] = files
            if warning:
                lora_warnings[name] = warning

    checkpoints, ckpt_warning = scan_checkpoint_models(
        force=reload_requested)

    # 远程与本机共用同一份对比浏览设置：远程也能浏览对比组与历史任务目录
    local_client = client_is_local(request)
    viewer = resolve_viewer_settings()

    return {
        "ok": True,
        "comfy": RUNNER.comfy_address,
        "server_epoch": SERVER_EPOCH,
        "local_client": local_client,
        "workflows": workflows,
        "default_workflow": _first_workflow(),
        "loras": loras,
        "lora_warnings": lora_warnings,
        "checkpoints": checkpoints,
        "checkpoint_warning": ckpt_warning,
        "checkpoint_default": r"Qwen-Image-Edit-Remix-AIO-v2.0.safetensors",
        "presets": load_presets(),
        "keyword_presets": load_keyword_presets(),
        "settings": STORE.payload(),
        "default_output_root": DEFAULT_OUTPUT_ROOT,
        "viewer": viewer,
        "input_exts": list(INPUT_EXTS),
        "models_root": str(MODELS_ROOT),
    }


@config_router.get("/batch-settings")
def api_batch_settings_get():
    return {"ok": True, "settings": STORE.payload()}


@config_router.post("/batch-settings", openapi_extra=JSON_BODY_OPENAPI)
def api_batch_settings_post(data: dict = Depends(require_json_body)):
    patch = {k: v for k, v in data.items() if k in SETTINGS_KEYS}
    ignored = []
    # 仅重生成运行期间批量任务尚未开始，允许照常编辑/保存批量参数
    # （方便边重生成边配好排队要用的文件夹与参数）；排队后恢复锁定
    priority_configurable = (RUNNER.running and RUNNER.priority_only
                             and not RUNNER.queued_batch)
    if RUNNER.running and not priority_configurable:
        ignored = [k for k in patch if k not in RUNNING_EDITABLE]
        patch = {k: v for k, v in patch.items() if k in RUNNING_EDITABLE}
    try:
        STORE.update(patch, save=True)
    except OSError as e:
        return {"ok": False, "error": f"保存参数失败：{e}",
                "settings": STORE.payload()}
    # 参数改动实时同步进当前任务的说明文件（task_info.json）
    RUNNER.sync_task_info()
    return {"ok": True, "ignored": ignored, "settings": STORE.payload()}


@config_router.get("/models")
def api_models(kind: str = "", force: str = "", workflow: str = ""):
    force_reload = force == "1"
    if kind == "lora":
        files, warning = scan_lora_models(workflow, force=force_reload)
        return {"ok": True, "kind": "lora", "workflow": workflow,
                "files": files, "warning": warning}
    if kind == "checkpoint":
        files, warning = scan_checkpoint_models(force=force_reload)
        return {"ok": True, "kind": "checkpoint",
                "files": files, "warning": warning}
    return {"ok": False, "error": "未知的模型类型"}


@config_router.post("/presets", openapi_extra=JSON_BODY_OPENAPI)
def api_presets(data: dict = Depends(require_json_body)):
    action = data.get("action", "")
    text = data.get("text", "")
    if data.get("kind") == "keyword":
        ok, error, keyword = update_keyword_presets(action, text)
        return {"ok": ok, "error": error, "keyword_presets": keyword}
    ok, error, presets = update_presets(action, text)
    return {"ok": ok, "error": error, "presets": presets}


@config_router.get("/input-list")
def api_input_list(folder: str = ""):
    if not folder:
        return {"ok": True, "folder": "", "count": 0,
                "first": "", "last": "", "exists": False}
    if not Path(folder).is_dir():
        return {"ok": False, "error": "目录不存在", "count": 0}
    images = list_input_images(folder)
    return {
        "ok": True,
        "folder": folder,
        "exists": True,
        "count": len(images),
        "first": images[0] if images else "",
        "last": images[-1] if images else "",
    }


@config_router.post("/resume-index", openapi_extra=JSON_BODY_OPENAPI)
def api_resume_index(data: dict = Depends(require_json_body)):
    """扫描输出文件夹，自动填入继续执行的起始索引。"""
    if RUNNER.running and not (RUNNER.priority_only and not RUNNER.queued_batch):
        return JSONResponse(status_code=409,
                            content={"ok": False,
                                     "error": "任务运行中，暂不能自动定位"})

    # 同步界面当前选择的文件夹/顺序，避免防抖保存尚未落盘时算错位置
    patch = {}
    if isinstance(data.get("input_folder"), str):
        patch["input_folder"] = data["input_folder"].strip()
    if isinstance(data.get("output_folder"), str):
        patch["output_folder"] = data["output_folder"].strip()
    if isinstance(data.get("shuffle_order"), bool):
        patch["shuffle_order"] = data["shuffle_order"]
    if patch:
        try:
            STORE.update(patch, save=True)
        except OSError as e:
            return {"ok": False, "error": f"保存参数失败：{e}"}

    s = STORE.get()
    input_folder = s.get("input_folder") or ""
    output_folder = (s.get("output_folder") or "").strip()
    if not input_folder or not os.path.isdir(input_folder):
        return {"ok": False, "error": "请先选择有效的输入文件夹"}
    if not output_folder:
        # 与开始处理保持一致：输出留空默认 <root>/<输入文件夹同名>
        output_folder = default_output_for_input(input_folder)
    if not output_folder:
        return {"ok": False, "error": "请先选择输出文件夹"}

    result = compute_resume_index(
        input_folder, output_folder,
        shuffle=bool(s.get("shuffle_order")))
    if not result.get("ok"):
        return result
    result["output_folder"] = output_folder
    # 后面都已生成、只剩中间缺口时不动索引：存下来会变成越界的 start_index
    if not result["all_done"] and not result["at_end"]:
        try:
            STORE.update({"start_index": result["index"]}, save=True)
        except OSError as e:
            result["ok"] = False
            result["error"] = f"保存断点失败：{e}"
            return result
        RUNNER.sync_task_info()
    result["settings"] = STORE.payload()
    return result


# ============================================================
# 路由：运行控制 / 状态 / 输入图片
# ============================================================

# ---------- 附加文件夹队列 ----------

@run_router.post("/folder-queue/add", openapi_extra=JSON_BODY_OPENAPI)
def api_folder_queue_add(data: dict = Depends(require_json_body)):
    ok, error, queue, auto_started, auto_error = RUNNER.add_folder_queue(
        data.get("input_folder"), data.get("output_folder"))
    return {"ok": ok, "error": error, "folder_queue": queue,
            "auto_started": bool(auto_started), "auto_error": auto_error}


@run_router.post("/folder-queue/remove", openapi_extra=JSON_BODY_OPENAPI)
def api_folder_queue_remove(data: dict = Depends(require_json_body)):
    ok, error, queue = RUNNER.remove_folder_queue(data.get("index"))
    return {"ok": ok, "error": error, "folder_queue": queue}


@run_router.post("/folder-queue/clear", openapi_extra=JSON_BODY_OPENAPI)
def api_folder_queue_clear(_data: dict = Depends(require_json_body)):
    ok, error, queue = RUNNER.clear_folder_queue()
    return {"ok": ok, "error": error, "folder_queue": queue}


@run_router.post("/run/start", openapi_extra=JSON_BODY_OPENAPI)
def api_run_start(data: dict = Depends(require_json_body)):
    patch = data.get("settings") if isinstance(data.get("settings"), dict) else None
    ok, error, queued = RUNNER.start(patch)
    return {"ok": ok, "error": error, "queued": bool(queued),
            "phase": "running" if (ok or RUNNER.running) else "idle"}


@run_router.post("/run/pause", openapi_extra=JSON_BODY_OPENAPI)
def api_run_pause(_data: dict = Depends(require_json_body)):
    ok, error = RUNNER.pause()
    return {"ok": ok, "error": error}


@run_router.post("/run/resume", openapi_extra=JSON_BODY_OPENAPI)
def api_run_resume(_data: dict = Depends(require_json_body)):
    ok, error = RUNNER.resume()
    return {"ok": ok, "error": error}


@run_router.post("/run/stop", openapi_extra=JSON_BODY_OPENAPI)
def api_run_stop(_data: dict = Depends(require_json_body)):
    ok, error = RUNNER.stop()
    return {"ok": ok, "error": error}


@run_router.post("/requeue", openapi_extra=JSON_BODY_OPENAPI)
def api_requeue(data: dict = Depends(require_json_body)):
    """把当前浏览的对比组原图加入插队重生成队列。"""
    # 同步界面刚改过的生成参数，避免防抖保存尚未落盘时用旧提示词
    settings = data.get("settings")
    if isinstance(settings, dict):
        configurable = (not RUNNER.running) or (
            RUNNER.priority_only and not RUNNER.queued_batch)
        keys = set(SETTINGS_KEYS) if configurable else set(RUNNING_EDITABLE)
        patch = {k: v for k, v in settings.items() if k in keys}
        if patch:
            try:
                STORE.update(patch, save=True)
            except OSError as e:
                return {"ok": False, "error": f"保存参数失败：{e}"}

    # 弹窗里单独改的提示词：只跟这一条插队任务走，不写入 STORE，
    # 因此不会改动右侧参数或其他任务；未提供/留空时沿用当前提示词。
    prompt_override = data.get("prompt")
    if not isinstance(prompt_override, str):
        prompt_override = None

    ok, error, info = RUNNER.enqueue_regenerate(
        data.get("job", ""),
        data.get("name", ""),
        data.get("control_name", ""),
        from_input=bool(data.get("from_input")),
        prompt=prompt_override,
    )
    return {"ok": ok, "error": error, **info}


@run_router.post("/requeue/remove", openapi_extra=JSON_BODY_OPENAPI)
def api_requeue_remove(data: dict = Depends(require_json_body)):
    ok, error = RUNNER.remove_priority(data.get("id"))
    return {"ok": ok, "error": error}


@run_router.post("/requeue/clear", openapi_extra=JSON_BODY_OPENAPI)
def api_requeue_clear(_data: dict = Depends(require_json_body)):
    return {"ok": True, "removed": RUNNER.clear_priority()}


@run_router.get("/status")
def api_status(since: str = "0"):
    return RUNNER.snapshot(since)


@run_router.get("/comfy-status")
def api_comfy_status():
    now = time.time()
    with _COMFY_STATUS_LOCK:
        if _COMFY_STATUS["data"] and now - _COMFY_STATUS["t"] < 4:
            return _COMFY_STATUS["data"]
    try:
        r = requests.get(f"http://{RUNNER.comfy_address}/system_stats",
                         timeout=2)
        data = {"ok": bool(r.ok), "address": RUNNER.comfy_address,
                "error": "" if r.ok else f"HTTP {r.status_code}"}
    except requests.RequestException as e:
        data = {"ok": False, "address": RUNNER.comfy_address,
                "error": str(e)}
    with _COMFY_STATUS_LOCK:
        _COMFY_STATUS["t"] = now
        _COMFY_STATUS["data"] = data
    return data


@run_router.get("/input-image")
def api_input_image(request: Request, name: str = "", retry: str = "",
                    w: str = ""):
    retry_raw = (retry or "").strip()
    folder = STORE.get().get("input_folder", "")
    f = safe_file_in(folder, name)
    if f is None:
        tag = f"重试 {_parse_retry_n(retry_raw)}" if retry_raw else "首次"
        _console_write(f"⚠ 原图请求失败：input/{name}（{tag}）")
        return Response("Not Found", status_code=404, media_type="text/plain")
    resp, max_side, served = _deliver_image(
        f, retry_raw, (w or "").strip(), request=request)
    if retry_raw:
        if served is f:
            note = ""
        elif max_side:
            note = f"，降到 {max_side}px"
        else:
            note = "，原分辨率转 JPEG"
        _console_write(f"✅ 原图重试成功：input/{name}（重试 {_parse_retry_n(retry_raw)}{note}）")
    return resp


@run_router.get("/thumb")
def api_thumb(request: Request, job: str = "", side: str = "", name: str = "",
              from_input: str = Query("", alias="input"), w: str = "256"):
    """对比组列表用的小缩略图（Pillow 不可用时退回原图）。"""
    from_input_flag = from_input == "1"
    max_side = _as_int(w, 256)
    max_side = min(THUMB_MAX_SIDE, max(64, max_side))

    if from_input_flag:
        folder = STORE.get().get("input_folder", "")
        f = safe_file_in(folder, name)
    else:
        f = safe_image_file(job, side, name)
    if f is None:
        return Response("Not Found", status_code=404, media_type="text/plain")

    thumb = _build_thumbnail(f, max_side)
    if thumb is None:
        # 没有 Pillow 或图片解码失败时退回原图，列表功能不受影响
        return send_image_file(f, request=request)
    return send_image_file(thumb, request=request)


# ============================================================
# 路由：对比查看器（保留原查看器全部 API）
# ============================================================

@viewer_router.get("/settings")
def api_settings():
    return {"ok": True, **resolve_viewer_settings()}


@viewer_router.post("/save", openapi_extra=JSON_BODY_OPENAPI)
def api_save(data: dict = Depends(require_json_body)):
    mode = "custom" if str(data.get("mode") or "") == "custom" else "output"
    custom = data.get("custom")
    if not isinstance(custom, str):
        custom = ""
    return {"ok": save_viewer_settings(mode, custom)}


@viewer_router.get("/autodetect")
def api_autodetect():
    auto = detect_output_folder()
    if not auto:
        return {
            "ok": False,
            "error": "未找到输出文件夹记录（请先选择输出文件夹）",
        }
    return {"ok": True, "root": auto, "job": auto}


_PICK_FOLDER_LOCK = threading.Lock()


def pick_folder_dialog(initial=""):
    """在服务端机器上弹出系统文件夹选择窗口，返回 (ok, path 或错误信息)。

    用独立 Python 子进程跑 tkinter，避免 GUI 事件循环和 Web 服务线程
    互相干扰；用户取消时 path 为空字符串。
    """
    if not _PICK_FOLDER_LOCK.acquire(blocking=False):
        return False, "已有一个系统文件夹选择窗口打开中"
    out_path = ""
    try:
        fd, out_path = tempfile.mkstemp(prefix="a2r_pick_", suffix=".txt")
        os.close(fd)
        script = (
            "import sys, tkinter as tk\n"
            "from tkinter import filedialog\n"
            "root = tk.Tk()\n"
            "root.withdraw()\n"
            "root.attributes('-topmost', True)\n"
            "path = filedialog.askdirectory(\n"
            "    parent=root, title='选择文件夹',\n"
            "    initialdir=(sys.argv[1] or None), mustexist=True)\n"
            "with open(sys.argv[2], 'w', encoding='utf-8') as f:\n"
            "    f.write(path or '')\n"
            "root.destroy()\n"
        )
        initial_dir = initial if (initial and os.path.isdir(initial)) else ""
        proc = subprocess.run(
            [sys.executable, "-c", script, initial_dir, out_path],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=600)
        if proc.returncode != 0:
            return False, "系统文件夹选择窗口打开失败（当前环境可能没有图形界面）"
        with open(out_path, "r", encoding="utf-8") as f:
            chosen = f.read().strip()
        return True, chosen
    except subprocess.TimeoutExpired:
        return False, "系统文件夹选择窗口等待超时"
    except OSError as e:
        return False, f"系统文件夹选择失败：{e}"
    finally:
        _PICK_FOLDER_LOCK.release()
        if out_path:
            try:
                os.remove(out_path)
            except OSError:
                pass


@viewer_router.post("/pick-folder", openapi_extra=JSON_BODY_OPTIONAL_OPENAPI)
def api_pick_folder(data: dict | None = Depends(optional_json_body)):
    initial = ""
    if isinstance(data, dict) and isinstance(data.get("path"), str):
        initial = data["path"].strip()
    ok, result = pick_folder_dialog(initial)
    if not ok:
        return {"ok": False, "error": result}
    return {"ok": True, "path": result, "cancelled": not result}


@viewer_router.get("/dirs")
def api_dirs(path: str = ""):
    if not path:
        drives = [f"{d}:\\" for d in string.ascii_uppercase
                  if os.path.exists(f"{d}:\\")]
        return {"ok": True, "path": "", "parent": None, "entries": drives,
                "drive": True}

    p = Path(path)
    if not p.is_dir():
        return {"ok": False, "error": "目录不存在"}

    try:
        entries = sorted(
            (e.name for e in p.iterdir()
             if e.is_dir() and not e.name.startswith((".", "$"))),
            key=str.lower,
        )
    except OSError:
        entries = []
    parent = str(p.parent) if p.parent != p else None
    return {"ok": True, "path": str(p), "parent": parent,
            "entries": entries, "drive": False}


@viewer_router.get("/jobs")
def api_jobs(root: str = ""):
    rp = Path(root)
    jobs = []

    def qualifies(d):
        return (d / "control").is_dir() or (d / "target").is_dir()

    is_job = rp.is_dir() and qualifies(rp)
    if rp.is_dir():
        if is_job:
            jobs.append(str(rp))
        try:
            subdirs = sorted((e for e in rp.iterdir() if e.is_dir()),
                             key=lambda e: e.name.lower())
        except OSError:
            subdirs = []
        for sub in subdirs:
            if qualifies(sub):
                jobs.append(str(sub))
        if not jobs:
            jobs.append(str(rp))
    return {"ok": True, "root": root, "jobs": jobs, "is_job": is_job}


_FOLDER_SCAN_BUDGET = 4000
# 全盘兜底查找：目录层数上限与最多扫多少个目录（够找到 J:\save\现实\test\xxx 这种）
_FOLDER_DEEP_BUDGET = 60000
_FOLDER_DEEP_DEPTH = 5
_FOLDER_SKIP_DIRS = {
    "windows", "$recycle.bin", "system volume information", "program files",
    "program files (x86)", "programdata", "appdata", "node_modules", ".git",
    ".venv", "venv", "__pycache__", "$windows.~bt", "recovery", "perflogs",
    "msocache", "onedrivetemp", "config.msi", "temp", "tmp",
}


def _folder_hits(name, shallow, deep, budget=_FOLDER_SCAN_BUDGET,
                 depth=2, children=None, deadline=None):
    """在给定目录里找名为 name 的子目录，返回 [(绝对路径, 修改时间)]。

    shallow 只看一级（base/name）；deep 按 depth 层逐层展开（默认 2 层，
    即 base/sub/name，和旧行为一致）。children 是拖拽时读到的子项名，用来在
    多个同名目录里认出真正被拖进来的那一个；deadline 是时间上限（秒级时间戳），
    到点就停，避免在超大目录树上卡太久。
    """
    low = name.lower()
    wanted = {c.lower() for c in (children or []) if c}
    hits, seen = [], set()

    def add(p):
        try:
            ap = os.path.abspath(p)
        except OSError:
            return
        key = os.path.normcase(ap)
        if key in seen or not os.path.isdir(ap):
            return
        seen.add(key)
        try:
            mt = os.stat(ap).st_mtime
        except OSError:
            mt = 0.0
        hits.append((ap, mt))

    for base in shallow:
        add(os.path.join(base, name))

    scanned = 0
    for base in deep:
        queue = deque([(base, 0)])
        while queue:
            cur, lvl = queue.popleft()
            if lvl >= depth:
                continue
            try:
                entries = list(os.scandir(cur))
            except OSError:
                continue
            for e in entries:
                scanned += 1
                if scanned > budget:
                    return hits
                if deadline and not scanned % 256 and time.time() > deadline:
                    return hits
                try:
                    if not e.is_dir():
                        continue
                except OSError:
                    continue
                if e.name.lower() in _FOLDER_SKIP_DIRS:
                    continue
                if e.name.lower() == low:
                    add(e.path)
                    continue        # 命中的目录不再往里钻，省扫描预算
                queue.append((e.path, lvl + 1))
    if wanted:
        # 拖拽时能读到里面的子项名：先按子项筛一遍，命中的排前面
        matched = [(p, mt) for p, mt in hits
                   if _folder_has_any_child(p, wanted)]
        if matched:
            return matched
    return hits


def _folder_has_any_child(folder, wanted, limit=400):
    """目录里是否有 children 里列出的任一项（用拖拽读到的名字验身）。"""
    try:
        for i, e in enumerate(os.scandir(folder)):
            if i >= limit:
                break
            if e.name.lower() in wanted:
                return True
    except OSError:
        return False
    return False


def _clipboard_paths(limit=8):
    """读 Windows 剪贴板里的文件/文件夹路径（CF_HDROP）。

    资源管理器里 Ctrl+C 复制文件夹时，浏览器只会给出「文件列表」，网页拿不到
    绝对路径；本机服务直接把剪贴板里的路径读出来最省事。
    """
    if os.name != "nt":
        return []
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:
        return []
    CF_HDROP = 15
    user32 = ctypes.windll.user32
    shell32 = ctypes.windll.shell32
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = ctypes.c_void_p
    user32.CloseClipboard.restype = wintypes.BOOL

    paths = []
    if not user32.OpenClipboard(None):
        return []
    try:
        handle = user32.GetClipboardData(CF_HDROP)
        if not handle:
            return []
        count = shell32.DragQueryFileW(ctypes.c_void_p(handle), 0xFFFFFFFF,
                                       None, 0)
        for i in range(min(int(count or 0), limit)):
            buf = ctypes.create_unicode_buffer(32768)
            if shell32.DragQueryFileW(ctypes.c_void_p(handle), i, buf, 32768):
                if buf.value:
                    paths.append(buf.value)
    except Exception:
        return []
    finally:
        try:
            user32.CloseClipboard()
        except Exception:
            pass
    return paths


@viewer_router.get("/resolve-folder")
def api_resolve_folder(name: str = "", hint: str = "", children: str = ""):
    """把拖进输入框的文件夹名解析成完整路径。

    浏览器出于安全不向网页暴露拖入项的绝对路径，只给文件夹名。这里先在本机
    几个合理位置按名字找（含拖拽时读到的子项名做验身），找不到再按层数展开
    全盘找一次；仍然没有就让前端提示用剪贴板路径，绝不乱猜。
    """
    name = (name or "").strip().strip('"')
    hint = (hint or "").strip().strip('"')
    child_names = [c for c in (children or "").split("|") if c][:20]
    if not name:
        return {"ok": False, "error": "缺少文件夹名"}
    # 传进来的已经是完整路径时直接返回（前端遇到 file:// 时会走这条）
    if os.path.isabs(name) and os.path.isdir(name):
        return {"ok": True, "path": os.path.abspath(name),
                "matches": 1, "multiple": False}
    if name in (".", "..") or any(c in name for c in '\\/:*?"<>|'):
        return {"ok": False, "error": "文件夹名无效"}

    shallow, deep, bases, seen = [], [], [], set()

    def add_base(p, is_deep):
        if not isinstance(p, str) or not p.strip():
            return
        try:
            ap = os.path.abspath(p.strip())
        except OSError:
            return
        if not os.path.isdir(ap):
            return
        key = os.path.normcase(ap)
        if key in seen:
            return
        seen.add(key)
        bases.append(ap)
        (deep if is_deep else shallow).append(ap)

    add_base(hint, True)
    if hint:
        add_base(os.path.dirname(hint), True)
    settings = STORE.get()
    for key in ("output_folder", "input_folder"):
        p = (settings.get(key) or "").strip()
        if p:
            add_base(os.path.dirname(p), True)
    home = os.path.expanduser("~")
    add_base(home, True)
    for sub in ("Desktop", "Documents", "Downloads", "桌面", "文档", "下载"):
        add_base(os.path.join(home, sub), False)
    for letter in string.ascii_uppercase:
        root_dir = letter + ":" + os.sep
        if os.path.exists(root_dir):
            add_base(root_dir, False)

    hits = _folder_hits(name, shallow, deep, children=child_names)
    if not hits:
        # 附近没有：逐个基目录按层展开找（每个基目录单独给预算，
        # 免得 C 盘把额度吃光，导致目标盘根本没轮到；整体限时 12s）
        deadline = time.time() + 12
        for base_dir in bases:
            if time.time() > deadline:
                break
            hits = _folder_hits(name, [], [base_dir],
                                budget=_FOLDER_DEEP_BUDGET,
                                depth=_FOLDER_DEEP_DEPTH,
                                children=child_names, deadline=deadline)
            if hits:
                break
    hits.sort(key=lambda it: it[1], reverse=True)
    if not hits:
        return {"ok": False, "error": "没有找到同名文件夹"}
    return {"ok": True, "path": hits[0][0], "matches": len(hits),
            "multiple": len(hits) > 1,
            "candidates": [p for p, _ in hits[:5]]}


@viewer_router.get("/clipboard-folder")
def api_clipboard_folder(name: str = ""):
    """读本机剪贴板里的文件夹路径（资源管理器 Ctrl+C 复制后可用）。"""
    name = (name or "").strip()
    paths = _clipboard_paths()
    dirs = [p for p in paths if os.path.isdir(p)]
    if name:
        # 带了名字就必须对得上，绝不拿剪贴板里别的目录顶替
        low = name.lower()
        dirs = [p for p in dirs
                if os.path.basename(p.rstrip("\\/")).lower() == low]
    if not dirs:
        return {"ok": False, "error": "剪贴板里没有这个文件夹的路径"}
    return {"ok": True, "path": os.path.abspath(dirs[0]),
            "matches": len(dirs), "multiple": len(dirs) > 1,
            "candidates": [os.path.abspath(p) for p in dirs[:5]]}


@viewer_router.get("/state")
def api_state(request: Request, root: str = "", job: str = "", view: str = ""):
    local_client = client_is_local(request)
    if not job and not root:
        # 首次进入（尤其是远程）时还没有浏览设置：回填自动识别的输出目录
        auto = detect_output_folder()
        if auto:
            job = root = auto
        else:
            return {"ok": True, "local_client": local_client, "root": "",
                    "job": "", "exists": False, "count": 0, "latest": None,
                    "view_pair": None}
    jp = Path(job) if job else Path(root)
    if not jp.is_dir():
        return {"ok": True, "local_client": local_client, "root": root,
                "job": job, "exists": False, "count": 0, "latest": None,
                "view_pair": None}
    pairs = scan_pairs(jp)
    # 跟随最新取生成时间最晚的一张；列表里都是已生成的
    latest = (max(pairs, key=lambda p: p["target_mtime"] or p["max_mtime"])
              if pairs else None)
    # 当前正在查看的那一对的最新状态：被重新生成或被删除后，
    # 前端不用翻页就能原地刷新
    view_pair = (next((p for p in pairs if p["name"] == view), None)
                 if view else None)
    return {"ok": True, "local_client": local_client, "root": root,
            "job": job, "exists": True, "count": len(pairs),
            "latest": latest, "view_pair": view_pair}


@viewer_router.get("/pairs")
def api_pairs(job: str = ""):
    jp = Path(job)
    if not jp.is_dir():
        return {"ok": True, "job": job, "pairs": []}
    return {"ok": True, "job": job, "pairs": scan_pairs(jp)}


@viewer_router.post("/pair/delete", openapi_extra=JSON_BODY_OPENAPI)
def api_pair_delete(data: dict = Depends(require_json_body)):
    """真正删除一组对比图：output/control 与 output/target 里同名的图片。

    只动这两个目录里的图片文件（以及指向它们的待执行项）：
    输入文件夹、统一原图库和生成逻辑都不受影响。control 若是硬链接或
    符号链接，unlink 只去掉这条链接，库里的原图仍在。
    这一对正在生成时拒绝删除，避免刚删完又被写回来。
    """
    job = str(data.get("job") or "").strip()
    raw = str(data.get("name") or "").strip()
    if not raw or raw != os.path.basename(raw) or ".." in raw:
        return {"ok": False, "error": "参数无效"}
    stem = Path(raw).stem
    if not job or not stem:
        return {"ok": False, "error": "参数无效"}
    jp = Path(job)
    if not jp.is_dir():
        return {"ok": False, "error": "对比图目录不存在"}
    if RUNNER.pair_busy(jp, stem):
        return {"ok": False, "error": "这一对正在生成，稍后再删除"}
    files = pair_image_files(jp, stem)
    if not files:
        return {"ok": False, "error": "这一对已经没有图片文件"}

    deleted, failed = [], []
    busy = False
    for f in files:
        gone, err = unlink_with_retry(f)
        if gone:
            deleted.append(f"{f.parent.name}/{f.name}")
            continue
        still_busy = is_file_busy(err)
        busy = busy or still_busy
        reason = "正在被读取" if still_busy else (
            getattr(err, "strerror", None) or str(err))
        failed.append(f"{f.parent.name}/{f.name}（{reason}）")
    dropped = RUNNER.drop_priority_for(jp, stem)
    message = f"已删除「{stem}」的 {len(deleted)} 个文件"
    if dropped:
        message += f"，并从待执行移除 {dropped} 项"
    error = ""
    if failed:
        message += f"；{len(failed)} 个删除失败"
        # 占用是瞬时的：给一句能指导用户的话，而不是把 WinError 原样甩出来
        error = ("图片正被读取（刚打开的大图或缩略图还没读完），稍后再删一次即可"
                 if busy else "；".join(failed))
    _console_write(f"🗑 {message}：{jp}")
    return {"ok": not failed, "deleted": deleted, "failed": failed,
            "dropped": dropped, "count": len(deleted), "busy": busy,
            "error": error}


@viewer_router.get("/image")
def api_image(request: Request, job: str = "", side: str = "", name: str = "",
              retry: str = "", w: str = ""):
    retry_raw = (retry or "").strip()
    tag = f"重试 {_parse_retry_n(retry_raw)}" if retry_raw else "首次"
    f = safe_image_file(job, side, name)
    if f is None:
        _console_write(f"⚠ 图片请求失败：{side}/{name}（{tag}）")
        return Response("Not Found", status_code=404, media_type="text/plain")

    # 生成图（target）始终发原图，按原分辨率判质量；control 才按 w / 重试次数降档
    resp, max_side, served = _deliver_image(
        f, retry_raw, (w or "").strip(),
        allow_downscale=(side == "control"), request=request)
    if retry_raw:
        if served is f:
            note = ""
        elif max_side:
            note = f"，降到 {max_side}px"
        else:
            note = "，原分辨率转 JPEG"
        _console_write(f"✅ 图片重试成功：{side}/{name}（{tag}{note}）")
    return resp


# ============================================================
# 路由注册 / 静态资源挂载
# ============================================================

app.include_router(config_router)
app.include_router(run_router)
app.include_router(viewer_router)

# 对应 Flask 的 static_folder=WEBUI_DIR, static_url_path="/static"
app.mount("/static", StaticFiles(directory=str(WEBUI_DIR)), name="static")


# ============================================================
# 入口
# ============================================================

def main():
    parser = argparse.ArgumentParser(
        description="批量动漫转写实 · 网页版控制台与对比查看器")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT,
                        help=f"监听端口（默认 {DEFAULT_PORT}）")
    parser.add_argument("--host", default="0.0.0.0",
                        help="监听地址（默认 0.0.0.0，局域网可访问）")
    parser.add_argument("--comfy",
                        default=os.environ.get("ANIME2REAL_COMFY")
                        or "127.0.0.1:8188",
                        help="ComfyUI 地址，host:port（默认 127.0.0.1:8188）")
    parser.add_argument("--no-browser", action="store_true",
                        help="启动时不自动打开浏览器")
    parser.add_argument("--http-log", action="store_true",
                        help="输出每个 HTTP 请求日志（默认关闭，避免浏览器轮询刷屏）")
    args = parser.parse_args()

    RUNNER.comfy_address = args.comfy

    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleTitleW(
                "批量动漫转写实 · 网页控制台")
        except Exception:
            pass

    # 缩略图缓存迁移、清理与定时清理线程已挪到 lifespan（见文件上方），
    # 这样用 `uvicorn batch_anime2real_viewer:app` 启动时也会执行。
    ips = get_lan_ips()
    print("=" * 60)
    print("批量动漫转写实 · 网页版控制台已启动")
    print(f"本机访问:   http://127.0.0.1:{args.port}")
    if ips:
        for ip in ips:
            print(f"局域网访问: http://{ip}:{args.port}")
        print("平板/手机需与电脑连同一 Wi-Fi，在浏览器打开上面地址即可")
    print(f"ComfyUI:    http://{args.comfy}")
    print(f"参数状态:   {STATE_FILE}")
    print(f"提示词预设: {PRESETS_FILE}")
    ttl_note = (f"保留 {THUMB_CACHE_TTL / 86400:.0f} 天"
                if THUMB_CACHE_TTL > 0 else "不按时间清理")
    print(f"缩略图缓存: {THUMB_CACHE_DIR}（{_THUMB_GEN_SLOTS._value} 路并发解码，{ttl_note}）")
    print("日志输出到本窗口；按 Ctrl+C 或直接关闭窗口即可停止服务")
    print("(HTTP 轮询日志默认关闭，需要时加 --http-log)")
    print("(如无法访问,请检查 Windows 防火墙是否放行 Python)")
    print("=" * 60)

    if not args.no_browser:
        threading.Timer(
            1.0, lambda: webbrowser.open(f"http://127.0.0.1:{args.port}")
        ).start()

    # 用 Uvicorn 启动 FastAPI。保持单进程单 worker：
    # RUNNER / STORE / 缩略图信号量都是模块级单例，多 worker 会各跑一份状态。
    # access_log 对应原来的 --http-log（默认关掉，避免浏览器轮询刷屏）。
    try:
        uvicorn.run(
            app,
            host=args.host,
            port=args.port,
            access_log=args.http_log,
            log_level="info" if args.http_log else "warning",
        )
    except KeyboardInterrupt:
        _console_write("\n⏹ 已停止网页服务；若任务中断，下次启动会从断点继续")
    except SystemExit as e:
        # uvicorn 绑定端口失败时会打印错误并 sys.exit(1)，这里还原旧版的提示
        if e.code in (0, None):
            raise
        message = (f"端口 {args.port} 被占用，请换一个端口重试："
                   f"--port 其他端口")
        print(message)
        # 控制台可能被重定向或无控制台，再用弹窗兜底
        try:
            import tkinter as tk
            from tkinter import messagebox
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror("启动失败", message)
            root.destroy()
        except Exception:
            pass
        sys.exit(1)


if __name__ == "__main__":
    main()
