#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
图片配对工具 · 会话状态

管理左右面板（文件夹、图片列表、当前索引、已导出/已标记集合）、导出文件夹、
手动标记的配对、裁剪区域，以及文件夹加载/选择同步/同步切换/删除/覆盖等操作。
所有修改都在 self.lock 保护下进行，供 FastAPI 路由与导出线程调用。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
from pathlib import Path

from config import APP_ID, APP_VERSION, BATCH_STATE_FILE, IMAGE_EXTENSIONS
from utils import get_image_files, order_files_for_reading, stable_shuffle_key

_START_NAME_RE = re.compile(r"^\d+_start\.[A-Za-z0-9]+$")
_END_NAME_RE = re.compile(r"^\d+_end\.[A-Za-z0-9]+$")
_START_STEM_RE = re.compile(r"^(\d+)_start$", re.IGNORECASE)
_END_STEM_RE = re.compile(r"^(\d+)_end$", re.IGNORECASE)
_SIDE_STEM_RE = re.compile(r"^(\d+)_(start|end)$")


class ToolError(Exception):
    """带用户可读消息的业务错误（路由层转成 400 JSON）。"""


def batch_shuffle_default() -> bool:
    """读取动漫转写实最近一次运行的乱序设置，作为「乱序读取」的默认值。"""
    try:
        return bool(json.loads(Path(BATCH_STATE_FILE).read_text("utf-8")).get("shuffle_order"))
    except Exception:
        return False


def folder_key(folder: str) -> str:
    return os.path.normcase(os.path.abspath(folder)) if folder else ""


def clean_path(raw) -> str:
    """整理用户输入 / 对话框返回的路径：去空白与引号、展开 ~、规范分隔符。"""
    if raw is None:
        return ""
    s = str(raw).strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        s = s[1:-1].strip()
    if not s:
        return ""
    s = os.path.expanduser(s)
    try:
        s = os.path.normpath(s)
    except Exception:
        pass
    return s


def _num_sort_key(name: str):
    """start/end 列表按数字序号排序。"""
    head = Path(name).stem.split('_')[0]
    try:
        return (int(head), name)
    except ValueError:
        return (10 ** 18, name)


def parse_crop_region(value):
    """校验并返回相对比例裁剪区域 (x0, y0, x1, y1)；不合法则抛 ToolError。"""
    try:
        x0, y0, x1, y1 = [float(v) for v in value]
    except Exception:
        raise ToolError("裁剪区域无效，请重新设置")
    x0, x1 = sorted((max(0.0, min(1.0, x0)), max(0.0, min(1.0, x1))))
    y0, y1 = sorted((max(0.0, min(1.0, y0)), max(0.0, min(1.0, y1))))
    if x1 - x0 < 0.001 or y1 - y0 < 0.001:
        raise ToolError("裁剪区域太小，请重新设置")
    return (round(x0, 6), round(y0, 6), round(x1, 6), round(y1, 6))


def parse_crop_ratio(value):
    """校验并返回锁定宽高比 (w, h)；为空返回 None；不合法则抛 ToolError。"""
    if value in (None, "", [], ()):
        return None
    try:
        w, h = int(value[0]), int(value[1])
    except Exception:
        raise ToolError("比例格式应为 宽:高，如 4:3")
    if w <= 0 or h <= 0:
        raise ToolError("比例格式应为 宽:高，如 4:3")
    return (w, h)


class PanelState:
    """单侧面板状态"""

    def __init__(self, side: str):
        self.side = side
        self.folder = ""
        # 列表模式：folder = 扫描整个文件夹；start / end = 只看 N_start / N_end 文件
        self.list_mode = "folder"
        self.files: list[str] = []
        self.index = 0
        self.paired: set[str] = set()   # 已导出（本会话，列表行显示绿色）
        self.marked: set[str] = set()   # 当前文件夹被手动标记的文件名（橙色）

    def current_name(self) -> str:
        if 0 <= self.index < len(self.files):
            return self.files[self.index]
        return ""

    def current_path(self) -> str:
        name = self.current_name()
        return os.path.join(self.folder, name) if name else ""


class Session:
    def __init__(self):
        self.lock = threading.RLock()
        self.left = PanelState("left")
        self.right = PanelState("right")
        self.export_folder = ""
        self.shuffle_read = batch_shuffle_default()
        self.marked_pairs: set[tuple] = set()   # (左文件夹key, 左文件名, 右文件夹key, 右文件名)
        self.crop_region = None                  # (x0, y0, x1, y1) 相对比例
        self.crop_ratio = None                   # (w, h) 锁定宽高比
        self.crop_enabled = False                # 导出配置里「使用手动裁剪区域」勾选状态
        self.only_marked = False                 # 上次「仅导出已手动标记的配对」的选择
        self._meta_cache: dict = {}

    # ------------------------------------------------------------------ #
    # 基础工具
    # ------------------------------------------------------------------ #
    def _panel(self, side: str) -> PanelState:
        s = str(side or "").strip().lower()
        if s == "left":
            return self.left
        if s == "right":
            return self.right
        raise ToolError("面板参数只能是 left 或 right")

    @staticmethod
    def _side_label(side: str) -> str:
        return "左" if side == "left" else "右"

    def _apply_shuffle(self, panel: PanelState, files: list[str], mode: str) -> list[str]:
        """按「乱序读取」规则排列文件。"""
        if not self.shuffle_read:
            return files
        if mode == "start":
            return order_files_for_reading(files, None)
        if mode == "end":
            left = self.left
            if panel is self.right and left.files and left.list_mode == "start":
                # start/end 文件夹：右栏按左栏（start）的数字顺序对齐
                num_pos: dict[str, int] = {}
                for i, name in enumerate(left.files):
                    m = _START_STEM_RE.match(Path(name).stem)
                    if m:
                        num_pos.setdefault(m.group(1), i)
                def key(f):
                    m = _END_STEM_RE.match(Path(f).stem)
                    pos = num_pos.get(m.group(1), len(num_pos)) if m else len(num_pos)
                    return (pos, stable_shuffle_key(f))
                return sorted(files, key=key)
            return order_files_for_reading(files, None)
        ref = self.left.files if (panel is self.right and self.left.files and self.left.folder) else None
        return order_files_for_reading(files, ref)

    def _build_file_list(self, panel: PanelState, mode: str | None = None) -> list[str]:
        """按面板的列表模式扫描文件夹并排序（含乱序规则）。"""
        mode = mode or panel.list_mode
        folder = panel.folder
        if not folder or not os.path.isdir(folder):
            return []
        names = get_image_files(folder)
        if mode == "start":
            files = sorted([f for f in names if _START_NAME_RE.match(f)], key=_num_sort_key)
        elif mode == "end":
            files = sorted([f for f in names if _END_NAME_RE.match(f)], key=_num_sort_key)
        else:
            files = sorted(names)
        return self._apply_shuffle(panel, files, mode)

    def _reorder_panel(self, panel: PanelState, preserve_current: bool = True):
        """按当前文件夹与模式重新生成列表，保留当前图片（若仍在列表中）。"""
        prev = panel.current_name() if preserve_current else ""
        files = self._build_file_list(panel)
        panel.files = files
        if prev and prev in files:
            panel.index = files.index(prev)
        elif preserve_current:
            panel.index = max(0, min(panel.index, len(files) - 1))
        else:
            panel.index = 0

    def _reorder_right_follow_left(self):
        """左栏顺序变化后让右栏跟随（保持各自当前图片）。"""
        if self.right.files and self.right.folder and os.path.isdir(self.right.folder):
            self._reorder_panel(self.right, preserve_current=True)

    # ------------------------------------------------------------------ #
    # 文件夹加载 / 刷新 / 乱序
    # ------------------------------------------------------------------ #
    def open_folder(self, folder, side: str = "auto", smart: bool = True) -> str:
        with self.lock:
            folder = clean_path(folder)
            if not folder:
                raise ToolError("请填写或选择文件夹路径")
            if not os.path.isdir(folder):
                raise ToolError(f"文件夹不存在：{folder}")
            side = str(side or "auto").strip().lower()
            if side not in ("auto", "left", "right"):
                raise ToolError("面板参数只能是 left / right / auto")

            if smart:
                all_images = get_image_files(folder)
                start_files = [f for f in all_images if _START_NAME_RE.match(f)]
                end_files = [f for f in all_images if _END_NAME_RE.match(f)]

                # 1) start/end 文件夹：start → 左面板，end → 右面板（同一文件夹）
                if start_files and end_files:
                    self.left.folder = folder
                    self.left.list_mode = "start"
                    self.left.files = self._apply_shuffle(
                        self.left, sorted(start_files, key=_num_sort_key), "start")
                    self.left.index = 0
                    self.right.folder = folder
                    self.right.list_mode = "end"
                    self.right.files = self._apply_shuffle(
                        self.right, sorted(end_files, key=_num_sort_key), "end")
                    self.right.index = 0
                    self._refresh_mark_highlights()
                    start_nums = {Path(f).stem.split('_')[0] for f in start_files}
                    end_nums = {Path(f).stem.split('_')[0] for f in end_files}
                    pair_count = len(start_nums & end_nums)
                    return (f"✓ 已加载 start/end 文件夹：start → 左面板 | end → 右面板"
                            f"（{pair_count} 对）")

                # 2) 含 control / target 子文件夹：control → 左，target → 右
                control_folder = os.path.join(folder, "control")
                target_folder = os.path.join(folder, "target")
                if os.path.isdir(control_folder) and os.path.isdir(target_folder):
                    self.left.folder = control_folder
                    self.left.list_mode = "folder"
                    self.left.files = self._build_file_list(self.left)
                    self.left.index = 0
                    self.right.folder = target_folder
                    self.right.list_mode = "folder"
                    self.right.files = self._build_file_list(self.right)
                    self.right.index = 0
                    self._refresh_mark_highlights()
                    return "✓ 已自动加载：control → 左面板 | target → 右面板"

            # 3) 普通文件夹：只加载到指定一侧
            if side == "auto":
                # 顶栏「打开配对文件夹」未识别到配对结构时：优先填左侧；左侧已有内容则填右侧
                if not self.left.files:
                    side = "left"
                elif not self.right.files:
                    side = "right"
                else:
                    side = "left"
            panel = self._panel(side)
            panel.folder = folder
            panel.list_mode = "folder"
            panel.files = self._build_file_list(panel)
            panel.index = 0
            if panel is self.left and self.shuffle_read:
                self._reorder_right_follow_left()
            self._refresh_mark_highlights()
            return f"已导入：{folder}"

    def refresh(self, side: str, preserve_current: bool = False) -> str:
        with self.lock:
            panel = self._panel(side)
            if not panel.folder:
                return "尚未选择文件夹"
            if not os.path.isdir(panel.folder):
                raise ToolError(f"文件夹不存在：{panel.folder}")
            self._reorder_panel(panel, preserve_current=preserve_current)
            if panel is self.left and self.shuffle_read:
                self._reorder_right_follow_left()
            self._refresh_mark_highlights()
            return ""

    def set_shuffle(self, value: bool):
        """切换「乱序读取」并重排两侧列表（保持各自当前图片）。"""
        with self.lock:
            self.shuffle_read = bool(value)
            if self.left.files:
                self.refresh("left", preserve_current=True)
                # 开启乱序时左栏刷新已顺带重排右栏；关闭时需补一次
                if self.right.files and not self.shuffle_read:
                    self.refresh("right", preserve_current=True)
            elif self.right.files:
                self.refresh("right", preserve_current=True)

    def set_export_folder(self, folder):
        with self.lock:
            self.export_folder = clean_path(folder)

    # ------------------------------------------------------------------ #
    # 选择 / 切换
    # ------------------------------------------------------------------ #
    @staticmethod
    def _match_index(name: str, files: list[str]):
        """在另一侧列表中查找 name 的配对项：同名 → 同主文件名 → N_start ↔ N_end。"""
        if not name or not files:
            return None
        if name in files:
            return files.index(name)
        stem = Path(name).stem
        for i, other_name in enumerate(files):
            if Path(other_name).stem == stem:
                return i
        m = _SIDE_STEM_RE.match(stem)
        if m:
            num, current_side = m.group(1), m.group(2).lower()
            target_side = 'end' if current_side == 'start' else 'start'
            for i, other_name in enumerate(files):
                om = _SIDE_STEM_RE.match(Path(other_name).stem)
                if om and om.group(1) == num and om.group(2).lower() == target_side:
                    return i
        return None

    def select(self, side: str, index: int) -> None:
        """点击列表选择图片；另一侧按 同名 → 同主文件名 → N_start↔N_end 对齐。"""
        with self.lock:
            panel = self._panel(side)
            try:
                index = int(index)
            except Exception:
                raise ToolError("索引参数无效")
            if index < 0 or index >= len(panel.files):
                raise ToolError("索引超出范围")
            panel.index = index
            name = panel.files[index]
            other = self.right if panel is self.left else self.left
            if not other.files:
                return
            other_index = self._match_index(name, other.files)
            if other_index is not None:
                other.index = other_index

    def navigate(self, side: str, action: str) -> None:
        """单侧面板导航（面板上的「上一个 / 下一个」按钮）。"""
        with self.lock:
            panel = self._panel(side)
            action = str(action or "").strip().lower()
            if action == "prev":
                if panel.index > 0:
                    panel.index -= 1
            elif action == "next":
                if panel.index < len(panel.files) - 1:
                    panel.index += 1
            else:
                raise ToolError("导航动作只能是 prev 或 next")

    def _sync_status(self, prefix: str) -> str:
        left, right = self.left, self.right
        left_info = f"左:{left.index + 1}/{len(left.files)}" if left.files else "左：无"
        right_info = f"右:{right.index + 1}/{len(right.files)}" if right.files else "右：无"
        return f"{prefix} | {left_info} | {right_info}"

    def sync_step(self, direction: str):
        """同步上一张 / 下一张：立刻跳到匹配的配对展示；返回 (状态文案, 是否无变化)。

        优先右侧配合左侧：左侧先走到相邻图片，右侧直接跳到它的配对项；
        左侧走不了或对面没有它的配对时，再让右侧走到相邻图片、左侧跳到它的配对项；
        两边都匹配不到时保持当前图片不动。
        """
        with self.lock:
            direction = str(direction or "").strip().lower()
            if direction not in ("prev", "next"):
                raise ToolError("方向只能是 prev 或 next")
            left, right = self.left, self.right
            delta = 1 if direction == "next" else -1

            # 1) 优先右侧配合左侧：左图前进一张，右图跳到它的配对项
            lc = left.index + delta
            left_has_next = 0 <= lc < len(left.files)
            if left_has_next and right.files:
                ri = self._match_index(left.files[lc], right.files)
                if ri is not None:
                    left.index = lc
                    right.index = ri
                    return self._sync_status("✓ 同步切换完成"), False

            # 2) 左侧走不了 / 无配对：右侧前进一张，左侧跳到它的配对项
            rc = right.index + delta
            right_has_next = 0 <= rc < len(right.files)
            if right_has_next and left.files:
                li = self._match_index(right.files[rc], left.files)
                # 只接受当前前进方向上的匹配，避免两侧顺序不一致时来回跳
                if li is not None and ((delta > 0 and li > left.index) or (delta < 0 and li < left.index)):
                    right.index = rc
                    left.index = li
                    return self._sync_status("✓ 同步切换完成"), False

            # 3) 都匹配不到：不切图
            if not left_has_next and not right_has_next:
                return ("两侧都已到最后一张图片" if delta > 0 else "两侧都已到第一张图片"), True
            return "左右都匹配不到", True

    # ------------------------------------------------------------------ #
    # 手动标记（← 标记 / → 取消）
    # ------------------------------------------------------------------ #
    def _current_pair_key(self):
        left, right = self.left, self.right
        if not left.files or not right.files:
            return None
        lname, rname = left.current_name(), right.current_name()
        if not lname or not rname:
            return None
        return (folder_key(left.folder), lname, folder_key(right.folder), rname)

    def marked_names_for_current_folders(self) -> set:
        """当前左右文件夹下已标记的 (左文件名, 右文件名) 集合"""
        left_key, right_key = folder_key(self.left.folder), folder_key(self.right.folder)
        return {(l, r) for (fk_l, l, fk_r, r) in self.marked_pairs
                if fk_l == left_key and fk_r == right_key}

    def _refresh_mark_highlights(self):
        left_key, right_key = folder_key(self.left.folder), folder_key(self.right.folder)
        self.left.marked = {l for (fk_l, l, fk_r, r) in self.marked_pairs if fk_l == left_key}
        self.right.marked = {r for (fk_l, l, fk_r, r) in self.marked_pairs if fk_r == right_key}

    def toggle_mark(self, action: str) -> str:
        with self.lock:
            action = str(action or "").strip().lower()
            if action not in ("mark", "unmark"):
                raise ToolError("动作只能是 mark 或 unmark")
            key = self._current_pair_key()
            if key is None:
                return "两侧都有图片时才能标记配对"
            if action == "mark":
                self.marked_pairs.add(key)
                self._refresh_mark_highlights()
                count = len(self.marked_names_for_current_folders())
                return f"✓ 已标记当前配对（当前文件夹共 {count} 对）| ← 标记 / → 取消"
            if key not in self.marked_pairs:
                return "当前配对未标记（← 标记 / → 取消）"
            self.marked_pairs.discard(key)
            self._refresh_mark_highlights()
            count = len(self.marked_names_for_current_folders())
            return f"✓ 已取消标记当前配对（当前文件夹共 {count} 对）"

    # ------------------------------------------------------------------ #
    # 删除 / 覆盖
    # ------------------------------------------------------------------ #
    @staticmethod
    def delete_related_txt(image_path):
        """删除图片对应的标注 txt（删图时一并清理，避免残留）

        两种命名约定都处理：
        - 同名 txt：control/target 模式，1.jpg -> 1.txt
        - start/end 共用 txt：N_start.jpg / N_end.jpg 共用同一个 N.txt，
          只有配对的另一张图也已不存在时才删，避免误删还有图的标注
        """
        img_path = Path(image_path)

        same_txt = img_path.with_suffix('.txt')
        if same_txt.exists():
            try:
                os.remove(same_txt)
            except OSError:
                pass

        m = _SIDE_STEM_RE.match(img_path.stem)
        if not m:
            return

        num, side = m.group(1), m.group(2).lower()
        other_side = 'end' if side == 'start' else 'start'
        # 配对的另一张图还在，标注保留
        try:
            for f in img_path.parent.glob(f"{num}_{other_side}.*"):
                if f.suffix.lower() in IMAGE_EXTENSIONS:
                    return
        except OSError:
            return

        pair_txt = img_path.parent / f"{num}.txt"
        if pair_txt.exists():
            try:
                os.remove(pair_txt)
            except OSError:
                pass

    def delete(self, scope: str = "both") -> str:
        """删除当前图片（连带清理相关 TXT）。scope: both / left / right"""
        with self.lock:
            scope = str(scope or "both").strip().lower()
            if scope not in ("both", "left", "right"):
                raise ToolError("删除范围只能是 both / left / right")
            panels = {"left": [self.left], "right": [self.right],
                      "both": [self.left, self.right]}[scope]
            if all(not p.files for p in panels):
                return "两侧都没有可删除的图片" if scope == "both" else "该侧没有可删除的图片"

            for p in panels:
                path = p.current_path()
                if not path:
                    continue
                try:
                    if os.path.exists(path):
                        os.remove(path)
                        self.delete_related_txt(path)
                    p.files.pop(p.index)
                    if p.index >= len(p.files):
                        p.index = max(0, len(p.files) - 1)
                except Exception as exc:
                    msg = f"左侧删除失败：{exc}" if scope == "both" else f"删除失败：{exc}"
                    raise ToolError(msg) from exc

            self._refresh_mark_highlights()
            if scope == "both":
                return self._sync_status("✓ 同步删除完成")
            p = panels[0]
            if p.files:
                return f"✓ 已删除 | {self._side_label(p.side)}侧当前：{p.index + 1}/{len(p.files)}"
            return "✓ 已删除 | 该侧已无图片"

    def copy_left_to_right(self) -> str:
        """用当前左图覆盖右图（右面板原文件永久替换）。"""
        with self.lock:
            left_path = self.left.current_path()
            right_path = self.right.current_path()
            if not left_path:
                raise ToolError("左侧面板没有选中的图片")
            if not right_path:
                raise ToolError("右侧面板没有选中的图片，无法覆盖")
            left_name, right_name = Path(left_path).name, Path(right_path).name
            try:
                shutil.copy2(left_path, right_path)
            except Exception as exc:
                raise ToolError(f"覆盖失败：{exc}") from exc
            self._meta_cache.clear()
            return f"✓ 已用左图 ({left_name}) 覆盖右图 ({right_name})"

    # ------------------------------------------------------------------ #
    # 裁剪区域设置
    # ------------------------------------------------------------------ #
    def set_crop(self, payload: dict) -> None:
        with self.lock:
            if "enabled" in payload:
                self.crop_enabled = bool(payload.get("enabled"))
            if "region" in payload:
                region = payload.get("region")
                if region is None:
                    self.crop_region = None
                    self.crop_ratio = None
                else:
                    self.crop_region = parse_crop_region(region)
                    self.crop_ratio = parse_crop_ratio(payload.get("ratio"))
            elif "ratio" in payload:
                self.crop_ratio = parse_crop_ratio(payload.get("ratio"))

    # ------------------------------------------------------------------ #
    # 图片元信息 / 路径
    # ------------------------------------------------------------------ #
    def image_path_at(self, side: str, index: int = -1) -> str:
        """取指定面板 / 索引的图片绝对路径；不存在返回空串。"""
        with self.lock:
            try:
                panel = self._panel(side)
            except ToolError:
                return ""
            idx = panel.index if index is None or int(index) < 0 else int(index)
            if idx < 0 or idx >= len(panel.files):
                return ""
            path = os.path.join(panel.folder, panel.files[idx])
            return path if os.path.isfile(path) else ""

    def image_meta(self, path: str):
        """读取图片宽高（只读文件头）并缓存。"""
        try:
            st = os.stat(path)
        except OSError:
            return None
        key = (path, st.st_mtime_ns, st.st_size)
        cached = self._meta_cache.get(key)
        if cached is not None:
            return cached
        try:
            from PIL import Image
            with Image.open(path) as im:
                width, height = im.size
        except Exception:
            return None
        meta = {
            "width": int(width),
            "height": int(height),
            "bytes": int(st.st_size),
            "mtimeNs": int(st.st_mtime_ns),
            "version": f"{st.st_mtime_ns}-{st.st_size}",
        }
        if len(self._meta_cache) > 256:
            self._meta_cache.clear()
        self._meta_cache[key] = meta
        return meta

    # ------------------------------------------------------------------ #
    # 状态快照
    # ------------------------------------------------------------------ #
    def snapshot(self) -> dict:
        with self.lock:
            self._refresh_mark_highlights()

            def panel_state(p: PanelState) -> dict:
                cur = p.current_name()
                info = None
                if cur:
                    meta = self.image_meta(os.path.join(p.folder, cur))
                    if meta:
                        info = {"name": cur, **meta}
                return {
                    "side": p.side,
                    "folder": p.folder,
                    "folderKey": folder_key(p.folder),
                    "listMode": p.list_mode,
                    "files": list(p.files),
                    "index": p.index,
                    "total": len(p.files),
                    "current": info,
                    "paired": sorted(p.paired),
                    "marked": sorted(p.marked & set(p.files)),
                }

            return {
                "app": APP_ID,
                "version": APP_VERSION,
                "left": panel_state(self.left),
                "right": panel_state(self.right),
                "exportFolder": self.export_folder,
                "shuffleRead": bool(self.shuffle_read),
                "shuffleDefault": batch_shuffle_default(),
                "onlyMarked": bool(self.only_marked),
                "markedCount": len(self.marked_names_for_current_folders()),
                "markedTotal": len(self.marked_pairs),
                "cropEnabled": bool(self.crop_enabled),
                "cropRegion": list(self.crop_region) if self.crop_region else None,
                "cropRatio": list(self.crop_ratio) if self.crop_ratio else None,
            }