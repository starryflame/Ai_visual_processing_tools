"""Web 化工具注册表：汇总各工具模块的元信息与校验逻辑。

每个工具模块提供：
- ``PATH``：原脚本相对项目根目录的路径（与 config.TOOLS_CONFIG 中的 path 一致）
- ``META``：工具展示信息与表单字段定义
- ``run(ctx, params)``：执行入口，内部调用原脚本或复用其函数
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Optional

from ..config import TOOLS_CONFIG
from . import (
    batch_rename,
    folder_batch,
    frame_rate,
    label_extract,
    prompt_extract,
    txt_formatter,
    video_extend,
    video_split,
    video_to_image,
)
from .base import norm_path

_MODULES = [
    video_to_image,
    video_split,
    video_extend,
    frame_rate,
    batch_rename,
    txt_formatter,
    label_extract,
    prompt_extract,
    folder_batch,
]


def _build_registry() -> dict[str, dict[str, Any]]:
    by_path: dict[str, dict[str, Any]] = {}
    for tools in TOOLS_CONFIG.values():
        for tool in tools:
            by_path[tool["path"]] = tool

    registry: dict[str, dict[str, Any]] = {}
    for mod in _MODULES:
        cfg = by_path.get(mod.META["path"])
        if not cfg:
            continue
        registry[mod.META["id"]] = {
            **mod.META,
            "name": cfg["name"],
            "icon": cfg.get("icon", "🧰"),
            "iconColor": cfg.get("iconColor") or "#C8512F",
            "run": mod.run,
        }
    return registry


#: id -> 工具定义（含 run）
WEB_TOOLS: dict[str, dict[str, Any]] = _build_registry()
_PATH_TO_ID = {tool["path"]: tid for tid, tool in WEB_TOOLS.items()}


def get(tool_id: str) -> Optional[dict[str, Any]]:
    return WEB_TOOLS.get(tool_id)


def tool_id_for_path(path: str) -> Optional[str]:
    return _PATH_TO_ID.get(path)


def public_meta(tool: dict[str, Any]) -> dict[str, Any]:
    """去掉不可序列化/内部的字段，返回给前端渲染表单。"""
    return {k: v for k, v in tool.items() if k not in ("run", "path")}


def _as_number(field: dict[str, Any], value: Any) -> tuple[Optional[float], Optional[str]]:
    label = field.get("label", field["name"])
    if isinstance(value, bool):
        return None, f"「{label}」需要是数字"
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None, f"「{label}」需要是数字"
    if math.isnan(num) or math.isinf(num):
        return None, f"「{label}」需要是有效数字"
    if field.get("integer"):
        if abs(num - round(num)) > 1e-9:
            return None, f"「{label}」需要是整数"
        num = int(round(num))
        if "min" in field and num < field["min"]:
            return None, f"「{label}」不能小于 {field['min']}"
        if "max" in field and num > field["max"]:
            return None, f"「{label}」不能大于 {field['max']}"
        return num, None
    if "min" in field and num < field["min"]:
        return None, f"「{label}」不能小于 {field['min']}"
    if "max" in field and num > field["max"]:
        return None, f"「{label}」不能大于 {field['max']}"
    return num, None


def _is_active(field: dict[str, Any], clean: dict[str, Any]) -> bool:
    """字段的 ``when`` 条件是否满足；不满足的字段跳过校验、不传给 run。"""
    cond = field.get("when")
    if not cond:
        return True
    ctrl = cond.get("field")
    cur = clean.get(ctrl)
    if cur is None:
        return False
    if "in" in cond:
        return str(cur) in [str(v) for v in cond["in"]]
    if "equals" in cond:
        return str(cur) == str(cond["equals"])
    return True


def normalize_params(tool: dict[str, Any], raw: Any) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """按字段定义校验并清洗请求参数；返回 (clean_params, error_message)。"""
    raw = raw if isinstance(raw, dict) else {}
    clean: dict[str, Any] = {}

    for field in tool.get("fields", []):
        name = field["name"]
        label = field.get("label", name)
        ftype = field.get("type", "text")
        if not _is_active(field, clean):
            # 条件字段未激活（如未选对应操作）：不校验必填，回填默认值
            clean[name] = field.get("default")
            continue
        value = raw.get(name, field.get("default"))
        required = bool(field.get("required")) or ftype == "path"

        if ftype == "checkbox":
            if isinstance(value, str):
                clean[name] = value.strip().lower() in ("1", "true", "yes", "on")
            else:
                clean[name] = bool(value)
            continue

        if ftype == "number":
            if value is None or (isinstance(value, str) and not value.strip()):
                if required:
                    return None, f"请填写「{label}」"
                value = field.get("default")
            num, err = _as_number(field, value)
            if err:
                return None, err
            clean[name] = num
            continue

        text = norm_path("" if value is None else str(value))
        if ftype == "path":
            if not text:
                if required:
                    return None, f"请填写「{label}」"
                clean[name] = ""
                continue
            path = Path(text)
            if field.get("absolute") and not path.is_absolute():
                return None, f"「{label}」需要填写绝对路径（如 J:\\save\\frames）"
            pick = field.get("pick", "dir")
            if not path.exists():
                # 输出目录允许尚不存在（运行时自动创建）
                if field.get("allowMissing") and pick == "dir":
                    clean[name] = str(path)
                    continue
                return None, f"路径不存在：{text}"
            if pick == "dir" and not path.is_dir():
                return None, f"「{label}」需要是文件夹：{text}"
            if pick == "file" and not path.is_file():
                return None, f"「{label}」需要是文件：{text}"
            if pick == "both" and not (path.is_dir() or path.is_file()):
                return None, f"「{label}」路径无效：{text}"
            clean[name] = str(path)
            continue

        if ftype == "select":
            allowed = [str(opt.get("value")) for opt in field.get("options", [])]
            if text not in allowed:
                return None, f"「{label}」的取值无效"
            clean[name] = text
            continue

        # text / textarea
        if text == "":
            text = str(field.get("default") or "").strip()
        if required and not text:
            return None, f"请填写「{label}」"
        clean[name] = text

    return clean, None