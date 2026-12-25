"""运行期输出路由：把后台任务线程里的 print / logging 输出按线程分流到任务日志。

思路：服务启动时把 sys.stdout / sys.stderr 包一层“按线程分流”的代理——
当前线程注册了任务 writer 就写进任务日志，否则原样写回控制台。
这样脚本模块里已经绑定 sys.stdout 的 logging.StreamHandler 也能被捕获。
"""

from __future__ import annotations

import contextlib
import logging
import sys
import threading


class _TeeRouter:
    def __init__(self, original):
        self._original = original
        self._local = threading.local()

    # ---- 每线程 writer 管理 ----
    def set_writer(self, writer) -> None:
        self._local.writer = writer

    def clear_writer(self) -> None:
        self._local.writer = None

    def _writer(self):
        return getattr(self._local, "writer", None)

    # ---- 文件接口 ----
    def write(self, text):
        if not text:
            return 0
        writer = self._writer()
        if writer is not None:
            return writer.write(text)
        return self._original.write(text)

    def flush(self):
        writer = self._writer()
        if writer is not None:
            writer.flush()
        else:
            self._original.flush()

    def isatty(self):
        return False

    @property
    def encoding(self):
        return getattr(self._original, "encoding", "utf-8")

    def __getattr__(self, item):
        return getattr(self._original, item)


class _LineWriter:
    """把流式输出按行切分后交给回调；\r 进度条只保留当前行最后一段。"""

    def __init__(self, emit):
        self._emit = emit
        self._buf = ""

    def write(self, text):
        if not text:
            return 0
        self._buf += text
        if "\r" in self._buf and "\n" not in self._buf:
            self._buf = self._buf.rsplit("\r", 1)[-1]
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            line = line.replace("\r", "").rstrip()
            if line.strip():
                self._emit(line)
        return len(text)

    def flush(self):
        line = self._buf.replace("\r", "").strip()
        self._buf = ""
        if line:
            self._emit(line)


_ROUTER_INSTALLED = False
_INSTALL_LOCK = threading.Lock()


def ensure_router() -> None:
    global _ROUTER_INSTALLED
    if _ROUTER_INSTALLED:
        return
    with _INSTALL_LOCK:
        if _ROUTER_INSTALLED:
            return
        if not isinstance(sys.stdout, _TeeRouter):
            sys.stdout = _TeeRouter(sys.stdout)
        if not isinstance(sys.stderr, _TeeRouter):
            sys.stderr = _TeeRouter(sys.stderr)
        _ROUTER_INSTALLED = True


class _JobLogHandler(logging.Handler):
    """把 logging 记录转发到任务日志。

    uvicorn 启动时已给 root logger 配了 handler，原脚本里的 logging.basicConfig
    不会再生效，它们的 INFO 日志会直接落到控制台；这里额外挂一个 handler 捕获。
    """

    def __init__(self, emit):
        super().__init__(level=logging.INFO)
        self._emit = emit

    def emit(self, record):
        try:
            text = record.getMessage()
        except Exception:
            return
        for line in str(text).splitlines():
            line = line.rstrip()
            if line.strip():
                self._emit(line)


@contextlib.contextmanager
def capture_output(emit):
    """在 with 块内，把当前线程写到 stdout / stderr 及 logging 的内容按行转发给 emit。"""
    ensure_router()
    writer = _LineWriter(emit)
    out_router, err_router = sys.stdout, sys.stderr
    out_router.set_writer(writer)
    err_router.set_writer(writer)
    handler = _JobLogHandler(emit)
    root_logger = logging.getLogger()
    root_logger.addHandler(handler)
    try:
        yield
    finally:
        root_logger.removeHandler(handler)
        writer.flush()
        out_router.clear_writer()
        err_router.clear_writer()