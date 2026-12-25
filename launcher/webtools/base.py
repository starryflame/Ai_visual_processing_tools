"""Web 化工具的小工具函数：延迟加载 tools/ 下的原脚本。"""

from __future__ import annotations

import importlib.util
import shutil
import sys
import threading
from typing import Any

from ..config import PROJECT_ROOT
from ..jobs import Cancelled  # noqa: F401  （供各工具模块统一引用）

_script_cache: dict[str, Any] = {}
_script_lock = threading.Lock()


def load_script(rel_path: str):
    """按相对项目根目录的路径加载原脚本模块（只加载一次，延迟到首次运行时）。"""
    with _script_lock:
        module = _script_cache.get(rel_path)
        if module is not None:
            return module
        path = PROJECT_ROOT / rel_path
        name = "webtool_script_" + str(abs(hash(rel_path)))
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        _script_cache[rel_path] = module
        return module


def norm_path(value: str) -> str:
    return value.strip().strip('"').strip("'")


def resolve_ffmpeg() -> str:
    """优先使用系统 PATH 中的 ffmpeg；找不到时回退到 imageio_ffmpeg 自带的二进制。"""
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("未找到 ffmpeg 命令，请确认已安装 ffmpeg 并加入系统 PATH") from exc