"""批量修改帧率（Web 版）。ffmpeg 批量改 FPS，成功后原地替换原文件。"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from .base import norm_path, resolve_ffmpeg

PATH = "tools/video_processing/frame_rate_changer/frame_rate_changer.py"
VIDEO_EXTS = (".mp4", ".avi", ".mov", ".mkv", ".flv", ".wmv", ".webm")

META = {
    "id": "frame_rate",
    "path": PATH,
    "subtitle": "FRAME RATE",
    "desc": "用 ffmpeg 批量调整文件夹中所有视频的帧率（音频流直接复制）。注意：处理成功后会原地替换原视频文件，建议先备份。",
    "fields": [
        {
            "name": "folderPath", "label": "视频文件夹路径", "type": "path", "pick": "dir",
            "required": True, "default": "",
            "placeholder": r"例如 J:\save\videos",
            "help": "只扫描当前层级（不含子文件夹）的视频文件",
        },
        {
            "name": "targetFps", "label": "目标帧率", "type": "number",
            "default": 30, "min": 1, "max": 240, "step": 1, "integer": True,
        },
    ],
}


def run(ctx, params):
    folder = Path(norm_path(params["folderPath"]))
    target_fps = int(params["targetFps"])

    files = []
    for ext in VIDEO_EXTS:
        files.extend(folder.glob(f"*{ext}"))
        files.extend(folder.glob(f"*{ext.upper()}"))
    files = sorted(set(files), key=lambda p: p.name.lower())
    if not files:
        ctx.log(f"在 {folder} 中未找到视频文件")
        return {"items": [["文件夹", str(folder)], ["结果", "未找到视频文件"]]}

    total = len(files)
    ctx.log(f"找到 {total} 个视频，目标帧率 {target_fps}fps")
    ffmpeg_exe = resolve_ffmpeg()
    ok = failed = 0
    for idx, video in enumerate(files, 1):
        ctx.check_cancel()
        ctx.progress((idx - 1) / total * 100, f"[{idx}/{total}] {video.name}")
        temp_path = video.parent / f"temp_{video.name}"
        cmd = [
            ffmpeg_exe, "-y", "-i", str(video),
            "-vf", f"fps={target_fps}",
            "-c:a", "copy",  # 复制音频流而不重新编码
            str(temp_path),
        ]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="ignore")
        except OSError as exc:
            raise RuntimeError(f"调用 ffmpeg 失败：{exc}") from exc

        if result.returncode == 0 and temp_path.exists():
            os.replace(str(temp_path), str(video))
            ok += 1
            ctx.log(f"已修改：{video.name} → {target_fps}fps")
        else:
            if temp_path.exists():
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
            failed += 1
            tail = (result.stderr or "").strip().splitlines()[-1:]
            ctx.log(f"处理失败：{video.name} {tail[0] if tail else ''}")

    ctx.progress(100)
    items = [["文件夹", str(folder)], ["成功", ok], ["失败", failed]]
    return {"items": items}