"""批量改文件名（Web 版）：删除文件名末尾的指定后缀。"""

from __future__ import annotations

import os
import re
from pathlib import Path

from .base import norm_path

PATH = "tools/file_operations/batch_rename/batch_rename.py"
DEFAULT_SUFFIXES = "_real,_fake,_hd,_sd"

META = {
    "id": "batch_rename",
    "path": PATH,
    "subtitle": "BATCH RENAME",
    "desc": "删除文件名中的特定后缀（默认 _real / _fake / _hd / _sd，可自定义）。只处理当前层级文件，目标文件名已存在时自动跳过。",
    "fields": [
        {
            "name": "folderPath", "label": "文件夹路径", "type": "path", "pick": "dir",
            "required": True, "default": "",
            "placeholder": r"例如 J:\save\images",
        },
        {
            "name": "suffixes", "label": "要删除的后缀列表", "type": "text",
            "default": DEFAULT_SUFFIXES,
            "placeholder": "_real,_fake,_hd,_sd",
            "help": "用逗号或空格分隔；只有文件名末尾匹配才会删除",
        },
    ],
}


def run(ctx, params):
    folder = Path(norm_path(params["folderPath"]))
    raw = norm_path(params.get("suffixes") or "") or DEFAULT_SUFFIXES
    suffixes = [s for s in re.split(r"[,，\s]+", raw) if s]
    ctx.log(f"后缀列表：{'、'.join(suffixes)}")

    files = sorted(f for f in folder.iterdir() if f.is_file())
    total = len(files)
    renamed = skipped = failed = 0
    for idx, old_path in enumerate(files, 1):
        ctx.check_cancel()
        ctx.progress((idx - 1) / total * 100 if total else 100, f"[{idx}/{total}] {old_path.name}")
        name, ext = os.path.splitext(old_path.name)
        matched = next((s for s in suffixes if name.endswith(s)), None)
        if not matched:
            continue
        new_name = name[: -len(matched)] + ext
        new_path = old_path.with_name(new_name)
        if new_path.exists():
            skipped += 1
            ctx.log(f"跳过（目标已存在）：{old_path.name} → {new_name}")
            continue
        try:
            os.rename(old_path, new_path)
            renamed += 1
            ctx.log(f"重命名：{old_path.name} → {new_name}")
        except OSError as exc:
            failed += 1
            ctx.log(f"重命名失败：{old_path.name}：{exc}")
    ctx.progress(100)
    items = [["文件夹", str(folder)], ["文件总数", total], ["已重命名", renamed], ["跳过（重名）", skipped]]
    if failed:
        items.append(["失败", failed])
    return {"items": items}