#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
批量动漫转写实 · 网页版（控制台 + 对比查看器）

把原桌面版与局域网查看器的全部功能集成到浏览器：选择输入/输出文件夹、
提示词与预设、全自动/半自动模式、工作流 / LoRA / 步数 /
缩放 / 分辨率 / 起始索引、开始 / 暂停 / 继续 / 停止、进度与日志、实时双图预览、
半自动确认弹窗，以及全部对比组浏览功能。

处理核心位于 anime2real_core.py（不依赖 tkinter），网页服务与前端在
tools/comfyui 下运行。参数沿用原桌面版文件格式：
    batch_anime2real_state.json   全部界面参数 + 断点（原子写入）
    prompt_presets.json           提示词预设
    viewer_state.json             上次浏览的对比图根目录

批处理任务在服务端只有一个实例，多个浏览器会共享同一个运行状态；
只读浏览互不影响，开始/暂停/停止与半自动确认会对同一个任务生效。

输出目录结构：
    output/control/<原名>             原图副本（保留原扩展名）
    output/target/<主文件名>.<扩展名>   ComfyUI 生成的图片（原样写入字节）

用法:
    python batch_anime2real_viewer.py [--port 8765] [--no-browser]
                                     [--comfy 127.0.0.1:8188]
                                     [--host 0.0.0.0] [--http-log]

从启动器启动时会保留控制台窗口：显示启动信息与批处理日志，
按 Ctrl+C 或关闭窗口即可停止服务。HTTP 轮询日志默认关闭。

平板/手机连同一 Wi-Fi 后，浏览器访问 http://<本机局域网IP>:8765
(如无法访问,请检查 Windows 防火墙是否放行 Python)

环境变量（一般用于测试或自定义部署）:
    ANIME2REAL_STATE_FILE         覆盖参数状态文件路径
    ANIME2REAL_PRESETS_FILE       覆盖提示词预设文件路径
    ANIME2REAL_VIEWER_STATE_FILE  覆盖查看器状态文件路径
    ANIME2REAL_MODELS_ROOT        覆盖模型根目录（默认 J:\\models）
    ANIME2REAL_COMFY              ComfyUI 地址（同 --comfy）
"""

import argparse
import copy
import json
import logging
import os
import socket
import string
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from collections import deque
from pathlib import Path

import requests
from flask import Flask, jsonify, request, send_file, send_from_directory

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

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}
INPUT_EXTS = tuple(INPUT_EXTENSIONS)
MODES = ("全自动模式", "半自动模式")
RUNNING_EDITABLE = {"prompt", "lora", "checkpoint",
                    "resize_longest_edge", "resolution", "steps"}
SETTINGS_KEYS = {"input_folder", "output_folder", "prompt", "workflow",
                 "lora", "checkpoint",
                 "resize_longest_edge", "resolution", "steps",
                 "process_mode", "start_index", "shuffle_order",
                 "comfy_input_folder", "control_pool_folder",
                 "control_pool_enabled",
                 "last_run"}

DEFAULT_PORT = 8765
DEFAULT_PROMPT = "transform the image to realistic photograph"
SERVER_EPOCH = time.time_ns()

app = Flask(__name__, static_folder=str(WEBUI_DIR), static_url_path="/static")
# 前端资源更新后让浏览器重新验证，避免一直运行缓存里的旧版 app.js
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0
try:
    app.json.ensure_ascii = False
    app.json.sort_keys = False
except AttributeError:  # 兼容旧版 Flask
    pass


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
        "prompt": DEFAULT_PROMPT,
        "workflow": _first_workflow(),
        "lora": "",
        "checkpoint": "",
        "steps": 9,
        "resize_longest_edge": 2048,
        "resolution": 1536,
        "process_mode": "全自动模式",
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
    prompt = data.get("prompt")
    if isinstance(prompt, str):
        s["prompt"] = prompt
    workflow = data.get("workflow")
    if workflow in ComfyUIBatchProcessor.WORKFLOW_CONFIGS:
        s["workflow"] = workflow
    mode = data.get("process_mode")
    if mode in MODES:
        s["process_mode"] = mode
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
        }
    return s


def _json_body():
    """只接受 JSON 请求，避免其他网页用表单跨站触发处理动作。"""
    if not request.is_json:
        return None
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def compute_resume_index(input_folder, output_folder, shuffle=False):
    """扫描输出文件夹的 target/，计算第一个尚未生成的输入索引。

    判定规则：
    - 输入顺序与批处理完全一致（含固定乱序）；
    - target/ 中存在同名主文件名（stem）+ 图片扩展名、且大小 > 0 的文件，
      视为该输入已生成；
    - 返回第一个缺失的位置。从该位置继续执行，后面的缺口也会被依次补齐。

    只读操作，不创建/修改任何文件。
    """
    images = list_input_images(input_folder, shuffle=shuffle)
    base = {
        "ok": False, "total": len(images), "processed": 0, "index": 0,
        "all_done": False, "first_missing": "", "last_processed": "",
        "last_processed_index": -1,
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

    processed = 0
    last_index = -1
    first_missing = len(images)
    for i, name in enumerate(images):
        if Path(name).stem.lower() in stems:
            processed += 1
            last_index = i
        elif first_missing == len(images):
            first_missing = i

    all_done = first_missing >= len(images)
    return {
        "ok": True,
        "total": len(images),
        "processed": processed,
        "index": len(images) if all_done else first_missing,
        "all_done": all_done,
        "first_missing": "" if all_done else images[first_missing],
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
        self.waiting_semi = False
        self.stopping = False
        self.stop_event = threading.Event()
        self.pause_event = threading.Event()
        self.pause_event.set()
        self.semi_event = threading.Event()
        self.semi_decision = None
        self.semi_payload = None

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
        self.current_res_key = ""
        self.started_at = None
        self.finished_at = None
        self.last_result = None
        self.last_summary = ""
        self.completed = False

        self.input_folder = ""
        self.output_folder = ""
        self.mode = "全自动模式"
        self.processor = None

        self.logs = deque(maxlen=1000)
        self.log_seq = 0
        self._run_id = 0
        self._semi_token = 0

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
        if self.waiting_semi:
            return "waiting"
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
            semi = copy.deepcopy(self.semi_payload) \
                if self.waiting_semi else None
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
            return {
                "ok": True,
                "server_epoch": SERVER_EPOCH,
                "run_id": self._run_id,
                "phase": self._phase_locked(),
                "running": self.running,
                "paused": self.paused,
                "waiting_semi": self.waiting_semi,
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
                "semi": semi,
                "input_folder": self.input_folder,
                "output_folder": self.output_folder,
                "mode": self.mode,
                "logs": logs,
                "last_seq": self.log_seq,
            }

    # ---------- 控制 ----------
    def start(self, patch=None):
        with self.lock:
            if self.running:
                return False, "已有任务在运行，请先停止或等待完成"

        if isinstance(patch, dict):
            safe_patch = {k: v for k, v in patch.items()
                          if k in SETTINGS_KEYS}
            self.store.update(safe_patch, save=True)

        s = self.store.get()
        input_folder = s["input_folder"]
        output_folder = s["output_folder"]

        if not input_folder or not os.path.isdir(input_folder):
            return False, "请选择有效的输入文件夹"
        if not output_folder:
            return False, "请选择输出文件夹"

        comfy_input_folder = (s.get("comfy_input_folder") or "").strip()
        comfy_input_ok = bool(comfy_input_folder) and os.path.isdir(
            comfy_input_folder)

        images = list_input_images(input_folder,
                                   shuffle=bool(s.get("shuffle_order")))
        if not images:
            return False, "输入文件夹中没有图片（支持 .jpg / .jpeg / .png / .webp）"

        start = s["start_index"]
        if start < 0 or start >= len(images):
            return False, f"起始索引超出范围（0–{len(images) - 1}）"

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

        try:
            Path(output_folder).mkdir(parents=True, exist_ok=True)
            (Path(output_folder) / "control").mkdir(parents=True, exist_ok=True)
            (Path(output_folder) / "target").mkdir(parents=True, exist_ok=True)
        except OSError as e:
            return False, f"无法创建输出目录：{e}"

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
                "请先启动 ComfyUI 再开始处理")

        with self.lock:
            if self.running:
                return False, "已有任务在运行"

            self.running = True
            self.paused = False
            self.waiting_semi = False
            self.stopping = False
            self.stop_event.clear()
            self.pause_event.set()
            self.semi_event.clear()
            self.semi_decision = None
            self.semi_payload = None

            self.processor = processor
            self.input_folder = input_folder
            self.output_folder = output_folder
            self.comfy_input_folder = comfy_input_folder if comfy_input_ok else ""
            self.control_pool = control_pool
            self.mode = s["process_mode"]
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
            self._run_id += 1
            self._semi_token = 0

            self.log("─" * 20 + " 新的处理任务 " + "─" * 20)
            self.log(f"▶ 开始处理：共 {len(images)} 张，从索引 {start} 开始"
                     f"（{s['process_mode']}）")
            self.log(f"   输入：{input_folder}")
            self.log(f"   输出：{output_folder}")
            if comfy_input_folder:
                self.log("   ComfyUI input：" + comfy_input_folder
                         + ("" if comfy_input_ok else "（不可用，将退回旧版上传）"))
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

            self._thread = threading.Thread(
                target=self._run,
                args=(dict(s), images, start, processor),
                daemon=True,
                name="a2r-batch",
            )
            self._thread.start()
        return True, ""

    def pause(self):
        with self.lock:
            if not self.running:
                return False, "当前没有任务在运行"
            if self.paused:
                return False, "已经是暂停状态"
            self.paused = True
            self.pause_event.clear()
            if self.waiting_semi:
                self.log("⏸ 已请求暂停：确认后将在下一张开始前暂停", "warn")
            else:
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
            self.stopping = True
            self.stop_event.set()
            self.pause_event.set()
            if self.waiting_semi:
                self.semi_event.set()
            self.log("⏹ 正在停止…（等待当前 ComfyUI 请求结束）", "warn")
        return True, ""

    def decide(self, action, prompt=None):
        if action not in ("next", "retry", "stop"):
            return False, "无效操作"
        with self.lock:
            if not self.waiting_semi:
                return False, "当前不在等待确认状态"
            if self.semi_decision is not None:
                return False, "决定已提交，正在继续…"

            if isinstance(prompt, str):
                current = self.store.get().get("prompt", "")
                if prompt != current:
                    self.store.update({"prompt": prompt}, save=True)
                    self.log("✏ 提示词已更新（用于本次重试/后续图片）", "info")

            self.semi_decision = action
            if action == "stop":
                self.stopping = True
                self.stop_event.set()
            self.semi_event.set()
        return True, ""

    # ---------- 半自动确认 ----------
    def _wait_semi(self, next_index, images):
        next_file = images[next_index] if next_index < len(images) else ""
        after_file = (images[next_index + 1]
                      if next_index + 1 < len(images) else "")
        next_mtime = None
        if next_file:
            try:
                next_mtime = os.stat(
                    os.path.join(self.input_folder, next_file)).st_mtime
            except OSError:
                pass
        prompt = self.store.get().get("prompt", "")

        with self.lock:
            self._semi_token += 1
            self.waiting_semi = True
            self.semi_decision = None
            self.semi_payload = {
                "token": f"{self._run_id}:{self._semi_token}",
                "prompt": prompt,
                "next_file": next_file,
                "after_file": after_file,
                "next_mtime": next_mtime,
                "next_index": next_index,
                "total": len(images),
                "last_result": copy.deepcopy(self.last_result),
            }
            self.semi_event.clear()
            self.log("⏸ 等待人工确认（重新生成 / 下一张 / 停止）", "warn")

        decision = "stop"
        while True:
            if self.stop_event.is_set():
                decision = "stop"
                break
            if self.semi_event.wait(0.2):
                with self.lock:
                    decision = self.semi_decision or "stop"
                break

        with self.lock:
            self.waiting_semi = False
            self.semi_decision = None
            if self.stop_event.is_set():
                decision = "stop"

        if decision == "next":
            self.log("✓ 已确认，继续下一张", "ok")
        elif decision == "retry":
            self.log("↻ 重新生成当前图片…", "warn")
        else:
            self.log("⏹ 停止", "warn")
        return decision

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
            while i < total:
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

                if self.mode == "半自动模式":
                    decision = self._wait_semi(i + 1, images)
                    if decision == "stop":
                        reason = "stopped"
                        break
                    if decision == "retry":
                        continue
                    i += 1
                else:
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
            self.running = False
            self.paused = False
            self.waiting_semi = False
            self.stopping = False
            self.current_started = None
            self.current_res_key = ""
            self.finished_at = time.time()
            self.completed = finished_normally
            self.semi_payload = None
            if self.total:
                self.index = min(self.index, self.total - 1)
            self.pause_event.set()
            self.last_summary = (
                f"成功 {self.success} · 失败 {self.fail} · "
                f"共 {self.total} 张"
            )
            last_run = {
                "success": self.success,
                "fail": self.fail,
                "total": self.total,
                "resumed_at": resumed_at,
                "completed": finished_normally,
                "finished_at": self.finished_at,
            }

        try:
            self.store.update(
                {"start_index": resumed_at, "last_run": last_run}, save=True)
        except OSError as e:
            self.log(f"⚠ 保存断点失败：{e}", "warn")

        if finished_normally:
            self.log(f"🎉 处理完成：{self.last_summary}", "ok")
        elif reason == "error":
            self.log(f"✗ 批次异常结束：{self.last_summary}", "err")
        else:
            self.log(
                f"⏹ 已停止：{self.last_summary}；"
                f"下次将从第 {resumed_at + 1} 张（索引 {resumed_at}）继续",
                "warn",
            )


RUNNER = BatchRunner(
    STORE,
    os.environ.get("ANIME2REAL_COMFY") or "127.0.0.1:8188",
)

_COMFY_STATUS_LOCK = threading.Lock()
_COMFY_STATUS = {"t": 0.0, "data": None}


# ============================================================
# 对比组扫描（沿用原查看器逻辑）
# ============================================================

def scan_pairs(job_path, input_dir=None, shuffle=False):
    """按主文件名配对 control/ 与 target/ 中的图片。

    input_dir 不为空时，把输入文件夹里还没产出 control/target 的原图
    也作为"仅原图"条目加入（control_from_input=True），生成前的图片
    也能在左侧预览。

    shuffle=False：已生成的按时间"旧→新"，未生成的按文件名追加在后。
    shuffle=True ：整体按固定乱序的输入顺序排列，与执行顺序一致。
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
        max_m = max(x for x in (c_m, t_m) if x is not None)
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
    # 旧 → 新排列：最新一对在列表末尾，"上一对"看更早、"下一对"看更新
    pairs.sort(key=lambda p: p["max_mtime"])

    if input_dir:
        pending = {}
        try:
            for p in Path(input_dir).iterdir():
                if not p.is_file() or p.suffix.lower() not in IMAGE_EXTS:
                    continue
                if p.stem in cinfo or p.stem in tinfo or p.stem in pending:
                    continue
                try:
                    mtime = p.stat().st_mtime
                except OSError:
                    continue
                pending[p.stem] = {
                    "name": p.stem,
                    "control_name": p.name,
                    "target_name": None,
                    "has_control": True,
                    "has_target": False,
                    "control_from_input": True,
                    "control_mtime": mtime,
                    "target_mtime": None,
                    "max_mtime": mtime,
                }
        except OSError:
            pending = {}
        if shuffle:
            # 按固定乱序的执行顺序排列（已生成 + 未生成混排在同一序列里）
            order = {}
            for i, name in enumerate(
                    list_input_images(input_dir, shuffle=True)):
                order.setdefault(Path(name).stem, i)
            combined = pairs + list(pending.values())
            combined.sort(key=lambda p: (
                order.get(p["name"], len(order)), p["name"].lower()))
            return combined
        # 未处理的图片排在已生成对比之后，按文件名顺序衔接处理队列
        pairs.extend(sorted(pending.values(),
                            key=lambda p: p["name"].lower()))
    return pairs


def viewer_scan_options(job):
    """当前查看的目录恰好是本次输出文件夹时，返回 (输入目录, 是否乱序)。"""
    s = STORE.get()
    out = (s.get("output_folder") or "").strip()
    inp = (s.get("input_folder") or "").strip()
    if not out or not inp or not os.path.isdir(inp):
        return None, False
    try:
        same = (os.path.normcase(os.path.normpath(job))
                == os.path.normcase(os.path.normpath(out)))
    except (TypeError, ValueError):
        same = False
    if not same:
        return None, False
    return inp, bool(s.get("shuffle_order"))


def safe_image_file(job, side, name):
    """解析对比图路径，并阻止目录穿越。允许 control 图是链接。"""
    if side not in ("control", "target"):
        return None
    if not job:
        return None
    if Path(name).suffix.lower() not in IMAGE_EXTS:
        return None
    return safe_file_in(Path(job) / side, name, allow_symlink=True)


# 图片 URL 自带 t=mtime，文件变化时 URL 会变，因此可以长期缓存；
# 同一张历史图片重复浏览时浏览器直接使用缓存，不再走网络。
IMAGE_CACHE_CONTROL = "private, max-age=604800, immutable"


def send_image_file(path):
    resp = send_file(path, conditional=True)
    resp.headers["Cache-Control"] = IMAGE_CACHE_CONTROL
    return resp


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


def client_is_local():
    """判断请求是否来自本机：回环地址或服务端自身的网卡 IP。

    远程（平板/手机/其他电脑）访问时返回 False，界面进入省流模式，
    关闭历史目录与对比组浏览，只保留控制台与实时预览。
    """
    addr = (request.remote_addr or "").strip().lower()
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


def _clean_extra_dirs(value):
    """清洗临时添加的对比目录列表：只保留非空字符串并去重。"""
    if not isinstance(value, list):
        return []
    out = []
    seen = set()
    for item in value:
        if not isinstance(item, str):
            continue
        p = item.strip()
        if not p:
            continue
        key = p.rstrip("\\/").lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out[:30]


def load_viewer_settings():
    data = read_json(VIEWER_STATE_FILE, {})
    if not isinstance(data, dict):
        data = {}
    return {
        "root": data.get("root", "") if isinstance(data.get("root"), str) else "",
        "job": data.get("job", "") if isinstance(data.get("job"), str) else "",
        "manual": bool(data.get("manual", False)),
        "extras": _clean_extra_dirs(data.get("extras")),
    }


def save_viewer_settings(root, job, manual=True, extras=None):
    if extras is None:
        extras = load_viewer_settings()["extras"]
    try:
        atomic_write_json(VIEWER_STATE_FILE, {
            "root": root,
            "job": job,
            "manual": manual,
            "extras": _clean_extra_dirs(extras),
        })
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
    if auto and (not cur["manual"] or not Path(cur["root"]).is_dir()):
        # 正在查看手动添加的临时目录时，保持当前选择，不被自动跟随覆盖
        watching_extra = bool(cur["job"]) and Path(cur["job"]).is_dir() and any(
            cur["job"].rstrip("\\/").lower() == e.rstrip("\\/").lower()
            for e in cur["extras"])
        if watching_extra:
            return {
                "root": cur["root"],
                "job": cur["job"],
                "manual": False,
                "detected": auto,
                "extras": cur["extras"],
            }
        return {"root": auto, "job": auto, "manual": False,
                "detected": auto, "extras": cur["extras"]}
    return {
        "root": cur["root"],
        "job": cur["job"],
        "manual": cur["manual"],
        "detected": auto,
        "extras": cur["extras"],
    }


# ============================================================
# 路由：页面与静态资源
# ============================================================

@app.route("/")
def index():
    if not (WEBUI_DIR / "index.html").is_file():
        return ("前端资源缺失：请确认 tools/comfyui/webui/index.html 存在",
                500)
    resp = send_from_directory(WEBUI_DIR, "index.html")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


# ============================================================
# 路由：网页版配置 / 参数 / 模型 / 预设
# ============================================================

@app.route("/api/config")
def api_config():
    reload_requested = request.args.get("reload") == "1"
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

    # 远程访问只暴露当前输出目录用于实时预览，不返回历史浏览记录
    local_client = client_is_local()
    viewer = resolve_viewer_settings()
    if not local_client:
        auto = detect_output_folder()
        viewer = {"root": auto, "job": auto, "manual": False,
                  "detected": auto, "extras": []}

    return jsonify(
        ok=True,
        comfy=RUNNER.comfy_address,
        server_epoch=SERVER_EPOCH,
        local_client=local_client,
        workflows=workflows,
        default_workflow=_first_workflow(),
        loras=loras,
        lora_warnings=lora_warnings,
        checkpoints=checkpoints,
        checkpoint_warning=ckpt_warning,
        checkpoint_default=r"Qwen-Image-Edit-Remix-AIO-v2.0.safetensors",
        presets=load_presets(),
        settings=STORE.payload(),
        viewer=viewer,
        modes=list(MODES),
        input_exts=list(INPUT_EXTS),
        models_root=str(MODELS_ROOT),
    )


@app.route("/api/batch-settings", methods=["GET", "POST"])
def api_batch_settings():
    if request.method == "GET":
        return jsonify(ok=True, settings=STORE.payload())
    data = _json_body()
    if data is None:
        return jsonify(ok=False, error="需要 JSON 请求"), 415
    patch = {k: v for k, v in data.items() if k in SETTINGS_KEYS}
    ignored = []
    if RUNNER.running:
        ignored = [k for k in patch if k not in RUNNING_EDITABLE]
        patch = {k: v for k, v in patch.items() if k in RUNNING_EDITABLE}
    try:
        STORE.update(patch, save=True)
    except OSError as e:
        return jsonify(ok=False, error=f"保存参数失败：{e}",
                       settings=STORE.payload())
    return jsonify(ok=True, ignored=ignored, settings=STORE.payload())


@app.route("/api/models")
def api_models():
    kind = request.args.get("kind", "")
    force = request.args.get("force") == "1"
    if kind == "lora":
        workflow = request.args.get("workflow", "")
        files, warning = scan_lora_models(workflow, force=force)
        return jsonify(ok=True, kind="lora", workflow=workflow,
                       files=files, warning=warning)
    if kind == "checkpoint":
        files, warning = scan_checkpoint_models(force=force)
        return jsonify(ok=True, kind="checkpoint",
                       files=files, warning=warning)
    return jsonify(ok=False, error="未知的模型类型")


@app.route("/api/presets", methods=["POST"])
def api_presets():
    data = _json_body()
    if data is None:
        return jsonify(ok=False, error="需要 JSON 请求"), 415
    ok, error, presets = update_presets(
        data.get("action", ""), data.get("text", ""))
    return jsonify(ok=ok, error=error, presets=presets)


@app.route("/api/input-list")
def api_input_list():
    folder = request.args.get("folder", "")
    if not folder:
        return jsonify(ok=True, folder="", count=0,
                       first="", last="", exists=False)
    if not Path(folder).is_dir():
        return jsonify(ok=False, error="目录不存在", count=0)
    images = list_input_images(folder)
    return jsonify(
        ok=True,
        folder=folder,
        exists=True,
        count=len(images),
        first=images[0] if images else "",
        last=images[-1] if images else "",
    )


@app.route("/api/resume-index", methods=["POST"])
def api_resume_index():
    """扫描输出文件夹，自动填入继续执行的起始索引。"""
    data = _json_body()
    if data is None:
        return jsonify(ok=False, error="需要 JSON 请求"), 415
    if RUNNER.running:
        return jsonify(ok=False, error="任务运行中，暂不能自动定位"), 409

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
            return jsonify(ok=False, error=f"保存参数失败：{e}")

    s = STORE.get()
    input_folder = s.get("input_folder") or ""
    output_folder = s.get("output_folder") or ""
    if not input_folder or not os.path.isdir(input_folder):
        return jsonify(ok=False, error="请先选择有效的输入文件夹")
    if not output_folder:
        return jsonify(ok=False, error="请先选择输出文件夹")

    result = compute_resume_index(
        input_folder, output_folder,
        shuffle=bool(s.get("shuffle_order")))
    if not result.get("ok"):
        return jsonify(result)
    if not result["all_done"]:
        try:
            STORE.update({"start_index": result["index"]}, save=True)
        except OSError as e:
            result["ok"] = False
            result["error"] = f"保存断点失败：{e}"
            return jsonify(result)
    result["settings"] = STORE.payload()
    return jsonify(result)


# ============================================================
# 路由：运行控制 / 状态 / 输入图片
# ============================================================

@app.route("/api/run/start", methods=["POST"])
def api_run_start():
    data = _json_body()
    if data is None:
        return jsonify(ok=False, error="需要 JSON 请求"), 415
    patch = data.get("settings") if isinstance(data.get("settings"), dict) else None
    ok, error = RUNNER.start(patch)
    return jsonify(ok=ok, error=error,
                   phase="running" if ok else "idle")


@app.route("/api/run/pause", methods=["POST"])
def api_run_pause():
    if _json_body() is None:
        return jsonify(ok=False, error="需要 JSON 请求"), 415
    ok, error = RUNNER.pause()
    return jsonify(ok=ok, error=error)


@app.route("/api/run/resume", methods=["POST"])
def api_run_resume():
    if _json_body() is None:
        return jsonify(ok=False, error="需要 JSON 请求"), 415
    ok, error = RUNNER.resume()
    return jsonify(ok=ok, error=error)


@app.route("/api/run/stop", methods=["POST"])
def api_run_stop():
    if _json_body() is None:
        return jsonify(ok=False, error="需要 JSON 请求"), 415
    ok, error = RUNNER.stop()
    return jsonify(ok=ok, error=error)


@app.route("/api/semi", methods=["POST"])
def api_semi():
    data = _json_body()
    if data is None:
        return jsonify(ok=False, error="需要 JSON 请求"), 415
    ok, error = RUNNER.decide(data.get("action", ""),
                              data.get("prompt"))
    return jsonify(ok=ok, error=error)


@app.route("/api/status")
def api_status():
    return jsonify(RUNNER.snapshot(request.args.get("since", 0)))


@app.route("/api/comfy-status")
def api_comfy_status():
    now = time.time()
    with _COMFY_STATUS_LOCK:
        if _COMFY_STATUS["data"] and now - _COMFY_STATUS["t"] < 4:
            return jsonify(_COMFY_STATUS["data"])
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
    return jsonify(data)


@app.route("/api/input-image")
def api_input_image():
    name = request.args.get("name", "")
    retry = (request.args.get("retry", "") or "").strip()
    folder = STORE.get().get("input_folder", "")
    f = safe_file_in(folder, name)
    if f is None:
        tag = f"重试 {retry}" if retry else "首次"
        _console_write(f"⚠ 原图请求失败：input/{name}（{tag}）")
        return "Not Found", 404
    if retry:
        _console_write(f"✅ 原图重试成功：input/{name}（重试 {retry}）")
    return send_image_file(f)


# ============================================================
# 路由：对比查看器（保留原查看器全部 API）
# ============================================================

@app.route("/api/settings")
def api_settings():
    return jsonify(ok=True, **resolve_viewer_settings())


@app.route("/api/save", methods=["POST"])
def api_save():
    if not client_is_local():
        return jsonify(ok=False, local_client=False,
                       error="远程访问模式不能修改对比浏览设置"), 403
    data = _json_body()
    if data is None:
        return jsonify(ok=False, error="需要 JSON 请求"), 415
    root = data.get("root", "")
    job = data.get("job", "")
    manual = bool(data.get("manual", True))
    extras = data.get("extras")
    if not isinstance(extras, list):
        extras = None  # 未提供时保留磁盘上已有的临时目录列表
    return jsonify(ok=save_viewer_settings(root, job, manual, extras))


@app.route("/api/autodetect")
def api_autodetect():
    auto = detect_output_folder()
    if not auto:
        return jsonify(
            ok=False,
            error="未找到输出文件夹记录（请先选择输出文件夹）",
        )
    return jsonify(ok=True, root=auto, job=auto)


_PICK_FOLDER_LOCK = threading.Lock()


def pick_folder_dialog(initial=""):
    """在服务端机器上弹出系统文件夹选择窗口，返回 (ok, path 或错误信息)。

    用独立 Python 子进程跑 tkinter，避免 GUI 事件循环和 Flask 线程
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


@app.route("/api/pick-folder", methods=["POST"])
def api_pick_folder():
    data = _json_body()
    initial = ""
    if isinstance(data, dict) and isinstance(data.get("path"), str):
        initial = data["path"].strip()
    ok, result = pick_folder_dialog(initial)
    if not ok:
        return jsonify(ok=False, error=result)
    return jsonify(ok=True, path=result, cancelled=not result)


@app.route("/api/dirs")
def api_dirs():
    p = request.args.get("path", "")
    if not p:
        drives = [f"{d}:\\" for d in string.ascii_uppercase
                  if os.path.exists(f"{d}:\\")]
        return jsonify(ok=True, path="", parent=None, entries=drives,
                       drive=True)

    path = Path(p)
    if not path.is_dir():
        return jsonify(ok=False, error="目录不存在")

    try:
        entries = sorted(
            (e.name for e in path.iterdir()
             if e.is_dir() and not e.name.startswith((".", "$"))),
            key=str.lower,
        )
    except OSError:
        entries = []
    parent = str(path.parent) if path.parent != path else None
    return jsonify(ok=True, path=str(path), parent=parent,
                   entries=entries, drive=False)


@app.route("/api/jobs")
def api_jobs():
    if not client_is_local():
        return jsonify(ok=False, local_client=False,
                       error="远程访问模式不支持浏览历史目录"), 403
    root = request.args.get("root", "")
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
    return jsonify(ok=True, root=root, jobs=jobs, is_job=is_job)


@app.route("/api/state")
def api_state():
    root = request.args.get("root", "")
    job = request.args.get("job", "")
    view = request.args.get("view", "")
    local_client = client_is_local()
    if not local_client:
        # 远程只允许查看当前输出目录的最新一张，忽略历史目录与指定 pair
        job = detect_output_folder()
        root = job
        view = ""
        if not job:
            return jsonify(ok=True, local_client=False, root="", job="",
                           exists=False, count=0, latest=None,
                           view_pair=None)
    jp = Path(job) if job else Path(root)
    if not jp.is_dir():
        return jsonify(ok=True, local_client=local_client, root=root,
                       job=job, exists=False, count=0, latest=None,
                       view_pair=None)
    input_dir, shuffle = viewer_scan_options(job or root)
    pairs = scan_pairs(jp, input_dir=input_dir, shuffle=shuffle)
    # 跟随最新取生成时间最晚的一张；一张都没生成时退回第一条待处理原图
    generated = [p for p in pairs if p["has_target"]]
    latest = (max(generated, key=lambda p: p["max_mtime"])
              if generated else (pairs[0] if pairs else None))
    # 当前正在查看的那一对的最新状态：还没生成 target 的待处理条目
    # 生成完成后，前端不用翻页就能原地刷新
    view_pair = (next((p for p in pairs if p["name"] == view), None)
                 if view else None)
    return jsonify(ok=True, local_client=local_client, root=root, job=job,
                   exists=True, count=len(pairs),
                   latest=latest, view_pair=view_pair)


@app.route("/api/pairs")
def api_pairs():
    if not client_is_local():
        return jsonify(ok=False, local_client=False, pairs=[],
                       error="远程访问模式不支持浏览对比组"), 403
    job = request.args.get("job", "")
    jp = Path(job)
    if not jp.is_dir():
        return jsonify(ok=True, job=job, pairs=[])
    input_dir, shuffle = viewer_scan_options(job)
    return jsonify(ok=True, job=job,
                   pairs=scan_pairs(jp, input_dir=input_dir,
                                    shuffle=shuffle))


@app.route("/api/image")
def api_image():
    job = request.args.get("job", "")
    side = request.args.get("side", "")
    name = request.args.get("name", "")
    retry = (request.args.get("retry", "") or "").strip()
    tag = f"重试 {retry}" if retry else "首次"
    if not client_is_local():
        # 远程仅允许读取当前输出目录内的图片，避免从历史目录拉取图片流量
        allowed = detect_output_folder()
        if not allowed or not _same_path(job, allowed):
            if retry:
                _console_write(f"⚠ 远程图片重试被拒绝：{side}/{name}（{tag}）")
            return "Forbidden", 403
    f = safe_image_file(job, side, name)
    if f is None:
        _console_write(f"⚠ 图片请求失败：{side}/{name}（{tag}）")
        return "Not Found", 404
    if retry:
        _console_write(f"✅ 图片重试成功：{side}/{name}（{tag}）")
    return send_image_file(f)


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

    # 浏览器会每秒轮询状态，默认关闭 Werkzeug 的请求日志，
    # 只保留启动信息与批处理日志；需要排查 HTTP 时加 --http-log。
    if not args.http_log:
        logging.getLogger("werkzeug").setLevel(logging.WARNING)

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
    print("日志输出到本窗口；按 Ctrl+C 或直接关闭窗口即可停止服务")
    print("(HTTP 轮询日志默认关闭，需要时加 --http-log)")
    print("(如无法访问,请检查 Windows 防火墙是否放行 Python)")
    print("=" * 60)

    if not args.no_browser:
        threading.Timer(
            1.0, lambda: webbrowser.open(f"http://127.0.0.1:{args.port}")
        ).start()

    try:
        app.run(host=args.host, port=args.port, threaded=True, debug=False)
    except KeyboardInterrupt:
        _console_write("\n⏹ 已停止网页服务；若任务中断，下次启动会从断点继续")
    except OSError:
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
