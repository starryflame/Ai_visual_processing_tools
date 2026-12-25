"""数据集标签提取（Web 版）：把所有 txt 标签内容汇总到一个文件。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from .base import norm_path

PATH = "tools/tagging/label_extractor/label_extractor.py"

META = {
    "id": "label_extract",
    "path": PATH,
    "subtitle": "LABEL EXTRACTOR",
    "desc": "递归读取源文件夹下所有 .txt 标签文件，按顺序把内容汇总写入目标文件夹的 extracted_content_<时间戳>.txt，每个文件内容后空两行。",
    "fields": [
        {
            "name": "sourcePath", "label": "源文件夹路径", "type": "path", "pick": "dir",
            "required": True, "default": "",
            "placeholder": r"例如 J:\save\dataset\labels",
            "help": "递归扫描所有子文件夹中的 .txt 文件",
        },
        {
            "name": "targetPath", "label": "目标文件夹路径", "type": "path", "pick": "dir",
            "required": True, "default": "", "allowMissing": True,
            "placeholder": r"例如 J:\save\dataset\output",
            "help": "提取结果文件会生成在这里；文件夹不存在会自动创建",
        },
    ],
}


def run(ctx, params):
    source = Path(norm_path(params["sourcePath"]))
    target = Path(norm_path(params["targetPath"]))
    target.mkdir(parents=True, exist_ok=True)

    txt_files = sorted(
        (p for p in source.rglob("*") if p.is_file() and p.suffix.lower() == ".txt"),
        key=lambda p: str(p).lower(),
    )
    if not txt_files:
        ctx.log(f"在 {source} 中未找到 .txt 文件")
        return {"items": [["源文件夹", str(source)], ["结果", "未找到 .txt 文件"]]}

    total = len(txt_files)
    ctx.log(f"找到 {total} 个 txt 文件，开始提取到：{target}")
    out_name = f"extracted_content_{datetime.now():%Y%m%d_%H%M%S}.txt"
    out_path = target / out_name
    written = failed = 0
    with out_path.open("w", encoding="utf-8") as fout:
        for idx, txt in enumerate(txt_files, 1):
            ctx.check_cancel()
            ctx.progress((idx - 1) / total * 100, f"[{idx}/{total}] {txt.name}")
            try:
                content = txt.read_text(encoding="utf-8", errors="ignore")
            except OSError as exc:
                failed += 1
                ctx.log(f"读取失败 {txt}：{exc}")
                continue
            fout.write(content + "\n\n")
            written += 1
    ctx.progress(100)
    items = [
        ["源文件夹", str(source)],
        ["输出文件", str(out_path)],
        ["提取文件数", written],
    ]
    if failed:
        items.append(["失败", failed])
    return {"items": items, "textLabel": "提取结果预览", "text": out_path.read_text(encoding="utf-8")[:20000]}