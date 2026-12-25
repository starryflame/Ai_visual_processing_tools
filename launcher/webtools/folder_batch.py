"""文件夹批处理（Web 版）：拆分大文件夹 / 扁平化 / 按名称提取文件夹 / 打乱文件名。

四种操作都是「跑一次就完事」的无状态批处理，直接在启动器后台线程执行：
- split   按每文件夹最大文件数拆成 <源目录名>_part_N，同名不同格式（图片 / 视频 / txt 标签）始终同组
- flatten 递归把子目录里的文件移到源目录根目录（重名自动加 _1、_2…），并清理空文件夹
- extract 递归查找所有名为 <folderName> 的文件夹，复制到目标目录并自动编号 <folderName>_1、_2…
- shuffle 三阶段重命名（原名 → 临时名 → 新名）随机打乱文件名，保持同名图片 / 视频 / txt 的配对关系
"""

from __future__ import annotations

import os
import random
import shutil
from pathlib import Path

from ..jobs import Cancelled
from .base import norm_path

PATH = "tools/file_operations/folder_batch/folder_batch.py"

MEDIA_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tiff", ".webp", ".svg",
    ".mp4", ".avi", ".mov", ".wmv", ".flv", ".mkv", ".webm", ".m4v",
}
LABEL_EXTENSIONS = {".txt"}

META = {
    "id": "folder_batch",
    "path": PATH,
    "subtitle": "FOLDER BATCH",
    "desc": "文件夹批处理四合一：拆分大文件夹（同名的图片 / 视频与 txt 标签始终同组）、扁平化子目录、按名称批量提取文件夹、打乱文件名（保持配对）。选择操作后只显示该操作需要的参数。",
    "fields": [
        {
            "name": "operation", "label": "操作类型", "type": "select", "default": "split",
            "options": [
                {"value": "split", "label": "1 · 拆分大文件夹（按文件数拆成多个 part 子文件夹）"},
                {"value": "flatten", "label": "2 · 扁平化文件夹结构（子目录文件移到根目录）"},
                {"value": "extract", "label": "3 · 按名称提取文件夹（递归复制所有同名文件夹）"},
                {"value": "shuffle", "label": "4 · 打乱文件名称顺序（图片 / 视频 / 标签保持配对）"},
            ],
            "help": "切换操作后，下方只显示该操作需要的参数",
        },
        {
            "name": "sourceFolder", "label": "源文件夹", "type": "path", "pick": "dir",
            "required": True, "default": "",
            "placeholder": r"例如 J:\save\dataset",
        },
        {
            "name": "maxFiles", "label": "每个子文件夹最大文件数", "type": "number",
            "integer": True, "min": 10, "max": 100000, "default": 1000,
            "when": {"field": "operation", "in": ["split"]},
            "help": "同名不同格式的文件算作一组，不会被拆散到两个子文件夹",
        },
        {
            "name": "folderName", "label": "要提取的文件夹名称", "type": "text",
            "default": "", "placeholder": "例如 labels",
            "required": True, "when": {"field": "operation", "in": ["extract"]},
            "help": "只填文件夹名，不要带路径；递归查找所有同名文件夹",
        },
        {
            "name": "targetFolder", "label": "目标文件夹", "type": "path", "pick": "dir",
            "allowMissing": True, "default": "", "required": True,
            "placeholder": r"例如 J:\save\extracted_labels",
            "when": {"field": "operation", "in": ["extract"]},
            "help": "复制到这里并自动编号 <文件夹名>_1、_2…；不存在会自动创建",
        },
    ],
}


# --------------------------------------------------------------------------- #
# 通用
# --------------------------------------------------------------------------- #
def _collect_media_and_labels(source: Path) -> list[Path]:
    """收集当前层级的媒体与标签文件（不递归子文件夹）。"""
    return [
        f for f in source.iterdir()
        if f.is_file() and (f.suffix.lower() in MEDIA_EXTENSIONS or f.suffix.lower() in LABEL_EXTENSIONS)
    ]


def _group_by_stem(files: list[Path]) -> dict[str, list[Path]]:
    """按主文件名分组：同名不同格式的文件（xxx.jpg / xxx.txt / xxx.mp4）算一组。"""
    groups: dict[str, list[Path]] = {}
    for file_path in files:
        groups.setdefault(file_path.stem, []).append(file_path)
    return groups


# --------------------------------------------------------------------------- #
# 1. 拆分大文件夹
# --------------------------------------------------------------------------- #
def _split(ctx, source: Path, max_files: int) -> dict:
    ctx.progress(5, "正在扫描所有文件…")
    all_files = _collect_media_and_labels(source)
    if not all_files:
        raise ValueError("源文件夹中没有媒体或标签文件（支持图片 / 视频 / txt）")

    groups = _group_by_stem(all_files)
    total = len(all_files)
    ctx.log(f"找到 {len(groups)} 组文件，共 {total} 个文件")
    ctx.progress(10, f"找到 {len(groups)} 组文件，共 {total} 个文件")

    group_list = list(groups.keys())
    random.shuffle(group_list)  # 打乱分组顺序（与原 GUI 版一致）

    folder_count = 0
    processed = 0
    skipped = 0
    current_dir: Path | None = None
    current_count = 0

    for base_name in group_list:
        ctx.check_cancel()
        files_in_group = groups[base_name]

        if current_dir is None or current_count + len(files_in_group) > max_files:
            folder_count += 1
            sub_name = f"{source.name}_part_{folder_count}"
            current_dir = source / sub_name
            current_dir.mkdir(exist_ok=True)
            current_count = 0
            ctx.log(f"创建子文件夹：{sub_name}")

        for file_path in files_in_group:
            ctx.check_cancel()
            destination = current_dir / file_path.name
            if destination.exists():
                # 重跑拆分时已有同名文件：跳过，不覆盖
                skipped += 1
                ctx.log(f"跳过（目标已存在）：{sub_name}/{file_path.name}")
                continue
            shutil.move(str(file_path), str(destination))
            processed += 1

        current_count += len(files_in_group)
        ctx.progress(
            10 + processed / total * 85,
            f"已处理 {processed}/{total} 个文件（当前 {current_dir.name}：{current_count}/{max_files}）",
        )

    ctx.progress(100, f"拆分完成：{folder_count} 个子文件夹，{processed} 个文件")
    items = [
        ["源文件夹", str(source)],
        ["分组数", len(groups)],
        ["创建子文件夹", folder_count],
        ["已移动文件", processed],
        ["每文件夹上限", max_files],
    ]
    if skipped:
        items.append(["跳过（目标已存在）", skipped])
    return {"items": items}


# --------------------------------------------------------------------------- #
# 2. 扁平化
# --------------------------------------------------------------------------- #
def _flatten(ctx, source: Path) -> dict:
    ctx.progress(5, "正在扫描所有子目录…")
    all_files: list[Path] = []
    for root, _dirs, files in os.walk(source):
        ctx.check_cancel()
        root_path = Path(root)
        if root_path == source:
            continue  # 根目录已有的文件不动
        for name in files:
            all_files.append(root_path / name)

    if not all_files:
        ctx.log("没有需要移动的文件（源目录已经是扁平的）")
        ctx.progress(100)
        return {"items": [["源文件夹", str(source)], ["结果", "没有需要移动的文件"]]}

    total = len(all_files)
    ctx.log(f"找到 {total} 个位于子目录的文件，开始移动到根目录…")
    moved = 0
    for idx, file_path in enumerate(all_files, 1):
        ctx.check_cancel()
        destination = source / file_path.name
        counter = 1
        while destination.exists():
            # 根目录已有同名文件：自动加序号 _1、_2…
            destination = source / f"{file_path.stem}_{counter}{file_path.suffix}"
            counter += 1
        shutil.move(str(file_path), str(destination))
        moved += 1
        ctx.log(f"移动：{file_path.relative_to(source)} → {destination.name}")
        ctx.progress(5 + moved / total * 85, f"[{moved}/{total}] {file_path.name}")

    # 自底向上清理已空的子文件夹
    removed_dirs = 0
    for root, dirs, _files in os.walk(source, topdown=False):
        for d in dirs:
            dir_path = Path(root) / d
            try:
                dir_path.rmdir()
                removed_dirs += 1
            except OSError:
                pass  # 非空（含被占用的文件等）保留

    ctx.progress(100, f"扁平化完成：移动 {moved} 个文件，清理 {removed_dirs} 个空文件夹")
    return {
        "items": [
            ["源文件夹", str(source)],
            ["已移动文件", moved],
            ["清理空文件夹", removed_dirs],
        ]
    }


# --------------------------------------------------------------------------- #
# 3. 按名称提取文件夹
# --------------------------------------------------------------------------- #
def _extract(ctx, source: Path, folder_name: str, target: Path) -> dict:
    target.mkdir(parents=True, exist_ok=True)
    target_resolved = target.resolve()
    ctx.progress(5, f"正在扫描名为「{folder_name}」的文件夹…")

    matched: list[Path] = []
    for root, dirs, _files in os.walk(source):
        ctx.check_cancel()
        root_path = Path(root)
        # 目标目录如果位于源目录内部，跳过它，避免把刚复制出的文件夹再次当成源
        dirs[:] = [d for d in dirs if (root_path / d).resolve() != target_resolved]
        for d in dirs:
            if d == folder_name:
                matched.append(root_path / d)

    if not matched:
        ctx.log(f"在 {source} 下没有找到名为「{folder_name}」的文件夹")
        ctx.progress(100)
        return {
            "items": [
                ["源文件夹", str(source)],
                ["文件夹名称", folder_name],
                ["结果", "未找到匹配的文件夹"],
            ]
        }

    total = len(matched)
    ctx.log(f"找到 {total} 个匹配的文件夹，开始复制到：{target}")
    copied = 0
    for i, src_folder in enumerate(matched, 1):
        ctx.check_cancel()
        dest_folder = target / f"{folder_name}_{i}"
        counter = i
        while dest_folder.exists():
            counter += 1
            dest_folder = target / f"{folder_name}_{counter}"
        ctx.log(f"[{i}/{total}] 复制：{src_folder.relative_to(source)} → {dest_folder.name}")
        shutil.copytree(str(src_folder), str(dest_folder))
        copied += 1
        ctx.progress(5 + copied / total * 90, f"已复制 {copied}/{total} 个文件夹")

    ctx.progress(100, f"提取完成：复制了 {copied} 个文件夹")
    return {
        "items": [
            ["源文件夹", str(source)],
            ["目标文件夹", str(target)],
            ["找到匹配", total],
            ["已复制", copied],
        ]
    }


# --------------------------------------------------------------------------- #
# 4. 打乱文件名
# --------------------------------------------------------------------------- #
def _rollback(renames: list[tuple[Path, Path]]) -> None:
    """逆序撤销已执行的改名：renames 为 [(旧路径, 新路径), …]。"""
    for old, new in reversed(renames):
        try:
            if new.exists() and not old.exists():
                new.rename(old)
        except OSError:
            pass


def _shuffle(ctx, source: Path) -> dict:
    ctx.progress(5, "正在扫描所有文件…")
    all_files = _collect_media_and_labels(source)
    if not all_files:
        raise ValueError("源文件夹中没有媒体或标签文件（支持图片 / 视频 / txt）")

    groups = _group_by_stem(all_files)
    total = len(all_files)
    ctx.log(f"找到 {len(groups)} 组文件，共 {total} 个文件")
    ctx.progress(10, f"找到 {len(groups)} 组文件，共 {total} 个文件")

    # 阶段一：每组改名为临时名（按扩展名排序，保证临时序号与扩展名一一对应）
    group_temps: dict[str, list[tuple[Path, Path]]] = {}  # 组名 -> [(临时路径, 扩展名), …]
    done_stage1: list[tuple[Path, Path]] = []             # (原路径, 临时路径)，失败时回滚

    try:
        for base_name, files in groups.items():
            ctx.check_cancel()
            sorted_files = sorted(files, key=lambda p: p.suffix.lower())
            records: list[tuple[Path, Path]] = []
            for i, file_path in enumerate(sorted_files):
                temp_name = f"temp_{base_name}_{i:04d}{file_path.suffix}"
                temp_path = source / temp_name
                serial = 1
                while temp_path.exists():  # 极端情况：目录里已有同名临时文件
                    temp_path = source / f"temp_{base_name}_{i:04d}_{serial}{file_path.suffix}"
                    serial += 1
                file_path.rename(temp_path)
                done_stage1.append((file_path, temp_path))
                records.append((temp_path, file_path.suffix))
            group_temps[base_name] = records
        ctx.progress(50, "文件已改名为临时名称，正在打乱…")

        # 阶段二：把一组原有的主文件名随机分配给各组
        new_base_names = list(groups.keys())
        random.shuffle(new_base_names)
        plan: list[tuple[Path, Path]] = []  # (临时路径, 最终路径)
        for old_base in groups.keys():  # dict 保持插入顺序，与 group_temps 对应
            new_base = new_base_names.pop(0)
            for temp_path, suffix in group_temps[old_base]:
                plan.append((temp_path, source / f"{new_base}{suffix}"))

        # 阶段三：临时名 → 最终名；任一步失败或取消都回滚到原始文件名
        temp_paths = {temp for temp, _final in plan}
        done_stage3: list[tuple[Path, Path]] = []
        try:
            for i, (temp_path, final_path) in enumerate(plan, 1):
                ctx.check_cancel()
                if final_path.exists() and final_path not in temp_paths:
                    raise RuntimeError(f"目标文件已存在，无法改名：{final_path.name}")
                temp_path.rename(final_path)
                done_stage3.append((temp_path, final_path))
                ctx.progress(50 + i / len(plan) * 45, f"重命名 {i}/{len(plan)}")
                ctx.log(f"{temp_path.name} → {final_path.name}")
        except Cancelled:
            _rollback(done_stage3)
            raise
        except Exception:
            _rollback(done_stage3)
            raise
    except (Cancelled, Exception):
        _rollback(done_stage1)
        raise

    ctx.progress(100, "打乱完成")
    return {
        "items": [
            ["源文件夹", str(source)],
            ["分组数", len(groups)],
            ["处理文件数", total],
            ["结果", "文件名已随机打乱，同名不同格式的文件保持配对"],
        ]
    }


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def run(ctx, params):
    operation = norm_path(params.get("operation") or "split")
    source = Path(norm_path(params["sourceFolder"]))
    if not source.is_dir():
        raise ValueError(f"源文件夹不存在：{source}")

    if operation == "split":
        max_files = int(params.get("maxFiles") or 1000)
        if max_files < 1:
            raise ValueError("每个子文件夹最大文件数必须大于 0")
        ctx.log(f"操作：拆分大文件夹 · {source} · 每文件夹最多 {max_files} 个文件")
        return _split(ctx, source, max_files)

    if operation == "flatten":
        ctx.log(f"操作：扁平化文件夹结构 · {source}")
        return _flatten(ctx, source)

    if operation == "extract":
        folder_name = norm_path(params.get("folderName") or "")
        if not folder_name or folder_name in (".", "..") or any(sep in folder_name for sep in ("/", "\\")):
            raise ValueError("「要提取的文件夹名称」只能填单个文件夹名，不能包含路径分隔符")
        target_raw = norm_path(params.get("targetFolder") or "")
        if not target_raw:
            raise ValueError("请填写「目标文件夹」")
        target = Path(target_raw)
        ctx.log(f"操作：按名称提取文件夹 · {source} · 名称「{folder_name}」→ {target}")
        return _extract(ctx, source, folder_name, target)

    if operation == "shuffle":
        ctx.log(f"操作：打乱文件名 · {source}")
        return _shuffle(ctx, source)

    raise ValueError(f"未知的操作类型：{operation}")