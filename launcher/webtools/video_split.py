"""视频拆分工具（Web 版）。按秒把视频切成多个片段，保留音频。"""

from __future__ import annotations

import math
import os
import subprocess
from pathlib import Path

from .base import norm_path, resolve_ffmpeg

PATH = "tools/video_processing/video_splitter/通用拆分视频.py"

META = {
    "id": "video_split",
    "path": PATH,
    "subtitle": "VIDEO SPLITTER",
    "desc": "按指定秒数把视频切分为多个片段，保留音频（ffmpeg 流复制，不重新编码）。片段输出到视频同级的 <原名>_segments 文件夹。",
    "fields": [
        {
            "name": "videoPath", "label": "视频文件路径", "type": "path", "pick": "file",
            "required": True, "default": "",
            "placeholder": r"例如 J:\save\a.mp4",
        },
        {
            "name": "interval", "label": "分割间隔（秒）", "type": "number",
            "default": 5, "min": 1, "step": 1, "integer": True,
        },
    ],
}


def run(ctx, params):
    import cv2

    video = Path(norm_path(params["videoPath"]))
    interval = float(params["interval"])
    if interval <= 0:
        raise ValueError("分割间隔必须大于 0")

    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise RuntimeError(f"无法打开视频：{video}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    cap.release()
    if fps <= 0 or total_frames <= 0:
        raise RuntimeError("无法读取视频的帧率或总帧数")

    duration = total_frames / fps
    frames_per_segment = max(1, int(interval * fps))
    total_segments = math.ceil(total_frames / frames_per_segment)
    out_dir = video.parent / f"{video.stem}_segments"
    out_dir.mkdir(parents=True, exist_ok=True)

    ctx.log(f"视频总时长：{duration:.2f} 秒 · FPS：{fps:.2f} · 将分割为 {total_segments} 个片段")
    ffmpeg_exe = resolve_ffmpeg()
    saved = 0
    failed = 0
    for i in range(total_segments):
        ctx.check_cancel()
        start = i * interval
        end = min((i + 1) * interval, duration)
        out_path = out_dir / f"{video.stem}_part_{i + 1:03d}.mp4"
        ctx.progress(i / total_segments * 100, f"分割片段 {i + 1}/{total_segments}")
        cmd = [
            ffmpeg_exe, "-i", str(video),
            "-ss", str(start), "-t", str(end - start),
            "-c", "copy", str(out_path), "-y",
        ]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="ignore")
        except OSError as exc:
            raise RuntimeError(f"调用 ffmpeg 失败：{exc}") from exc
        if result.returncode == 0:
            saved += 1
            ctx.log(f"已保存片段：{out_path.name}")
        else:
            failed += 1
            tail = (result.stderr or "").strip().splitlines()[-1:]
            ctx.log(f"分割片段 {i + 1} 失败：{tail[0] if tail else '未知错误'}")
    ctx.progress(100)
    items = [
        ["输出文件夹", str(out_dir)],
        ["片段数", saved],
    ]
    if failed:
        items.append(["失败片段", failed])
    return {"items": items}