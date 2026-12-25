"""Web 工具的后台任务：提交、状态快照、日志、进度与取消。"""

from __future__ import annotations

import threading
import time
import traceback
import uuid
from collections import deque
from typing import Any, Callable, Optional

from .output import capture_output

MAX_LOGS = 2000
MAX_JOBS = 60


class Cancelled(Exception):
    """任务被用户取消。"""


class Job:
    def __init__(self, tool_id: str, tool_name: str, params: dict):
        self.id = uuid.uuid4().hex[:12]
        self.tool_id = tool_id
        self.tool_name = tool_name
        self.params = params
        self.status = "queued"          # queued / running / done / error / cancelled
        self.progress: Optional[float] = None
        self.message = "排队中"
        self.logs: deque[str] = deque(maxlen=MAX_LOGS)
        self.result: Optional[dict] = None
        self.error = ""
        self.created_at = time.time()
        self.started_at: Optional[float] = None
        self.finished_at: Optional[float] = None
        self.cancel_event = threading.Event()
        self._log_lock = threading.Lock()

    def add_log(self, text: str) -> None:
        with self._log_lock:
            self.logs.append(text)

    def snapshot(self) -> dict:
        return {
            "id": self.id,
            "toolId": self.tool_id,
            "toolName": self.tool_name,
            "status": self.status,
            "progress": self.progress,
            "message": self.message,
            "logs": list(self.logs),
            "result": self.result,
            "error": self.error,
            "createdAt": self.created_at,
            "startedAt": self.started_at,
            "finishedAt": self.finished_at,
            "canCancel": self.status == "running" and not self.cancel_event.is_set(),
        }


class JobContext:
    """传给工具 run(ctx, params) 的上下文。"""

    def __init__(self, job: Job):
        self._job = job

    @property
    def cancelled(self) -> bool:
        return self._job.cancel_event.is_set()

    def check_cancel(self) -> None:
        if self.cancelled:
            raise Cancelled()

    def log(self, text: str) -> None:
        for line in str(text).splitlines() or [""]:
            self._job.add_log(line)

    def progress(self, value: float, message: Optional[str] = None) -> None:
        try:
            self._job.progress = max(0.0, min(100.0, float(value)))
        except (TypeError, ValueError):
            pass
        if message is not None:
            self._job.message = str(message)


_jobs: dict[str, Job] = {}
_jobs_lock = threading.Lock()


def _prune_locked() -> None:
    if len(_jobs) <= MAX_JOBS:
        return
    # 只清理已结束的旧任务，按创建时间从旧到新
    finished = sorted(
        (j for j in _jobs.values() if j.status in ("done", "error", "cancelled")),
        key=lambda j: j.created_at,
    )
    for job in finished[: max(0, len(_jobs) - MAX_JOBS)]:
        _jobs.pop(job.id, None)


def submit_job(tool: dict, params: dict) -> Job:
    job = Job(tool["id"], tool["name"], params)
    with _jobs_lock:
        _jobs[job.id] = job
        _prune_locked()

    def _worker() -> None:
        job.status = "running"
        job.started_at = time.time()
        job.message = "运行中…"
        ctx = JobContext(job)
        try:
            with capture_output(job.add_log):
                result = tool["run"](ctx, params)
            job.result = result if isinstance(result, dict) else {}
            if job.cancel_event.is_set():
                job.status = "cancelled"
                job.message = "已取消"
            else:
                job.status = "done"
                job.progress = 100.0
                job.message = "已完成"
                job.add_log("任务完成。")
        except Cancelled:
            job.status = "cancelled"
            job.message = "已取消"
            job.add_log("任务已取消。")
        except Exception as exc:  # noqa: BLE001
            job.status = "error"
            job.error = str(exc) or exc.__class__.__name__
            job.message = "运行失败"
            job.add_log(f"运行失败：{exc}")
            for line in traceback.format_exc().splitlines():
                job.add_log(line)
        finally:
            job.finished_at = time.time()

    threading.Thread(target=_worker, name=f"webtool-{job.id}", daemon=True).start()
    return job


def get_job(job_id: str) -> Optional[Job]:
    with _jobs_lock:
        return _jobs.get(job_id)


def cancel_job(job_id: str) -> Optional[Job]:
    job = get_job(job_id)
    if job is None:
        return None
    if job.status == "running":
        job.cancel_event.set()
        job.message = "正在取消…"
    return job


def cancel_all_jobs() -> None:
    with _jobs_lock:
        jobs = list(_jobs.values())
    for job in jobs:
        if job.status == "running":
            job.cancel_event.set()