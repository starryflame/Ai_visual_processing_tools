"""视频转图片（Web 版）。复用原脚本的逐帧提取逻辑。"""

from __future__ import annotations

from pathlib import Path

from .base import load_script, norm_path

PATH = "tools/video_processing/video_to_image/视频转图片.py"

META = {
    "id": "video_to_image",
    "path": PATH,
    "subtitle": "VIDEO TO IMAGE",
    "desc": "把视频逐帧导出为 PNG 图片序列，支持单个视频或整个文件夹批量；按视频顺序处理，可看实时进度与日志。输出到指定的绝对路径文件夹。",
    "fields": [
        {
            "name": "inputPath", "label": "视频或文件夹路径", "type": "path", "pick": "both",
            "required": True, "default": "",
            "placeholder": "点击右侧选择，或粘贴路径",
            "help": "选单个视频：只处理这一个视频；选文件夹：递归处理文件夹内全部视频",
        },
        {
            "name": "fps", "label": "每秒提取张数", "type": "number",
            "default": 1, "min": 0.1, "step": 0.5,
            "help": "1 表示每秒取 1 张，0.5 表示每两秒取 1 张",
        },
        {
            "name": "outputPath", "label": "输出文件夹（绝对路径）", "type": "path", "pick": "dir",
            "allowMissing": True, "absolute": True, "required": True, "default": "",
            "placeholder": r"例如 J:\save\frames",
            "help": "填写完整的绝对路径（如 J:\\save\\frames），PNG 图片直接输出到该文件夹；不存在会自动创建。单文件与文件夹模式都输出到同一目录",
        },
    ],
}


def run(ctx, params):
    script = load_script(PATH)
    input_path = Path(norm_path(params["inputPath"]))
    fps = float(params["fps"])
    out_dir = Path(norm_path(params["outputPath"]))
    if fps <= 0:
        raise ValueError("每秒提取张数必须大于 0")
    if not out_dir.is_absolute():
        raise ValueError("输出文件夹需要填写绝对路径，例如 J:\\save\\frames")
    if out_dir.exists() and not out_dir.is_dir():
        raise ValueError(f"输出路径不是文件夹：{out_dir}")

    if input_path.is_file():
        out_dir.mkdir(parents=True, exist_ok=True)
        before = {p.name for p in out_dir.glob("*.png")}
        ctx.log(f"单个视频：{input_path}")
        ctx.log(f"输出文件夹：{out_dir}")
        ctx.progress(5, "正在逐帧提取…")
        script.extract_frames_from_single_video(str(input_path), str(out_dir), fps)
        ctx.check_cancel()
        saved = len({p.name for p in out_dir.glob("*.png")} - before)
        ctx.progress(100)
        return {
            "items": [
                ["输入视频", str(input_path)],
                ["输出文件夹", str(out_dir)],
                ["新增 PNG 数量", saved],
            ]
        }

    videos = script.get_all_videos(input_path)
    if not videos:
        ctx.log(f"在 {input_path} 中未找到视频文件")
        return {"items": [["输入文件夹", str(input_path)], ["输出文件夹", str(out_dir)], ["结果", "未找到视频文件"]]}

    out_dir.mkdir(parents=True, exist_ok=True)
    total = len(videos)
    total_saved = 0
    ctx.log(f"找到 {total} 个视频，输出到：{out_dir}")
    for idx, video in enumerate(videos, 1):
        ctx.check_cancel()
        ctx.progress((idx - 1) / total * 100, f"[{idx}/{total}] {video.name}")
        ctx.log(f"[{idx}/{total}] 处理视频：{video}")
        start_index = (idx - 1) * 100000  # 与原脚本一致：每个视频预留编号空间
        saved, _ = script.extract_frames_from_video(
            video, out_dir, fps, start_index=start_index, show_progress=False
        )
        total_saved += saved
    ctx.progress(100)
    return {
        "items": [
            ["输入文件夹", str(input_path)],
            ["输出文件夹", str(out_dir)],
            ["视频数", total],
            ["提取图片数", total_saved],
        ]
    }