"""TXT 逗号分隔转换（Web 版）：中文逗号转英文逗号并删除所有空格，原地写回。"""

from __future__ import annotations

from pathlib import Path

from .base import norm_path

PATH = "tools/file_operations/txt_formatter/txt_formatter.py"

META = {
    "id": "txt_formatter",
    "path": PATH,
    "subtitle": "TXT FORMATTER",
    "desc": "把文件夹内所有 .txt 文件中的中文逗号「，」替换为英文逗号「,」，并删除全部空格，结果原地写回（UTF-8）。只处理当前层级。",
    "fields": [
        {
            "name": "folderPath", "label": "文件夹路径", "type": "path", "pick": "dir",
            "required": True, "default": "",
            "placeholder": r"例如 J:\save\labels",
        },
    ],
}


def run(ctx, params):
    folder = Path(norm_path(params["folderPath"]))
    targets = sorted(f for f in folder.iterdir() if f.is_file() and f.suffix.lower() == ".txt")
    if not targets:
        ctx.log(f"在 {folder} 中未找到 .txt 文件")
        return {"items": [["文件夹", str(folder)], ["结果", "未找到 .txt 文件"]]}

    total = len(targets)
    changed = failed = 0
    for idx, txt in enumerate(targets, 1):
        ctx.check_cancel()
        ctx.progress((idx - 1) / total * 100, f"[{idx}/{total}] {txt.name}")
        try:
            content = txt.read_text(encoding="utf-8")
            new_content = content.replace("，", ",").replace(" ", "")
            if new_content != content:
                txt.write_text(new_content, encoding="utf-8")
                changed += 1
                ctx.log(f"已处理：{txt.name}")
            else:
                ctx.log(f"无需修改：{txt.name}")
        except (OSError, UnicodeDecodeError) as exc:
            failed += 1
            ctx.log(f"处理失败 {txt.name}：{exc}")
    ctx.progress(100)
    items = [["文件夹", str(folder)], ["TXT 总数", total], ["已修改", changed]]
    if failed:
        items.append(["失败", failed])
    return {"items": items}