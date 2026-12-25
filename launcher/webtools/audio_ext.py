"""改音频文件后缀（Web 版）：.kgm.flac → .kgm。"""

from __future__ import annotations

import os
from pathlib import Path

from .base import norm_path

PATH = "tools/media_conversion/music_kmg/music_kmg.py"

META = {
    "id": "audio_ext",
    "path": PATH,
    "subtitle": "AUDIO EXTENSION",
    "desc": "扫描目录下所有以 .kgm.flac 结尾的文件，批量重命名为 .kgm 结尾（只处理当前层级，不递归子文件夹）。",
    "fields": [
        {
            "name": "folderPath", "label": "目录路径", "type": "path", "pick": "dir",
            "required": True, "default": "",
            "placeholder": r"例如 J:\save\music",
        },
    ],
}


def run(ctx, params):
    folder = Path(norm_path(params["folderPath"]))
    targets = sorted(f for f in folder.iterdir() if f.is_file() and f.name.endswith(".kgm.flac"))
    if not targets:
        ctx.log(f"在 {folder} 中未找到 .kgm.flac 文件")
        return {"items": [["目录", str(folder)], ["结果", "未找到 .kgm.flac 文件"]]}

    total = len(targets)
    renamed = failed = 0
    for idx, old_path in enumerate(targets, 1):
        ctx.check_cancel()
        ctx.progress((idx - 1) / total * 100, f"[{idx}/{total}] {old_path.name}")
        new_name = old_path.name[:-9] + ".kgm"  # '.kgm.flac' 共 9 个字符
        new_path = old_path.with_name(new_name)
        try:
            os.rename(old_path, new_path)
            renamed += 1
            ctx.log(f"已重命名：{old_path.name} → {new_name}")
        except OSError as exc:
            failed += 1
            ctx.log(f"重命名失败 {old_path.name}：{exc}")
    ctx.progress(100)
    items = [["目录", str(folder)], ["已重命名", renamed]]
    if failed:
        items.append(["失败", failed])
    return {"items": items}