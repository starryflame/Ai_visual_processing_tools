"""AI 提示词生成：OpenAI 兼容接口批量打标（后台线程 + 可轮询进度）。

逻辑沿用旧版 ``code/ai_caption_generator.py``：
- 长边缩到 1024 的 PNG base64 作为视觉输入；
- 过滤词 / 超长 / 过短都会触发重生成，最多 10 次；
- 最后一次仍超长则截断并附说明，仍含过滤词则移除；
- 生成结果按逗号拆成标签写入同名 txt。
新增：可中途取消（当前请求返回后停止）、实时日志、逐张结果回传前端。
"""

from __future__ import annotations

import base64
import io
import re
import threading
import time
from datetime import datetime

from PIL import Image, ImageOps

from . import config_store
from .workspace import Entry, Workspace, WorkspaceError, normalize_tags

MAX_ATTEMPTS = 10
THINK_RE = re.compile(r"<think>.*?</think>", re.S | re.I)
EDGE_QUOTES = "\"'“”‘’「」 \t\r\n"


def _now() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _prepare_image_data_url(image_path: str, max_edge: int = 1024) -> str:
    with Image.open(image_path) as img:
        try:
            img.seek(0)
        except Exception:
            pass
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA", "P"):
            rgba = img.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (245, 245, 245))
            bg.paste(rgba, mask=rgba.split()[-1])
            img = bg
        else:
            img = img.convert("RGB")
        img.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def _clean_caption(text: str) -> str:
    caption = (text or "").strip()
    caption = THINK_RE.sub("", caption).strip()
    caption = caption.strip(EDGE_QUOTES)
    return caption


def _strip_filter_words(caption: str, filter_words: list[str]) -> str:
    result = caption
    for word in filter_words:
        if not word:
            continue
        result = re.sub(re.escape(word), "", result, flags=re.I)
    result = re.sub(r"[,，]\s*[,，]+", "，", result)
    result = re.sub(r"\s{2,}", " ", result).strip(" ,，、;；")
    return result


def _caption_to_tags(caption: str) -> list[str]:
    tags = normalize_tags(caption)
    return tags or ["提示词内容已被过滤"]


def request_caption(
    image_path: str, prompt: str, cfg: dict, should_cancel=None, log=None
) -> str:
    """调用一次模型（内含最多 10 次校验重试），返回清洗后的完整提示词文本。"""
    from openai import OpenAI

    filter_words = [w.lower() for w in cfg.get("filter_words", []) if w and w.strip()]
    max_caption_length = int(cfg.get("max_caption_length", 2000))
    model_name = cfg.get("model_name") or ""
    if not cfg.get("api_base_url"):
        raise RuntimeError("尚未配置 API Base URL")
    if not model_name:
        raise RuntimeError("尚未配置模型名称")

    data_url = _prepare_image_data_url(image_path)
    client = OpenAI(
        api_key=cfg.get("api_key") or "empty",
        base_url=cfg["api_base_url"],
        timeout=900,
        max_retries=0,
    )
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": data_url}},
            ],
        }
    ]

    caption = ""
    contains_filter_word = False
    for attempt in range(MAX_ATTEMPTS):
        if should_cancel and should_cancel():
            raise RuntimeError("已取消")
        response = client.chat.completions.create(
            model=model_name,
            messages=messages,
            max_tokens=int(cfg.get("max_tokens", 16384)),
            temperature=float(cfg.get("temperature", 0.3)),
            top_p=float(cfg.get("top_p", 0.9)),
        )
        caption = _clean_caption(response.choices[0].message.content or "")
        lower = caption.lower()
        contains_filter_word = any(word in lower for word in filter_words)
        too_long = len(caption) > max_caption_length
        too_short = len(caption) < 10
        if log:
            if contains_filter_word:
                log(f"第 {attempt + 1}/{MAX_ATTEMPTS} 次结果包含过滤词，重试")
            if too_long:
                log(f"第 {attempt + 1}/{MAX_ATTEMPTS} 次结果 {len(caption)} 字超过 {max_caption_length} 字上限，重试")
            if too_short:
                log(f"第 {attempt + 1}/{MAX_ATTEMPTS} 次结果仅 {len(caption)} 字，重试")
        if not (contains_filter_word or too_long or too_short):
            break
        if attempt == MAX_ATTEMPTS - 1:
            # 最后一次仍然命中规则：按旧版策略兜底
            if too_short and not too_long:
                caption = "提示词内容过短，无法提供有效描述"
            elif too_long:
                truncated = caption[:max_caption_length]
                if re.search(r"[a-zA-Z]$", truncated) and not truncated.endswith("."):
                    truncated += "...(内容过长且可能被截断)"
                else:
                    truncated += "...(内容过长已截断)"
                caption = truncated
            if contains_filter_word:
                caption = _strip_filter_words(caption, filter_words) or "提示词内容已被过滤"
            break

    caption = _clean_caption(caption)
    if contains_filter_word:
        caption = _strip_filter_words(caption, filter_words) or "提示词内容已被过滤"
    if not caption:
        caption = "提示词内容已被过滤"
    return caption


class CaptionJob:
    def __init__(self, workspace: Workspace, ids: list[int], prompt: str, cfg: dict) -> None:
        self.workspace = workspace
        self.ids = list(ids)
        self.prompt = (prompt or "").strip() or cfg.get("prompt") or config_store.DEFAULT_PROMPT
        self.cfg = dict(cfg)
        self.job_id = int(time.time() * 1000)
        self.started_at = time.time()
        self.finished_at: float | None = None
        self.running = True
        self.cancelled = False
        self.done = 0
        self.ok = 0
        self.failed = 0
        self.total = len(self.ids)
        self.current_name = ""
        self.updated: list[dict] = []
        self.logs: list[str] = []
        self._lock = threading.Lock()
        self._cancel_event = threading.Event()

    # ---------------- 供外部调用 ---------------- #
    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="caption-job", daemon=True)
        self._thread.start()

    def cancel(self) -> bool:
        self.cancelled = True
        self._cancel_event.set()
        self._log("已请求停止：当前图片请求返回后终止")
        return True

    def _log(self, message: str) -> None:
        with self._lock:
            self.logs.append(f"[{_now()}] {message}")
            if len(self.logs) > 400:
                self.logs = self.logs[-400:]

    def snapshot(self) -> dict:
        with self._lock:
            percent = (self.done / self.total * 100.0) if self.total else 0.0
            return {
                "id": self.job_id,
                "running": self.running,
                "cancelled": self.cancelled,
                "total": self.total,
                "done": self.done,
                "ok": self.ok,
                "failed": self.failed,
                "currentName": self.current_name,
                "percent": round(percent, 1),
                "updated": list(self.updated),
                "logs": list(self.logs),
                "model": self.cfg.get("model_name", ""),
                "startedAt": self.started_at,
                "finishedAt": self.finished_at,
            }

    # ---------------- 后台线程 ---------------- #
    def _run(self) -> None:
        self._log(f"开始生成：共 {self.total} 张，模型 {self.cfg.get('model_name', '?')}")
        for idx, image_id in enumerate(self.ids, start=1):
            if self._cancel_event.is_set():
                break
            entry = self.workspace.get_entry(image_id)
            if entry is None:
                with self._lock:
                    self.done += 1
                    self.failed += 1
                self._log(f"跳过：图片 #{image_id} 已不存在")
                continue
            with self._lock:
                self.current_name = entry.filename
            self._log(f"({idx}/{self.total}) 正在处理 {entry.filename}")
            try:
                t0 = time.time()
                caption = request_caption(
                    entry.image_path,
                    self.prompt,
                    self.cfg,
                    should_cancel=self._cancel_event.is_set,
                    log=self._log,
                )
                tags = _caption_to_tags(caption)
                updated = self.workspace.save_tags(image_id, tags)
                with self._lock:
                    self.done += 1
                    self.ok += 1
                    self.updated.append(updated)
                self._log(f"完成 {entry.filename}（{time.time() - t0:.1f}s，{len(tags)} 个标签）")
            except Exception as exc:  # noqa: BLE001 - 单张失败不中断整批
                cancelled = self._cancel_event.is_set() or "已取消" in str(exc)
                with self._lock:
                    self.done += 1
                    if not cancelled:
                        self.failed += 1
                if cancelled:
                    self._log(f"已停止处理 {entry.filename}")
                    break
                self._log(f"失败 {entry.filename}：{exc}")
        with self._lock:
            self.running = False
            self.finished_at = time.time()
            self.current_name = ""
        if self.cancelled:
            self._log(f"已停止：成功 {self.ok} 张，失败 {self.failed} 张")
        else:
            self._log(f"全部结束：成功 {self.ok} 张，失败 {self.failed} 张")


class CaptionManager:
    """同一时间只允许一个生成任务在跑。"""

    def __init__(self, workspace: Workspace) -> None:
        self.workspace = workspace
        self._lock = threading.Lock()
        self._job: CaptionJob | None = None

    def start(self, ids: list[int], prompt: str | None = None) -> CaptionJob:
        clean_ids: list[int] = []
        for i in ids or []:
            try:
                clean_ids.append(int(i))
            except (TypeError, ValueError):
                continue
        if not clean_ids:
            raise WorkspaceError("请先选择至少一张图片")
        with self._lock:
            if self._job is not None and self._job.running:
                raise WorkspaceError("已有一个生成任务在进行中，请等待完成或先停止")
            cfg = config_store.load_config()
            if not cfg.get("api_base_url") or not cfg.get("model_name"):
                raise WorkspaceError("请先在「模型与生成设置」中配置 API 地址与模型")
            job = CaptionJob(self.workspace, clean_ids, prompt or cfg.get("prompt", ""), cfg)
            self._job = job
            job.start()
            return job

    def status(self) -> dict | None:
        with self._lock:
            job = self._job
        return job.snapshot() if job is not None else None

    def cancel(self) -> dict | None:
        with self._lock:
            job = self._job
        if job is None:
            return None
        job.cancel()
        return job.snapshot()
