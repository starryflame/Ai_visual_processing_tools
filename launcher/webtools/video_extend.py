"""视频时长扩充（Web 版）。通过重复帧把短视频拉伸到目标时长。"""

from __future__ import annotations

import os
from pathlib import Path

from .base import load_script, norm_path

PATH = "tools/video_processing/video_extender/扩充视频时长.py"
VIDEO_EXTS = (".mp4", ".avi", ".mov", ".mkv", ".wmv", ".flv", ".webm")

META = {
    "id": "video_extend",
    "path": PATH,
    "subtitle": "VIDEO EXTENDER",
    "desc": "把文件夹里时长不足的短视频通过重复帧拉伸到目标时长，并统一输出帧率（默认 5 秒 / 16fps）。成功处理的视频会原地替换原文件。",
    "fields": [
        {
            "name": "folderPath", "label": "视频文件夹路径", "type": "path", "pick": "dir",
            "required": True, "default": "",
            "placeholder": r"例如 J:\save\clips",
            "help": "递归扫描子文件夹；时长已经 >= 目标时长的视频会被跳过",
        },
        {
            "name": "targetFps", "label": "目标帧率", "type": "number",
            "default": 16, "min": 1, "max": 120, "step": 1, "integer": True,
        },
        {
            "name": "targetDuration", "label": "目标时长（秒）", "type": "number",
            "default": 5, "min": 0.1, "max": 600, "step": 0.5,
        },
    ],
}


def run(ctx, params):
    import cv2

    script = load_script(PATH)
    folder = Path(norm_path(params["folderPath"]))
    target_fps = int(params["targetFps"])
    target_duration = float(params["targetDuration"])

    videos = sorted(
        (p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in VIDEO_EXTS),
        key=lambda p: str(p).lower(),
    )
    if not videos:
        ctx.log(f"在 {folder} 中未找到视频文件")
        return {"items": [["文件夹", str(folder)], ["结果", "未找到视频文件"]]}

    total = len(videos)
    processed = skipped = failed = 0
    ctx.log(f"找到 {total} 个视频，目标时长 {target_duration}s · 目标帧率 {target_fps}fps")

    for idx, video in enumerate(videos, 1):
        ctx.check_cancel()
        ctx.progress((idx - 1) / total * 100, f"[{idx}/{total}] {video.name}")

        cap = cv2.VideoCapture(str(video))
        if not cap.isOpened():
            ctx.log(f"无法打开视频：{video}")
            failed += 1
            continue
        fps = cap.get(cv2.CAP_PROP_FPS) or 0
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        duration = total_frames / fps if fps > 0 else 0

        if duration >= target_duration:
            cap.release()
            skipped += 1
            ctx.log(f"跳过（时长 {duration:.2f}s >= {target_duration}s）：{video.name}")
            continue

        frames = []
        while True:
            ret, frame = cap.read()
            if not ret:
                break
            frames.append(frame)
        cap.release()
        if not frames:
            ctx.log(f"读取帧失败：{video.name}")
            failed += 1
            continue

        target_total = max(1, int(round(target_fps * target_duration)))
        repeat_factor = target_total / len(frames)
        extended = []
        for i, frame in enumerate(frames):
            start = int(i * repeat_factor)
            end = int((i + 1) * repeat_factor)
            for _ in range(max(1, end - start)):
                if len(extended) < target_total:
                    extended.append(frame)
        while len(extended) < target_total:
            extended.append(frames[-1])
        extended = extended[:target_total]

        height, width = extended[0].shape[:2]
        temp_path = video.with_name(video.name + "_temp.mp4")
        try:
            script.save_video_with_opencv(extended, str(temp_path), target_fps, width, height)
            os.replace(str(temp_path), str(video))
            processed += 1
            ctx.log(f"已拉伸：{video.name}（{duration:.2f}s → {target_duration:g}s，{target_fps}fps）")
        except Exception as exc:  # noqa: BLE001
            if temp_path.exists():
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
            failed += 1
            ctx.log(f"处理失败：{video.name}：{exc}")

    ctx.progress(100)
    items = [
        ["文件夹", str(folder)],
        ["已处理", processed],
        ["跳过（已够长）", skipped],
    ]
    if failed:
        items.append(["失败", failed])
    return {"items": items}