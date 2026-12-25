"""ComfyUI 提示词提取（Web 版）：从 PNG 元数据或视频注释中提取节点 113 的提示词。"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from .base import load_script, norm_path

PATH = "tools/comfyui/提示词提取.py"
IMAGE_EXTS = (".png", ".jpg", ".jpeg")
VIDEO_EXTS = (".mp4", ".avi", ".mov", ".mkv")

META = {
    "id": "prompt_extract",
    "path": PATH,
    "subtitle": "PROMPT EXTRACTOR",
    "desc": "从 ComfyUI 生成的 PNG 图片（prompt 元数据）或视频（comment 里的 workflow）中提取节点 113 的正向提示词，写入同名 .txt 并把原文件复制到输出文件夹。递归扫描输入文件夹。",
    "fields": [
        {
            "name": "inputPath", "label": "输入文件夹路径", "type": "path", "pick": "dir",
            "required": True, "default": "",
            "placeholder": r"例如 J:\save\comfy_output",
            "help": "递归扫描所有子文件夹",
        },
        {
            "name": "outputPath", "label": "输出文件夹路径", "type": "path", "pick": "dir",
            "required": True, "default": "", "allowMissing": True,
            "placeholder": r"例如 J:\save\comfy_output\prompts",
            "help": "不存在会自动创建；同名文件会被覆盖",
        },
        {
            "name": "fileTypes", "label": "处理文件类型", "type": "select",
            "default": "3",
            "options": [
                {"value": "3", "label": "全部（图片 + 视频）"},
                {"value": "1", "label": "仅图片文件（.png / .jpg / .jpeg）"},
                {"value": "2", "label": "仅视频文件（.mp4 / .avi / .mov / .mkv）"},
            ],
        },
    ],
}


def run(ctx, params):
    script = load_script(PATH)
    input_folder = Path(norm_path(params["inputPath"]))
    output_folder = Path(norm_path(params["outputPath"]))
    file_types = int(params["fileTypes"])

    if file_types == 1:
        wanted = IMAGE_EXTS
    elif file_types == 2:
        wanted = VIDEO_EXTS
    else:
        wanted = IMAGE_EXTS + VIDEO_EXTS

    files = sorted(
        (p for p in input_folder.rglob("*") if p.is_file() and p.suffix.lower() in wanted),
        key=lambda p: str(p).lower(),
    )
    if not files:
        ctx.log(f"在 {input_folder} 中未找到可处理的媒体文件")
        return {"items": [["输入文件夹", str(input_folder)], ["结果", "未找到可处理的媒体文件"]]}

    output_folder.mkdir(parents=True, exist_ok=True)
    total = len(files)
    ctx.log(f"找到 {total} 个待处理文件，输出到：{output_folder}")
    extracted = copied_failed = 0
    for idx, file_path in enumerate(files, 1):
        ctx.check_cancel()
        ctx.progress((idx - 1) / total * 100, f"[{idx}/{total}] {file_path.name}")
        prompt = script.extract_comfyui_prompts(str(file_path))
        if not prompt:
            ctx.log(f"未找到提示词，跳过：{file_path.name}")
            continue
        txt_path = output_folder / f"{file_path.stem}.txt"
        try:
            txt_path.write_text(prompt, encoding="utf-8")
        except OSError as exc:
            copied_failed += 1
            ctx.log(f"写入提示词失败 {file_path.name}：{exc}")
            continue
        extracted += 1
        ctx.log(f"已提取提示词：{txt_path.name}")
        try:
            shutil.copy2(str(file_path), str(output_folder / file_path.name))
        except OSError as exc:
            copied_failed += 1
            ctx.log(f"复制原文件失败 {file_path.name}：{exc}")
    ctx.progress(100)
    items = [
        ["输出文件夹", str(output_folder)],
        ["扫描文件数", total],
        ["提取到提示词", extracted],
    ]
    if copied_failed:
        items.append(["失败", copied_failed])
    return {"items": items}