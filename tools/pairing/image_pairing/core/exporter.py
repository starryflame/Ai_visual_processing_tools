#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
图片配对工具 · 导出逻辑

从原 Tkinter 版完整移植：
- 「导出配对」（当前左右配对）：直接复制模式 / 带配置处理模式（裁剪区域、旋转、尺寸模式、自定义分辨率、start-end 或 control/target 命名、TXT、预览拼接）
- 「一键自动配对」：同名（主文件名）或 N_start↔N_end 自动配对 → 配置对话框 → 后台任务批量导出
  （含：仅导出已手动标记、随机打乱（同时重排已存在的 pair_NNN 文件与 TXT）、旋转 4 版本、
   start/end 的 N.txt 与文本内容写入、control/target 下同名 TXT 导出、配对预览拼接）
"""

from __future__ import annotations

import os
import random
import re
import shutil
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from PIL import Image

from config import EXPORT_MAX_WORKERS, IMAGE_EXTENSIONS, PREVIEW_FOLDER_NAME
from core.session import (
    ToolError, clean_path, folder_key, parse_crop_ratio, parse_crop_region,
)
from utils import (
    crop_to_region, crop_to_square, fill_image_with_background, stitch_pair_preview,
)

ROT_SUFFIX = {0: "", 90: "_r90", 180: "_r180", 270: "_r270"}
IMAGE_EXTS_TUPLE = tuple(e.lower() for e in IMAGE_EXTENSIONS)


# ====================================================================== #
# 配置解析
# ====================================================================== #
def parse_options(raw, pair_format: bool, show_marked: bool = False) -> dict:
    """把前端导出配置对话框的选项校验为内部配置字典（字段与原版 cfg 一致）。"""
    raw = raw if isinstance(raw, dict) else {}

    try:
        size_mode = int(raw.get("sizeMode", 1))
    except (TypeError, ValueError):
        raise ToolError("图片尺寸处理选项无效")
    if size_mode not in (0, 1, 2, 3):
        raise ToolError("图片尺寸处理选项无效")

    portrait_crop = raw.get("portraitCrop") or "top"
    landscape_crop = raw.get("landscapeCrop") or "center"
    if portrait_crop not in ("top", "center", "bottom"):
        portrait_crop = "top"
    if landscape_crop not in ("left", "center", "right"):
        landscape_crop = "center"
    if size_mode != 1:
        portrait_crop = None
        landscape_crop = None

    custom = raw.get("customSize")
    custom_size = None
    if custom is not None:
        if not isinstance(custom, (list, tuple)) or len(custom) != 2:
            raise ToolError("请输入有效的正整数分辨率，或留空使用原始尺寸")
        cw_s, ch_s = custom[0], custom[1]
        empty = lambda v: v is None or (isinstance(v, str) and v.strip() == "")
        if empty(cw_s) and empty(ch_s):
            custom_size = None
        elif empty(cw_s) or empty(ch_s):
            raise ToolError("请输入有效的正整数分辨率，或留空使用原始尺寸")
        else:
            try:
                cw, ch = int(cw_s), int(ch_s)
                if cw <= 0 or ch <= 0:
                    raise ValueError
            except (TypeError, ValueError):
                raise ToolError("请输入有效的正整数分辨率，或留空使用原始尺寸")
            custom_size = (cw, ch)

    try:
        rename_in = int(raw.get("renameMode", 1))
    except (TypeError, ValueError):
        rename_in = 1
    rename_in = 1 if rename_in == 1 else 0

    shuffle = bool(raw.get("shuffle"))
    rotate = bool(raw.get("rotate"))
    text_content = str(raw.get("textContent") or "").strip()

    crop_region = raw.get("cropRegion")
    crop_ratio = None
    if crop_region is not None:
        crop_region = parse_crop_region(crop_region)
        crop_ratio = parse_crop_ratio(raw.get("cropRatio"))
    else:
        crop_ratio = None

    enable_rename = (rename_in == 1) and not pair_format
    rename_mode = 2 if pair_format else rename_in
    shuffle_order = shuffle and (enable_rename or pair_format)
    only_marked = bool(raw.get("onlyMarked")) if show_marked else False

    return {
        "fill_ratio": size_mode >= 1,
        "size_mode": size_mode,
        "portrait_crop": portrait_crop,
        "landscape_crop": landscape_crop,
        "custom_size": custom_size,
        "enable_rename": enable_rename,
        "rename_mode": rename_mode,
        "shuffle_order": shuffle_order,
        "rotate": rotate,
        "text_content": text_content,
        "crop_region": crop_region,
        "crop_ratio": crop_ratio,
        "only_marked": only_marked,
    }


# ====================================================================== #
# 小工具
# ====================================================================== #
def _save_png(img: Image.Image, path: str):
    if img.mode == "CMYK":
        img = img.convert("RGB")
    img.save(path, format="PNG")


def _save_jpeg(img: Image.Image, path: str):
    img.convert("RGB").save(path, format="JPEG")


def _next_free_index(used: set[int]) -> int:
    idx = 1
    while idx in used:
        idx += 1
    return idx


def _used_pair_indices(folders) -> set[int]:
    """扫描 control/target 下已有 pair_NNN* 图片用过的序号。"""
    used: set[int] = set()
    for folder in folders:
        if not os.path.isdir(folder):
            continue
        for f in os.listdir(folder):
            if f.startswith("pair_") and Path(f).suffix.lower() in IMAGE_EXTS_TUPLE:
                try:
                    used.add(int(f[5:8]))
                except ValueError:
                    pass
    return used


def _format_fill_text(opts: dict) -> str:
    size_mode = opts["size_mode"]
    if size_mode == 3:
        return ""
    if opts["fill_ratio"]:
        if opts["portrait_crop"] or opts["landscape_crop"]:
            return "（已裁剪为 1:1）"
        return "（已填充为 1:1 白色背景）"
    return ""


# ====================================================================== #
# 导出当前配对
# ====================================================================== #
def export_current(session, payload: dict) -> dict:
    """导出当前左右配对。

    payload:
        direct: True  → 不走配置（未勾选「导出时询问处理选项」），直接复制原图并按格式命名
        direct: False → 按 options 处理（裁剪/旋转/尺寸/自定义分辨率/命名/TXT/预览）
        preview: bool   是否生成 配对预览
        pairFormat: bool 是否 start/end 格式（N_start / N_end 直接存入输出文件夹）
        options: dict   direct=False 时的配置（见 parse_options）
    """
    direct = bool(payload.get("direct"))
    preview = bool(payload.get("preview"))
    pair_format = bool(payload.get("pairFormat"))
    options = payload.get("options")

    with session.lock:
        raw_export = (session.export_folder or "").strip()
        if not raw_export:
            raise ToolError("请选择导出文件夹")
        export_folder = clean_path(raw_export)
        if not export_folder:
            raise ToolError("请选择导出文件夹")

        left_path = session.left.current_path()
        right_path = session.right.current_path()
        if not left_path:
            raise ToolError("左侧面板没有选中的图片")
        if not right_path:
            raise ToolError("右侧面板没有选中的图片")
        if not os.path.isfile(left_path):
            raise ToolError(f"左侧图片不存在：{left_path}")
        if not os.path.isfile(right_path):
            raise ToolError(f"右侧图片不存在：{right_path}")

        left_name = Path(left_path).name
        right_name = Path(right_path).name

        if direct:
            message, info = _export_direct(export_folder, left_path, right_path, pair_format, preview)
        else:
            opts = parse_options(options, pair_format, show_marked=False)
            message, info = _export_processed(export_folder, left_path, right_path, opts, preview)

        session.left.paired.add(left_name)
        session.right.paired.add(right_name)
        session.export_folder = export_folder
        session._meta_cache.clear()
        return {"message": message, **info}


def _export_direct(export_folder: str, left_path: str, right_path: str,
                   startend: bool, preview: bool):
    """未勾选「导出时询问处理选项」：直接复制原图（不做尺寸/格式处理）。"""
    try:
        os.makedirs(export_folder, exist_ok=True)
    except Exception as exc:
        raise ToolError(f"导出失败：无法创建导出文件夹：{exc}")

    left_src, right_src = Path(left_path), Path(right_path)
    base_name = left_src.stem

    if startend:
        out_dir_l = out_dir_r = export_folder
        used = set()
        for f in os.listdir(export_folder):
            m = re.match(r"(\d+)_start\.[A-Za-z0-9]+$", f)
            if m:
                used.add(int(m.group(1)))
        pair_index = _next_free_index(used)
        l_name = f"{pair_index}_start{left_src.suffix}"
        r_name = f"{pair_index}_end{right_src.suffix}"
        try:
            shutil.copy2(left_path, os.path.join(out_dir_l, l_name))
            shutil.copy2(right_path, os.path.join(out_dir_r, r_name))
            # start/end 文件夹：标注是单个 N.txt，复制一次（跟随导出序号命名，保证与图片对应）
            num = base_name.split('_')[0]
            pair_txt = left_src.parent / (num + '.txt')
            if pair_txt.exists():
                shutil.copy2(pair_txt, os.path.join(out_dir_l, f"{pair_index}.txt"))
        except Exception as exc:
            raise ToolError(f"导出失败：{exc}")
    else:
        out_dir_l = os.path.join(export_folder, "control")
        out_dir_r = os.path.join(export_folder, "target")
        try:
            os.makedirs(out_dir_l, exist_ok=True)
            os.makedirs(out_dir_r, exist_ok=True)
        except Exception as exc:
            raise ToolError(f"导出失败：无法创建导出文件夹：{exc}")
        if left_src.name == right_src.name:
            # 左右同名：保留原名直接复制，不重命名
            l_name = r_name = left_src.name
        else:
            used = _used_pair_indices([out_dir_l, out_dir_r])
            pair_index = _next_free_index(used)
            l_name = f"pair_{pair_index:03d}{left_src.suffix}"
            r_name = f"pair_{pair_index:03d}{right_src.suffix}"
        try:
            shutil.copy2(left_path, os.path.join(out_dir_l, l_name))
            shutil.copy2(right_path, os.path.join(out_dir_r, r_name))
            left_txt = left_src.parent / (base_name + '.txt')
            right_txt = right_src.parent / (base_name + '.txt')
            if left_txt.exists():
                shutil.copy2(left_txt, os.path.join(out_dir_l, Path(l_name).stem + '.txt'))
            if right_txt.exists():
                shutil.copy2(right_txt, os.path.join(out_dir_r, Path(r_name).stem + '.txt'))
        except Exception as exc:
            raise ToolError(f"导出失败：{exc}")

    preview_name = None
    if preview:
        try:
            preview_folder = os.path.join(export_folder, PREVIEW_FOLDER_NAME)
            os.makedirs(preview_folder, exist_ok=True)
            with Image.open(left_path) as img_l, Image.open(right_path) as img_r:
                stitched = stitch_pair_preview(img_l, img_r)
            preview_name = Path(l_name).stem.replace("_start", "_pair") + '.jpg'
            _save_jpeg(stitched, os.path.join(preview_folder, preview_name))
        except Exception as exc:
            raise ToolError(f"导出失败：生成配对预览失败：{exc}")

    fmt_text = "start/end" if startend else "control/target"
    message = f"✓ 已直接复制（{fmt_text}）：{l_name} / {r_name}"
    if preview_name:
        message += f" | 预览图已保存至 {PREVIEW_FOLDER_NAME}/"
    message += " | 切换图片后可再次导出"
    return message, {"mode": "direct", "outputs": [l_name, r_name], "preview": preview_name}


def _export_processed(export_folder: str, left_path: str, right_path: str,
                      cfg: dict, do_preview: bool):
    """勾选「导出时询问处理选项」：按配置处理后导出当前配对。"""
    fill_ratio = cfg["fill_ratio"]
    portrait_crop = cfg["portrait_crop"]
    landscape_crop = cfg["landscape_crop"]
    size_mode = cfg["size_mode"]
    custom_size = cfg["custom_size"]
    do_rotate = cfg["rotate"]
    rename_mode_val = cfg["rename_mode"]
    text_content = cfg["text_content"]
    crop_region = cfg["crop_region"]
    crop_ratio = cfg["crop_ratio"]

    try:
        os.makedirs(export_folder, exist_ok=True)
    except Exception as exc:
        raise ToolError(f"导出失败：无法创建导出文件夹：{exc}")

    if rename_mode_val == 2:
        control_folder = target_folder = export_folder
        used_indices = set()
        for f in os.listdir(export_folder):
            m = re.match(r"(\d+)_start\.jpg$", f, re.IGNORECASE)
            if m:
                used_indices.add(int(m.group(1)))
        pair_index = _next_free_index(used_indices)
    else:
        control_folder = os.path.join(export_folder, "control")
        target_folder = os.path.join(export_folder, "target")
        try:
            os.makedirs(control_folder, exist_ok=True)
            os.makedirs(target_folder, exist_ok=True)
        except Exception as exc:
            raise ToolError(f"导出失败：无法创建导出文件夹：{exc}")
        pair_index = None

    left_src, right_src = Path(left_path), Path(right_path)
    left_name, right_name = left_src.name, right_src.name
    base_name = left_src.stem
    left_folder, right_folder = left_src.parent, right_src.parent

    # TXT 标注文件路径（右侧也用左图的主文件名，与原版一致）
    left_txt = left_folder / (base_name + '.txt')
    right_txt = right_folder / (base_name + '.txt')

    def alloc_name(suffix: str) -> str:
        name = f"{base_name}{suffix}.png"
        counter = 1
        while (os.path.exists(os.path.join(control_folder, name)) or
               os.path.exists(os.path.join(target_folder, name))):
            name = f"{base_name}_{counter}{suffix}.png"
            counter += 1
        return name

    rotations = [0, 90, 180, 270] if do_rotate else [0]
    exported = []
    final_size = ""

    try:
        with Image.open(left_path) as il:
            img_left_raw = il.copy()
        with Image.open(right_path) as ir:
            img_right_raw = ir.copy()

        for angle in rotations:
            img_left = img_left_raw
            img_right = img_right_raw

            # 手动裁剪区域（相对比例，两张图按相同比例裁剪）
            if crop_region:
                img_left = crop_to_region(img_left, crop_region, crop_ratio)
                img_right = crop_to_region(img_right, crop_region, crop_ratio)

            img_left = img_left.rotate(angle, expand=True)
            img_right = img_right.rotate(angle, expand=True)

            lw, lh = img_left.size
            rw, rh = img_right.size

            if size_mode == 3:
                img_left_processed = img_left
                img_right_processed = img_right
            elif fill_ratio:
                target_square_size = max(lw, rw, lh, rh)
                if portrait_crop or landscape_crop:
                    img_left_processed = crop_to_square(img_left, portrait_crop, landscape_crop).resize(
                        (target_square_size, target_square_size), Image.LANCZOS)
                    img_right_processed = crop_to_square(img_right, portrait_crop, landscape_crop).resize(
                        (target_square_size, target_square_size), Image.LANCZOS)
                else:
                    img_left_processed = fill_image_with_background(
                        img_left, (target_square_size, target_square_size))
                    img_right_processed = fill_image_with_background(
                        img_right, (target_square_size, target_square_size))
            else:
                target_w = min(lw, rw)
                target_h = min(lh, rh)
                img_left_processed = img_left.resize((target_w, target_h), Image.LANCZOS)
                img_right_processed = img_right.resize((target_w, target_h), Image.LANCZOS)

            if custom_size:
                cw, ch = custom_size
                img_left_processed = img_left_processed.resize((cw, ch), Image.LANCZOS)
                img_right_processed = img_right_processed.resize((cw, ch), Image.LANCZOS)
                final_size = f"{cw}x{ch}"
            elif size_mode == 3:
                final_size = "原始尺寸"
            elif size_mode in (1, 2):
                final_size = f"{target_square_size}x{target_square_size}"
            else:
                final_size = f"{target_w}x{target_h}"

            suffix = ROT_SUFFIX[angle]

            if rename_mode_val == 2:
                left_out_name = f"{pair_index}_start{suffix}.jpg"
                right_out_name = f"{pair_index}_end{suffix}.jpg"
                _save_jpeg(img_left_processed, os.path.join(export_folder, left_out_name))
                _save_jpeg(img_right_processed, os.path.join(export_folder, right_out_name))
                exported.append((left_out_name, right_out_name))
            else:
                export_name = alloc_name(suffix)
                _save_png(img_left_processed, os.path.join(control_folder, export_name))
                _save_png(img_right_processed, os.path.join(target_folder, export_name))
                exported.append(export_name)

        # 导出 TXT 标注文件
        if rename_mode_val == 2:
            if text_content:
                with open(os.path.join(export_folder, f"{pair_index}.txt"), 'w', encoding='utf-8') as f:
                    f.write(text_content)
            else:
                pair_txt = left_folder / (base_name.split('_')[0] + '.txt')
                if pair_txt.exists():
                    shutil.copy2(pair_txt, os.path.join(export_folder, f"{pair_index}.txt"))
                else:
                    for left_out_name, right_out_name in exported:
                        if left_txt.exists():
                            shutil.copy2(left_txt, os.path.join(
                                export_folder, Path(left_out_name).stem + '.txt'))
                        if right_txt.exists():
                            shutil.copy2(right_txt, os.path.join(
                                export_folder, Path(right_out_name).stem + '.txt'))
        else:
            for name in exported:
                txt_export_name = Path(name).stem + '.txt'
                if left_txt.exists():
                    shutil.copy2(left_txt, os.path.join(control_folder, txt_export_name))
                if right_txt.exists():
                    shutil.copy2(right_txt, os.path.join(target_folder, txt_export_name))

        # 生成配对预览拼接图
        preview_folder = None
        if do_preview:
            preview_folder = os.path.join(export_folder, PREVIEW_FOLDER_NAME)
            os.makedirs(preview_folder, exist_ok=True)
            for name in exported:
                if rename_mode_val == 2:
                    left_out_name, right_out_name = name
                    with Image.open(os.path.join(export_folder, left_out_name)) as il, \
                            Image.open(os.path.join(export_folder, right_out_name)) as ir:
                        stitched = stitch_pair_preview(il, ir)
                    preview_name = Path(left_out_name).stem.replace("_start", "_pair") + '.jpg'
                    _save_jpeg(stitched, os.path.join(preview_folder, preview_name))
                else:
                    with Image.open(os.path.join(control_folder, name)) as il, \
                            Image.open(os.path.join(target_folder, name)) as ir:
                        stitched = stitch_pair_preview(il, ir)
                    stitched.save(os.path.join(preview_folder, name), format="PNG")
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError(f"导出失败：{exc}")

    fill_text = _format_fill_text(cfg)
    if custom_size:
        fill_text += f" → 已缩放至 {custom_size[0]}×{custom_size[1]}"
    rotate_info = "（4旋转版本）" if do_rotate else ""
    crop_info = "（已按指定区域裁剪）" if crop_region else ""

    message = f"✓ 已导出{crop_info}{fill_text}{rotate_info}：共 {len(exported)} 对 ({final_size})"
    if preview_folder:
        message += f" | 预览图已保存至 {PREVIEW_FOLDER_NAME}/"
    message += " | 切换图片后可再次导出"

    outputs = [x[0] + " / " + x[1] if isinstance(x, tuple) else x for x in exported]
    return message, {"mode": "processed", "outputs": outputs, "finalSize": final_size}


# ====================================================================== #
# 一键自动配对：扫描配对
# ====================================================================== #
def _scan_pairs(session) -> dict:
    left_folder = clean_path(session.left.folder)
    right_folder = clean_path(session.right.folder)
    if not left_folder or not os.path.isdir(left_folder):
        raise ToolError("左侧面板未选择有效文件夹")
    if not right_folder or not os.path.isdir(right_folder):
        raise ToolError("右侧面板未选择有效文件夹")

    left_files = {f for f in os.listdir(left_folder) if Path(f).suffix.lower() in IMAGE_EXTS_TUPLE}
    right_files = {f for f in os.listdir(right_folder) if Path(f).suffix.lower() in IMAGE_EXTS_TUPLE}

    # 按主文件名(stem)配对：扩展名可以不同（.jpg/.webp ↔ .png）
    same_folder = folder_key(left_folder) == folder_key(right_folder)
    common_pairs = []
    if not same_folder:
        left_by_stem = {}
        for f in sorted(left_files):
            left_by_stem.setdefault(Path(f).stem, f)
        right_by_stem = {}
        for f in sorted(right_files):
            right_by_stem.setdefault(Path(f).stem, f)
        common_pairs = [(left_by_stem[s], right_by_stem[s])
                        for s in left_by_stem.keys() & right_by_stem.keys()]

    # start/end 文件夹：按数字配对（N_start ↔ N_end），与导出格式无关
    start_end_pairs = []
    end_by_num = {}
    for g in sorted(right_files):
        gm = re.match(r"^(\d+)_end\.[A-Za-z0-9]+$", g)
        if gm:
            end_by_num.setdefault(gm.group(1), g)

    def _num_key(name):
        head = name.split('_', 1)[0]
        return (int(head) if head.isdigit() else float('inf'), name)

    for f in sorted(left_files, key=_num_key):
        m = re.match(r"^(\d+)_start\.[A-Za-z0-9]+$", f)
        if m and m.group(1) in end_by_num:
            start_end_pairs.append((f, end_by_num[m.group(1)]))

    if not common_pairs and not start_end_pairs:
        raise ToolError("没有找到可配对的文件（同名(主文件名)文件，或 数字_start / 数字_end）")

    return {
        "left_folder": left_folder,
        "right_folder": right_folder,
        "common_pairs": common_pairs,
        "start_end_pairs": start_end_pairs,
    }


def plan_auto(session) -> dict:
    """「一键自动配对」第一步：校验并统计可导出配对，供前端弹出导出配置对话框。"""
    with session.lock:
        raw_export = (session.export_folder or "").strip()
        if not raw_export:
            raise ToolError("请先选择导出文件夹")
        scan = _scan_pairs(session)
        is_start_end = bool(scan["start_end_pairs"])
        all_pairs = scan["start_end_pairs"] if is_start_end else scan["common_pairs"]
        marked_names = session.marked_names_for_current_folders()
        marked_count = sum(1 for p in all_pairs if p in marked_names)
        ordered = scan["start_end_pairs"] if is_start_end else sorted(scan["common_pairs"])
        sample = [{"left": l, "right": r} for l, r in ordered[:12]]
        return {
            "total": len(all_pairs),
            "marked": marked_count,
            "kind": "startEnd" if is_start_end else "sameName",
            "onlyMarked": bool(session.only_marked and marked_count > 0),
            "preview": sample,
            "more": max(0, len(all_pairs) - len(sample)),
        }


# ====================================================================== #
# 一键自动配对：后台导出任务
# ====================================================================== #
_JOB_FIELDS = (
    "id", "status", "phase", "total", "completed", "progress",
    "success", "failed", "message", "errors", "title", "summary",
    "status_text", "result", "error",
)


class ExportJob:
    def __init__(self):
        self.id = uuid.uuid4().hex[:12]
        self._lock = threading.Lock()
        self.status = "running"        # running / done / error
        self.phase = "prepare"         # prepare / renaming / processing / done
        self.total = 0
        self.completed = 0
        self.progress = 0.0
        self.success = 0
        self.failed = 0
        self.message = "正在准备导出..."
        self.errors: list[str] = []
        self.title = ""
        self.summary = ""
        self.status_text = ""
        self.result = None
        self.error = ""
        self.created = time.time()

    def update(self, **fields):
        with self._lock:
            for k, v in fields.items():
                setattr(self, k, v)

    def add_progress(self, completed: int, total: int, success: int, failed: int, errors: list):
        with self._lock:
            self.completed = completed
            self.success = success
            self.failed = failed
            self.errors = list(errors)
            self.total = total
            self.progress = (completed / total) if total else 1.0
            self.message = f"正在处理 {completed}/{total}... 成功:{success} 失败:{failed}"

    def snapshot(self) -> dict:
        with self._lock:
            data = {k: getattr(self, k) for k in _JOB_FIELDS}
            data["errors"] = list(self.errors)
            return data


_jobs: dict[str, ExportJob] = {}
_jobs_lock = threading.Lock()
_active_job_id = ""


def get_job(job_id: str):
    with _jobs_lock:
        job = _jobs.get(str(job_id or ""))
        return job.snapshot() if job else None


def start_auto_export(session, payload: dict) -> dict:
    """校验参数并启动后台批量导出；返回任务快照，前端轮询 status 获取进度。"""
    global _active_job_id
    preview = bool(payload.get("preview"))
    pair_format = bool(payload.get("pairFormat"))

    with session.lock:
        raw_export = (session.export_folder or "").strip()
        if not raw_export:
            raise ToolError("请先选择导出文件夹")
        export_folder = clean_path(raw_export)
        scan = _scan_pairs(session)
        opts = parse_options(payload.get("options"), pair_format, show_marked=True)

        common_pairs = scan["common_pairs"]
        start_end_pairs = scan["start_end_pairs"]
        if opts["only_marked"]:
            marked_names = session.marked_names_for_current_folders()
            common_pairs = [p for p in common_pairs if p in marked_names]
            start_end_pairs = [p for p in start_end_pairs if p in marked_names]
            if not common_pairs and not start_end_pairs:
                raise ToolError(
                    "当前文件夹没有已标记的配对可导出。\n"
                    "先用 ← 标记配对，再重新执行一键自动配对。")

        # start/end 配对优先（与旧版一致）
        is_start_end = bool(start_end_pairs)
        pairs = start_end_pairs if is_start_end else common_pairs
        if not pairs:
            raise ToolError("没有找到可配对的文件（同名(主文件名)文件，或 数字_start / 数字_end）")

        session.only_marked = opts["only_marked"]
        session.export_folder = export_folder

        with _jobs_lock:
            if _active_job_id:
                active = _jobs.get(_active_job_id)
                if active is not None and active.status == "running":
                    raise ToolError("已有自动配对任务正在进行，请等待完成")
            job = ExportJob()
            _jobs[job.id] = job
            _active_job_id = job.id
            # 控制任务表大小
            if len(_jobs) > 20:
                for old_id in list(_jobs.keys())[:-20]:
                    if old_id != _active_job_id:
                        _jobs.pop(old_id, None)

    thread = threading.Thread(
        target=_run_auto_export,
        args=(session, job, export_folder, scan["left_folder"], scan["right_folder"],
              pairs, is_start_end, opts, preview),
        name="pair-auto-export",
        daemon=True,
    )
    thread.start()
    return job.snapshot()


def _rename_existing_pair_files(folder: str, mapping: dict):
    """打乱模式：把文件夹中已存在的 pair_NNN[_r90].(图片|txt) 按映射重排序号（先临时名再终名）。"""
    if not os.path.isdir(folder):
        return
    moves = []   # (临时名, 新序号, 旋转后缀, 扩展名)
    for f in os.listdir(folder):
        if not f.startswith("pair_"):
            continue
        low = f.lower()
        if low.endswith('.txt'):
            stem, ext = f[:-4], '.txt'
        elif Path(f).suffix.lower() in IMAGE_EXTS_TUPLE:
            ext = Path(f).suffix
            stem = Path(f).stem
        else:
            continue
        try:
            old_idx = int(stem[5:8])
        except (ValueError, IndexError):
            continue
        if old_idx not in mapping:
            continue
        rot_part = stem[8:] if len(stem) > 8 else ""
        temp_name = f"_temp_{old_idx:03d}{rot_part}{ext}"
        try:
            os.replace(os.path.join(folder, f), os.path.join(folder, temp_name))
        except OSError:
            continue
        moves.append((temp_name, mapping[old_idx], rot_part, ext))

    for temp_name, new_idx, rot_part, ext in moves:
        new_name = f"pair_{new_idx:03d}{rot_part}{ext}"
        try:
            os.replace(os.path.join(folder, temp_name), os.path.join(folder, new_name))
        except OSError:
            pass


def _run_auto_export(session, job: ExportJob, export_folder: str, left_folder: str,
                     right_folder: str, pairs, is_start_end: bool, opts: dict, preview: bool):
    try:
        fill_ratio = opts["fill_ratio"]
        portrait_crop = opts["portrait_crop"]
        landscape_crop = opts["landscape_crop"]
        size_mode = opts["size_mode"]
        custom_size = opts["custom_size"]
        enable_rename = opts["enable_rename"]
        rename_mode_val = opts["rename_mode"]
        shuffle_order = opts["shuffle_order"]
        do_rotate = opts["rotate"]
        do_preview = bool(preview)
        text_content = opts["text_content"]
        crop_region = opts["crop_region"]
        crop_ratio = opts["crop_ratio"]

        rotation_angles = [0, 90, 180, 270] if do_rotate else [0]

        # 创建导出目录
        try:
            os.makedirs(export_folder, exist_ok=True)
            if rename_mode_val == 2:
                control_folder = target_folder = export_folder
            else:
                control_folder = os.path.join(export_folder, "control")
                target_folder = os.path.join(export_folder, "target")
                os.makedirs(control_folder, exist_ok=True)
                os.makedirs(target_folder, exist_ok=True)
            preview_folder = os.path.join(export_folder, PREVIEW_FOLDER_NAME) if do_preview else None
            if preview_folder:
                os.makedirs(preview_folder, exist_ok=True)
        except Exception as exc:
            raise ToolError(f"无法创建导出文件夹：{exc}")

        # 展开旋转版本 → 打乱任务顺序
        task_list = []
        ordered = pairs if is_start_end else sorted(pairs)
        for left_f, right_f in ordered:
            for angle in rotation_angles:
                task_list.append((left_f, right_f, angle))
        if shuffle_order:
            random.shuffle(task_list)
        total_count = len(task_list)
        job.update(total=total_count, message=f"正在准备 {total_count} 个导出任务...")
        if total_count == 0:
            raise ToolError("没有可导出的任务")

        # 扫描已使用序号
        used_indices: set[int] = set()
        if rename_mode_val == 2:
            for f in os.listdir(export_folder):
                m = re.match(r"(\d+)_start\.jpg$", f, re.IGNORECASE)
                if m:
                    used_indices.add(int(m.group(1)))
        elif enable_rename:
            used_indices = _used_pair_indices([control_folder, target_folder])

        # 为每个任务分配序号
        file_index_map: dict = {}
        existing_index_map: dict = {}
        if rename_mode_val == 2:
            # 每对图共用同一个序号（旋转版本共用）
            next_index = 1
            for left_f, right_f, angle in task_list:
                if left_f not in file_index_map:
                    while next_index in used_indices:
                        next_index += 1
                    file_index_map[left_f] = next_index
                    next_index += 1
        elif enable_rename and shuffle_order:
            # 彻底打乱：已存在文件 + 新任务一起重新分配连续的随机序号
            total_files = len(used_indices) + total_count
            all_indices = list(range(1, total_files + 1))
            random.shuffle(all_indices)
            used_indices_list = sorted(used_indices)
            for i, old_idx in enumerate(used_indices_list):
                existing_index_map[old_idx] = all_indices[i]
            remaining_indices = all_indices[len(used_indices_list):]
            for i, (left_f, right_f, angle) in enumerate(task_list):
                file_index_map[(left_f, angle)] = remaining_indices[i]
        else:
            next_index = 1
            for left_f, right_f, angle in task_list:
                while next_index in used_indices:
                    next_index += 1
                file_index_map[(left_f, angle)] = next_index
                next_index += 1

        # 打乱模式：先重命名已存在的文件（图片 + TXT，含旋转后缀）
        if enable_rename and shuffle_order and existing_index_map:
            job.update(phase="renaming", message="已重命名已存在的文件，正在导出新文件...")
            _rename_existing_pair_files(control_folder, existing_index_map)
            if target_folder != control_folder:
                _rename_existing_pair_files(target_folder, existing_index_map)

        job.update(phase="processing", total=total_count, completed=0, success=0, failed=0,
                   progress=0.0,
                   message=f"正在处理 0/{total_count}... 成功:0 失败:0")

        success_count = 0
        error_count = 0
        errors: list[str] = []
        paired_files = set()

        def process_task(task):
            left_name, right_name, angle = task
            left_path = os.path.join(left_folder, left_name)
            right_path = os.path.join(right_folder, right_name)
            try:
                with Image.open(left_path) as il:
                    img_left_raw = il.copy()
                with Image.open(right_path) as ir:
                    img_right_raw = ir.copy()

                img_left_src, img_right_src = img_left_raw, img_right_raw
                # 手动裁剪区域（勾选并确定时才传入）：两张图按相同比例裁剪
                if crop_region:
                    img_left_src = crop_to_region(img_left_raw, crop_region, crop_ratio)
                    img_right_src = crop_to_region(img_right_raw, crop_region, crop_ratio)

                w1, h1 = img_left_src.size
                w2, h2 = img_right_src.size
                target_w = min(w1, w2)
                target_h = min(h1, h2)

                img_left = img_left_src.rotate(angle, expand=True)
                img_right = img_right_src.rotate(angle, expand=True)
                lw, lh = img_left.size
                rw, rh = img_right.size

                # 尺寸处理
                if size_mode == 3:
                    img_left_processed = img_left
                    img_right_processed = img_right
                elif fill_ratio:
                    if crop_region:
                        # 与「导出配置」单对路径一致：按裁剪/旋转后的实际尺寸取方形边长
                        target_square_size = max(lw, rw, lh, rh)
                    else:
                        # 与原版一致：旋转前较小宽高值中的较大者
                        target_square_size = max(target_w, target_h)
                    if portrait_crop or landscape_crop:
                        img_left_processed = crop_to_square(
                            img_left, portrait_crop, landscape_crop).resize(
                            (target_square_size, target_square_size), Image.LANCZOS)
                        img_right_processed = crop_to_square(
                            img_right, portrait_crop, landscape_crop).resize(
                            (target_square_size, target_square_size), Image.LANCZOS)
                    else:
                        img_left_processed = fill_image_with_background(
                            img_left, (target_square_size, target_square_size))
                        img_right_processed = fill_image_with_background(
                            img_right, (target_square_size, target_square_size))
                else:
                    if crop_region:
                        target_w, target_h = min(lw, rw), min(lh, rh)
                    img_left_processed = img_left.resize((target_w, target_h), Image.LANCZOS)
                    img_right_processed = img_right.resize((target_w, target_h), Image.LANCZOS)

                if custom_size:
                    cw, ch = custom_size
                    img_left_processed = img_left_processed.resize((cw, ch), Image.LANCZOS)
                    img_right_processed = img_right_processed.resize((cw, ch), Image.LANCZOS)

                suffix = ROT_SUFFIX[angle]

                if rename_mode_val == 2:
                    # 两两配对格式：直接存入输出文件夹 序号_start.jpg / 序号_end.jpg
                    pair_idx = file_index_map[left_name]
                    _save_jpeg(img_left_processed, os.path.join(export_folder, f"{pair_idx}_start{suffix}.jpg"))
                    _save_jpeg(img_right_processed, os.path.join(export_folder, f"{pair_idx}_end{suffix}.jpg"))

                    # TXT：优先写入对话框文本内容，否则复制源文件夹的 N.txt（每对只处理一次）
                    if angle == 0:
                        if text_content:
                            with open(os.path.join(export_folder, f"{pair_idx}.txt"), 'w', encoding='utf-8') as f:
                                f.write(text_content)
                        else:
                            num = Path(left_name).stem.split('_')[0]
                            pair_txt = os.path.join(left_folder, num + '.txt')
                            if os.path.exists(pair_txt):
                                shutil.copy2(pair_txt, os.path.join(export_folder, f"{pair_idx}.txt"))

                    if preview_folder:
                        stitched = stitch_pair_preview(img_left_processed, img_right_processed)
                        _save_jpeg(stitched, os.path.join(preview_folder, f"{pair_idx}_pair{suffix}.jpg"))
                    return (left_name, right_name, True, None)

                if enable_rename:
                    file_index = file_index_map[(left_name, angle)]
                    export_name = f"pair_{file_index:03d}{suffix}.png"
                else:
                    export_name = f"{Path(left_name).stem}{suffix}.png"

                _save_png(img_left_processed, os.path.join(control_folder, export_name))
                _save_png(img_right_processed, os.path.join(target_folder, export_name))

                # 导出同名 TXT 标注文件
                txt_name = Path(left_name).stem + '.txt'
                left_txt = os.path.join(left_folder, txt_name)
                right_txt = os.path.join(right_folder, txt_name)
                if os.path.exists(left_txt):
                    left_txt_out = (f"pair_{file_index:03d}{suffix}.txt" if enable_rename
                                    else f"{Path(left_name).stem}{suffix}.txt")
                    shutil.copy2(left_txt, os.path.join(control_folder, left_txt_out))
                if os.path.exists(right_txt):
                    right_txt_out = (f"pair_{file_index:03d}{suffix}.txt" if enable_rename
                                     else f"{Path(right_name).stem}{suffix}.txt")
                    shutil.copy2(right_txt, os.path.join(target_folder, right_txt_out))

                if preview_folder:
                    stitched = stitch_pair_preview(img_left_processed, img_right_processed)
                    _save_png(stitched, os.path.join(preview_folder, export_name))

                return (left_name, right_name, True, None)
            except Exception as exc:
                return (left_name, right_name, False, str(exc))

        completed = 0
        with ThreadPoolExecutor(max_workers=EXPORT_MAX_WORKERS) as executor:
            future_to_task = {executor.submit(process_task, task): task for task in task_list}
            for future in as_completed(future_to_task):
                try:
                    left_name, right_name, success, error_msg = future.result()
                except Exception as exc:
                    task = future_to_task[future]
                    left_name, right_name, success, error_msg = task[0], task[1], False, str(exc)
                completed += 1
                if success:
                    success_count += 1
                    paired_files.add((left_name, right_name))
                else:
                    error_count += 1
                    errors.append(f"{left_name} ↔ {right_name}: {error_msg}")
                job.add_progress(completed, total_count, success_count, error_count, errors[:50])
                # 每完成一项都标记成功的配对（轮询结束前就刷新列表颜色）
                if success:
                    with session.lock:
                        session.left.paired.add(left_name)
                        session.right.paired.add(right_name)

        # 结果汇总
        rotate_info = "（4旋转版本）" if do_rotate else ""
        if size_mode == 3:
            fill_info = ""
        elif fill_ratio:
            fill_info = "（已裁剪为 1:1）" if (portrait_crop or landscape_crop) else "（已填充为 1:1 白色背景）"
        else:
            fill_info = ""
        if custom_size:
            fill_info += f" → 已缩放至 {custom_size[0]}×{custom_size[1]}"
        if crop_region:
            fill_info = "（已按指定区域裁剪）" + fill_info

        preview_line = f"\n- {preview_folder}" if preview_folder else ""
        if rename_mode_val == 2:
            save_lines = f"- {export_folder}"
        else:
            save_lines = f"- {control_folder}\n- {target_folder}"

        if error_count == 0:
            title = "完成"
            summary = (f"成功导出 {success_count} 对图片！{fill_info}{rotate_info}\n"
                       f"所有文件保存到:\n{save_lines}{preview_line}")
        else:
            title = "部分完成"
            error_details = "\n".join(errors[:5])
            if error_count > 5:
                error_details += f"\n... 还有 {error_count - 5} 个错误"
            summary = (f"成功导出 {success_count} 对图片，失败 {error_count} 对。\n"
                       f"{rotate_info}\n\n错误详情:\n{error_details}")

        preview_note = " | 预览图已生成" if preview_folder else ""
        status_text = f"✓ 自动配对完成 | 成功:{success_count} | 失败:{error_count}{preview_note}"

        with session.lock:
            for left_name, right_name in paired_files:
                session.left.paired.add(left_name)
                session.right.paired.add(right_name)

        job.update(
            status="done", phase="done", title=title, summary=summary,
            status_text=status_text, completed=total_count, progress=1.0,
            message=status_text,
            result={
                "ok": error_count == 0,
                "title": title,
                "summary": summary,
                "statusText": status_text,
                "success": success_count,
                "failed": error_count,
                "errors": errors[:50],
                "folders": {
                    "export": export_folder,
                    "control": control_folder,
                    "target": target_folder,
                    "preview": preview_folder,
                },
            },
        )
    except ToolError as exc:
        job.update(status="error", phase="done", error=str(exc), message=str(exc))
    except Exception as exc:  # pragma: no cover - 兜底
        traceback.print_exc()
        msg = f"自动配对失败：{exc}"
        job.update(status="error", phase="done", error=msg, message=msg)