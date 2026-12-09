#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
双面板图片配对工具 - 图片面板类
"""

import tkinter as tk
from tkinter import filedialog, messagebox
import os
import re
import threading
from collections import OrderedDict
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from PIL import Image, ImageTk

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    DND_AVAILABLE = True
except ImportError:
    DND_AVAILABLE = False

from config import (
    DARK_BG, DARK_FG, DARK_ENTRY_BG, DARK_BUTTON_BG, DARK_BUTTON_FG,
    DARK_CONTAINER_BG, DARK_HIGHLIGHT, MARKED_BG, MARKED_FG, IMAGE_AREA_HEIGHT,
    PREVIEW_CACHE_BUDGET, PREVIEW_URGENT_WORKERS, PREVIEW_PREFETCH_WORKERS,
    PREVIEW_FORWARD, PREVIEW_BACKWARD, PREVIEW_WARMUP_MAX_FILES,
    PREVIEW_WARMUP_STOP_RATIO, PREVIEW_BOX_MARGIN, PREVIEW_MIN_CANVAS_W,
    PREVIEW_MIN_CANVAS_H, PREVIEW_RESIZE_DEBOUNCE_MS, PREVIEW_RESIZE_MIN_DELTA,
    PREVIEW_POLL_MS, PREVIEW_PREFETCH_QUEUE_MAX
)
from utils import get_image_files, order_files_for_reading, prepare_for_tk


class ImagePanel:
    """单侧图片面板"""

    def __init__(self, parent, name, main_window, dark_mode=True, with_listbox=True, image_align=tk.E):
        self.parent = parent
        self.name = name
        self.main_window = main_window
        self.dark_mode = dark_mode
        self.with_listbox = with_listbox
        self.image_align = image_align  # 图片对齐方向：tk.E 靠右，tk.W 靠左
        self.folder_path = tk.StringVar()
        self.image_files = []
        self.current_index = 0
        self.current_image = None
        self.paired_images = set()  # 记录已导出的图片文件名（绿色）
        self.marked_images = set()  # 记录被手动标记的图片文件名（橙色，用于选择性导出）

        # 缩放相关
        self.original_image = None  # 原始图片
        self.zoom_level = 1.0  # 缩放级别
        self.min_zoom = 0.1
        self.max_zoom = 5.0

        # ── 预览加载：紧急请求与预取分开，避免预取任务挡住当前图片 ──
        self._urgent_executor = ThreadPoolExecutor(
            max_workers=PREVIEW_URGENT_WORKERS, thread_name_prefix="preview-urgent")
        self._prefetch_executor = ThreadPoolExecutor(
            max_workers=PREVIEW_PREFETCH_WORKERS, thread_name_prefix="preview-prefetch")

        # 缩略图内存缓存：key=(folder_key, filename, box_w, box_h)
        self._cache = OrderedDict()
        self._cache_bytes = 0
        self._cache_lock = threading.Lock()
        self._inflight = {}        # key -> 加载记录（用于去重 / 提升为紧急请求）
        self._desired = set()      # 当前预取窗口的 key 集合，过期的排队任务直接跳过
        self._prefetch_pending = 0 # 已提交未完成的预取任务数

        # 缓存失效代数：文件夹变化 / 画布尺寸变化后，旧任务的结果自动丢弃
        self._folder_gen = 0
        self._box_gen = 0
        self._canvas_box = (max(1, PREVIEW_MIN_CANVAS_W - PREVIEW_BOX_MARGIN),
                            max(1, PREVIEW_MIN_CANVAS_H - PREVIEW_BOX_MARGIN))

        # 最新请求优先：每次切换图片递增 token，后台结果只允许显示最新一次请求
        self._request_token = 0
        self._pending_requests = []   # 待显示的后台结果（主线程轮询）
        self._pump_running = False
        self._closing = False

        # 当前屏幕上实际显示的图片信息（对比模式直接复用，避免重复解码）
        self._displayed_path = None
        self._displayed_img = None
        self._displayed_orig_size = None

        # 整目录后台预热：只对文件数不太多的文件夹启用
        self._warmup_key = None
        self._warmup_anchor = 0

        # 画布尺寸变化（全屏 / 拖窗口）防抖
        self._configure_job = None
        self._row_colors = {}  # 文件名 -> 当前行状态（None / 'paired' / 'marked'）

        # 拖拽相关
        self.drag_start_x = 0
        self.drag_start_y = 0
        self.drag_offset_x = 0
        self.drag_offset_y = 0
        self.is_dragging = False

        self.create_widgets()

    def create_widgets(self):
        """创建面板组件"""
        # 面板框架
        if self.dark_mode:
            self.panel_frame = tk.LabelFrame(self.parent, text=self.name, padx=10, pady=10,
                                  bg=DARK_BG, fg=DARK_FG)
        else:
            self.panel_frame = tk.LabelFrame(self.parent, text=self.name, padx=10, pady=10)
        self.panel_frame.pack(fill=tk.BOTH, expand=True)
        frame = self.panel_frame

        # 文件夹选择和导航按钮（同一行）
        self.folder_frame = tk.Frame(frame, bg=DARK_BG if self.dark_mode else None)
        self.folder_frame.pack(fill=tk.X, pady=5)

        # 文件夹标签和输入框
        tk.Label(self.folder_frame, text="文件夹:", width=8,
                 bg=DARK_BG if self.dark_mode else None,
                 fg=DARK_FG if self.dark_mode else None).pack(side=tk.LEFT)
        tk.Entry(self.folder_frame, textvariable=self.folder_path, width=50,
                 bg=DARK_ENTRY_BG if self.dark_mode else None,
                 fg=DARK_FG if self.dark_mode else None).pack(side=tk.LEFT, padx=5)
        tk.Button(self.folder_frame, text="浏览", command=self.select_folder, width=6,
                  bg=DARK_BUTTON_BG if self.dark_mode else None,
                  fg=DARK_BUTTON_FG if self.dark_mode else None).pack(side=tk.LEFT)
        tk.Button(self.folder_frame, text="刷新", command=self.refresh_images, width=6,
                  bg=DARK_BUTTON_BG if self.dark_mode else None,
                  fg=DARK_BUTTON_FG if self.dark_mode else None).pack(side=tk.LEFT, padx=5)

        # 导航按钮
        tk.Button(self.folder_frame, text="← 上一个", command=self.prev_image, width=10,
                  bg=DARK_BUTTON_BG if self.dark_mode else None,
                  fg=DARK_BUTTON_FG if self.dark_mode else None).pack(side=tk.LEFT, padx=2)
        tk.Button(self.folder_frame, text="下一个 →", command=self.next_image, width=10,
                  bg=DARK_BUTTON_BG if self.dark_mode else None,
                  fg=DARK_BUTTON_FG if self.dark_mode else None).pack(side=tk.LEFT, padx=2)
        tk.Button(self.folder_frame, text="删除", command=self.delete_image, width=10,
                  bg=DARK_BUTTON_BG if self.dark_mode else None,
                  fg=DARK_BUTTON_FG if self.dark_mode else None).pack(side=tk.LEFT, padx=2)

        # 状态标签（右侧）
        self.status_label = tk.Label(self.folder_frame, text="", fg="blue" if not self.dark_mode else "#4da6ff",
                                     bg=DARK_BG if self.dark_mode else None)
        self.status_label.pack(side=tk.RIGHT, padx=5)

        # 图片展示框
        self.image_container = tk.Frame(frame, relief=tk.SUNKEN, borderwidth=2,
                                   bg=DARK_CONTAINER_BG if self.dark_mode else "#f0f0f0")
        self.image_container.pack(fill=tk.BOTH, expand=True, pady=5, padx=0)
        self.image_container.pack_propagate(False)
        self.image_container.config(height=IMAGE_AREA_HEIGHT, width=400)  # 固定高度和最小宽度

        # 创建 Canvas 用于支持拖拽和缩放
        self.image_canvas = tk.Canvas(self.image_container,
                                       bg=DARK_CONTAINER_BG if self.dark_mode else "#f0f0f0",
                                       highlightthickness=0,
                                       width=400,  # 固定 Canvas 最小宽度
                                       height=IMAGE_AREA_HEIGHT)  # 固定高度
        self.image_canvas.pack(fill=tk.BOTH, expand=True)
        self.image_canvas.pack_propagate(False)  # 禁止 Canvas 根据子组件调整大小

        # 添加拖拽功能提示标签
        if self.dark_mode:
            self.drag_hint = tk.Label(self.image_canvas, text="可拖拽移动图片 | 滚轮缩放",
                                bg=DARK_CONTAINER_BG, fg="#888888")
            self.drag_hint.place(relx=0.5, rely=0.5, anchor=tk.CENTER)

        # 在 Canvas 上创建图片（使用 create_image 而不是窗口）
        # 根据 image_align 设置锚点：tk.E=右侧图片从右对齐，tk.W=靠左对齐
        anchor = tk.NW if self.image_align == tk.W else tk.NE
        self.image_anchor = anchor  # 保存锚点用于后续缩放
        self.image_align_pos = 0 if self.image_align == tk.W else tk.RIGHT  # 保存对齐位置

        self.image_id = self.image_canvas.create_image(0, 0, anchor=anchor, image=None)

        # 绑定滚轮事件进行缩放
        self.image_canvas.bind('<MouseWheel>', self.on_mouse_wheel)
        self.image_canvas.bind('<Button-4>', self.on_mouse_wheel)
        self.image_canvas.bind('<Button-5>', self.on_mouse_wheel)

        # 绑定拖拽事件
        self.image_canvas.bind('<ButtonPress-1>', self.on_drag_start)
        self.image_canvas.bind('<B1-Motion>', self.on_drag_motion)
        self.image_canvas.bind('<ButtonRelease-1>', self.on_drag_end)

        # 画布尺寸变化（窗口缩放 / 全屏）后按新尺寸重新生成预览
        self.image_canvas.bind('<Configure>', self._on_canvas_configure)

        # 绑定拖拽事件（如果支持）
        if DND_AVAILABLE and self.dark_mode:
            self.bind_drag_drop(self.image_container)

        # 图片列表（可选）
        if self.with_listbox:
            list_frame = tk.Frame(frame, bg=DARK_BG if self.dark_mode else None)
            list_frame.pack(fill=tk.BOTH, expand=True, pady=5)
            tk.Label(list_frame, text="图片列表:",
                     bg=DARK_BG if self.dark_mode else None,
                     fg=DARK_FG if self.dark_mode else None).pack(anchor=tk.W)
            list_frame.config(height=100)
            self.listbox = tk.Listbox(list_frame, height=5,
                                      bg=DARK_ENTRY_BG if self.dark_mode else None,
                                      fg=DARK_FG if self.dark_mode else None,
                                      selectbackground=DARK_HIGHLIGHT,
                                      selectforeground=DARK_FG)
            self.listbox.pack(fill=tk.BOTH, expand=True)
            self.listbox.bind('<<ListboxSelect>>', self.on_select)
            self.listbox.bind('<FocusIn>', self._on_listbox_focus_in)
        else:
            self.listbox = None

    def create_listbox(self, parent, height=10):
        """在指定父容器中创建列表框（用于外部布局）"""
        list_frame = tk.Frame(parent, bg=DARK_BG if self.dark_mode else None)
        list_frame.pack(fill=tk.BOTH, expand=True)

        tk.Label(list_frame, text=f"{self.name} - 图片列表:",
                 bg=DARK_BG if self.dark_mode else None,
                 fg=DARK_FG if self.dark_mode else None).pack(anchor=tk.W)

        # 创建带滚动条的框架
        listbox_container = tk.Frame(list_frame, bg=DARK_BG if self.dark_mode else None)
        listbox_container.pack(fill=tk.BOTH, expand=True)

        # 创建垂直滚动条
        self.listbox_scrollbar = tk.Scrollbar(listbox_container, orient=tk.VERTICAL)
        self.listbox_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        self.listbox = tk.Listbox(listbox_container, height=height,
                                  bg=DARK_ENTRY_BG if self.dark_mode else None,
                                  fg=DARK_FG if self.dark_mode else None,
                                  selectbackground=DARK_HIGHLIGHT,
                                  selectforeground=DARK_FG,
                                  yscrollcommand=self.listbox_scrollbar.set)
        self.listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.listbox_scrollbar.config(command=self.listbox.yview)
        self.listbox.bind('<<ListboxSelect>>', self.on_select)
        self.listbox.bind('<FocusIn>', self._on_listbox_focus_in)

        return list_frame

    def on_drag_start(self, event):
        """开始拖拽"""
        self.is_dragging = True
        self.drag_start_x = event.x
        self.drag_start_y = event.y

    def on_drag_motion(self, event):
        """拖拽移动"""
        if not self.is_dragging:
            return

        dx = event.x - self.drag_start_x
        dy = event.y - self.drag_start_y

        # 移动 Canvas 中的图片
        self.image_canvas.move(self.image_id, dx, dy)

        # 更新拖拽起始位置
        self.drag_start_x = event.x
        self.drag_start_y = event.y

        # 更新偏移量
        self.drag_offset_x += dx
        self.drag_offset_y += dy

    def on_drag_end(self, event):
        """结束拖拽"""
        self.is_dragging = False

    def bind_drag_drop(self, container):
        """绑定拖拽事件"""
        container.drop_target_register(DND_FILES)
        container.dnd_bind('<<Drop>>', self.on_drop)
        container.dnd_bind('<<DragEnter>>', self.on_drag_enter)
        container.dnd_bind('<<DragLeave>>', self.on_drag_leave)

    def on_drop(self, event):
        """处理文件夹拖拽放置"""
        path = event.data

        # 清理路径：去除引号
        if path.startswith('"') and path.endswith('"'):
            path = path[1:-1]

        # 清理路径：去除 file:// 前缀
        if path.startswith('file://'):
            path = path[7:]
            from urllib.parse import unquote
            path = unquote(path)

        # 清理路径：处理 Windows 特有的 {path} 格式
        if path.startswith('{') and path.endswith('}'):
            path = path[1:-1]

        # 处理多路径情况
        paths = []
        if '\n' in path:
            paths = path.split('\n')
        elif ' ' in path and not os.path.exists(path):
            paths = path.split(' ')
        else:
            paths = [path]

        valid_folder = None
        for p in paths:
            p = p.strip()
            if not p:
                continue
            if p.startswith('"') and p.endswith('"'):
                p = p[1:-1]
            if os.path.isdir(p):
                valid_folder = p
                break

        if valid_folder:
            # start/end 文件夹：识别 数字_start / 数字_end，分别加载到左右面板
            all_images = get_image_files(valid_folder)
            start_files = [f for f in all_images if re.match(r"^\d+_start\.[A-Za-z0-9]+$", f)]
            end_files = [f for f in all_images if re.match(r"^\d+_end\.[A-Za-z0-9]+$", f)]
            if start_files and end_files:
                main_window = getattr(self, 'main_window', None)
                if main_window and hasattr(main_window, 'left_panel') and hasattr(main_window, 'right_panel'):
                    lp, rp = main_window.left_panel, main_window.right_panel
                    lp.folder_path.set(valid_folder)
                    rp.folder_path.set(valid_folder)
                    lp.refresh_images(start_files)
                    rp.refresh_images(end_files)
                    main_window.status_label.config(
                        text=f"✓ 已加载 start/end 文件夹：start → 左面板 | end → 右面板（{len(start_files)} 对）")
                    return

            # 检查是否包含 target 和 control 子文件夹
            control_folder = os.path.join(valid_folder, "control")
            target_folder = os.path.join(valid_folder, "target")

            if os.path.isdir(control_folder) and os.path.isdir(target_folder):
                # 自动分配：左面板=control，右面板=target
                main_window = getattr(self, 'main_window', None)
                if main_window and hasattr(main_window, 'left_panel') and hasattr(main_window, 'right_panel'):
                    main_window.left_panel.folder_path.set(control_folder)
                    main_window.left_panel.refresh_images()
                    main_window.right_panel.folder_path.set(target_folder)
                    main_window.right_panel.refresh_images()
                    main_window.status_label.config(text=f"✓ 已自动加载：control → 左面板 | target → 右面板")
                    return

            # 普通模式：只加载当前面板
            self.folder_path.set(valid_folder)
            self.refresh_images()
            self.status_label.config(text=f"已导入：{valid_folder}")
        else:
            messagebox.showwarning("警告", "请拖拽文件夹，而不是文件\n(未能识别到有效的文件夹路径)")

    def on_drag_enter(self, event):
        """拖拽进入时的高亮效果"""
        self.image_container.config(bg=DARK_HIGHLIGHT)

    def on_drag_leave(self, event):
        """拖拽离开时恢复原色"""
        self.image_container.config(bg=DARK_CONTAINER_BG)

    def select_folder(self):
        """选择文件夹"""
        folder = filedialog.askdirectory()
        if folder:
            self.folder_path.set(folder)
            self.refresh_images()

    def _shuffle_reading_enabled(self):
        """主窗口的「乱序读取」开关是否开启。"""
        var = getattr(self.main_window, "shuffle_read_var", None)
        try:
            return bool(var and var.get())
        except Exception:
            return False

    def _shuffle_reference_files(self):
        """右栏排序时参考左栏（control）的文件顺序。"""
        left = getattr(self.main_window, "left_panel", None)
        if left is not None and left is not self and left.image_files:
            return left.image_files
        return None

    def refresh_images(self, files=None, preserve_current=False):
        """刷新图片列表（files 传入时按数字序号排序，否则扫描整个文件夹）。"""
        folder = self.folder_path.get()
        prev_name = None
        if (preserve_current and self.image_files
                and 0 <= self.current_index < len(self.image_files)):
            prev_name = self.image_files[self.current_index]

        # 重新扫描：缓存和所有在途任务全部失效
        self._folder_gen += 1
        self._request_token += 1
        self._cache_clear()
        self._cancel_pending_requests()
        self._warmup_key = None
        self._row_colors = {}

        if files is not None:
            self.image_files = sorted(files, key=lambda f: (int(Path(f).stem.split('_')[0]), f))
        else:
            self.image_files = get_image_files(folder)
            self.image_files.sort()

        # 「乱序读取（与转写实一致）」：左栏按文件名哈希排列；右栏按左栏
        # 的主文件名顺序对齐，保证 control / target 两侧列表完全同序。
        if self._shuffle_reading_enabled():
            self.image_files = order_files_for_reading(
                self.image_files, self._shuffle_reference_files())

        if self.listbox is not None:
            self.listbox.delete(0, tk.END)
            for i, img in enumerate(self.image_files):
                self.listbox.insert(tk.END, f"{i + 1}. {img}")

        self.current_index = 0
        if prev_name:
            try:
                self.current_index = self.image_files.index(prev_name)
            except ValueError:
                pass
        if self.image_files:
            self.show_image(self.current_index)
        else:
            self.clear_preview()

        self.update_status()
        self.update_listbox_colors()
        # 换了文件夹后，主窗口据此重新计算两侧的标记高亮（标记按文件夹隔离）
        if self.main_window and hasattr(self.main_window, '_refresh_mark_highlights'):
            self.main_window._refresh_mark_highlights()
        self._notify_pair_changed()

        # 左栏（control）顺序变化时，让右栏跟着重排（保持各自当前图片）
        if (self._shuffle_reading_enabled() and self.main_window
                and self is getattr(self.main_window, "left_panel", None)):
            right = getattr(self.main_window, "right_panel", None)
            if right is not None and right.image_files:
                right.refresh_images(preserve_current=True)

    def on_select(self, event):
        """列表选择事件 - 点击图片时检测另一侧同名文件并选中（支持不同后缀名配对）"""
        selection = self.listbox.curselection()
        if selection:
            self.current_index = selection[0]
            # 从带序号的文本中提取文件名（格式："1. filename.jpg"）
            selected_text = self.listbox.get(self.current_index)
            selected_filename = selected_text.split('. ', 1)[1] if '. ' in selected_text else selected_text

            main_window = getattr(self, 'main_window', None)
            other_panel = None

            if main_window and hasattr(main_window, 'left_panel') and hasattr(main_window, 'right_panel'):
                if self == main_window.left_panel:
                    other_panel = main_window.right_panel
                elif self == main_window.right_panel:
                    other_panel = main_window.left_panel

            if other_panel and other_panel.image_files:
                # 提取文件名主体（不含后缀），用于不同后缀名的配对
                from pathlib import Path
                selected_name_stem = Path(selected_filename).stem

                # 先尝试精确匹配（完全相同的文件名）
                try:
                    other_index = other_panel.image_files.index(selected_filename)
                except ValueError:
                    # 精确匹配失败，尝试匹配相同文件名的不同后缀版本
                    other_index = None
                    for i, other_filename in enumerate(other_panel.image_files):
                        other_name_stem = Path(other_filename).stem
                        if other_name_stem == selected_name_stem:
                            other_index = i
                            break

                    # start/end 按数字配对：N_start ↔ N_end
                    if other_index is None:
                        m = re.match(r"^(\d+)_(start|end)$", selected_name_stem)
                        if m:
                            num, side = m.group(1), m.group(2)
                            target_side = 'end' if side == 'start' else 'start'
                            for i, other_filename in enumerate(other_panel.image_files):
                                om = re.match(r"^(\d+)_(start|end)$", Path(other_filename).stem)
                                if om and om.group(1) == num and om.group(2) == target_side:
                                    other_index = i
                                    break

                if other_index is not None:
                    if other_panel.current_index != other_index:
                        other_panel.current_index = other_index
                        other_panel.show_image(other_index)
                        other_panel.listbox.selection_clear(0, tk.END)
                        other_panel.listbox.selection_set(other_index)

            self.show_image(self.current_index)

    def _on_listbox_focus_in(self, event):
        """列表获得焦点时，确保选中项与当前预览的 current_index 一致"""
        if self.image_files and self.current_index < len(self.image_files):
            self.listbox.selection_clear(0, tk.END)
            self.listbox.selection_set(self.current_index)
            self.listbox.activate(self.current_index)
            self.listbox.see(self.current_index)

    # ── 预览加载内部实现 ──

    def _get_canvas_box(self):
        """在主线程读取画布尺寸，返回缩略图目标框（后台线程禁止调用 Tk）"""
        w = max(self.image_canvas.winfo_width(), PREVIEW_MIN_CANVAS_W)
        h = max(self.image_canvas.winfo_height(), PREVIEW_MIN_CANVAS_H)
        return (max(1, w - PREVIEW_BOX_MARGIN), max(1, h - PREVIEW_BOX_MARGIN))

    @staticmethod
    def _make_cache_key(folder_key, filename, box):
        return (folder_key, filename, box[0], box[1])

    @staticmethod
    def _estimate_image_bytes(img):
        return img.width * img.height * max(1, len(img.getbands()))

    def _cache_get(self, key):
        with self._cache_lock:
            entry = self._cache.get(key)
            if entry is not None:
                self._cache.move_to_end(key)
            return entry

    def _cache_put(self, key, img, orig_size, folder_gen, box_gen):
        nbytes = self._estimate_image_bytes(img)
        with self._cache_lock:
            if self._closing or folder_gen != self._folder_gen or box_gen != self._box_gen:
                return False
            old = self._cache.pop(key, None)
            if old is not None:
                self._cache_bytes -= old['bytes']
            if nbytes > PREVIEW_CACHE_BUDGET:
                return False
            self._cache[key] = {'img': img, 'orig_size': orig_size, 'bytes': nbytes}
            self._cache_bytes += nbytes
            # LRU 淘汰；新加入的 key 在末尾，不会被误删
            while self._cache_bytes > PREVIEW_CACHE_BUDGET and len(self._cache) > 1:
                oldest = next(iter(self._cache))
                entry = self._cache.pop(oldest)
                self._cache_bytes -= entry['bytes']
            return True

    def _cache_clear(self):
        with self._cache_lock:
            self._cache.clear()
            self._cache_bytes = 0
            self._inflight.clear()
            self._desired = set()
            self._prefetch_pending = 0

    def _purge_cached_name(self, filename):
        """删除图片后清掉它的缓存 / 在途任务"""
        with self._cache_lock:
            for key in [k for k in self._cache if k[1] == filename]:
                entry = self._cache.pop(key)
                self._cache_bytes -= entry['bytes']
            for key in [k for k in self._inflight if k[1] == filename]:
                record = self._inflight.pop(key)
                future = record.get('future')
                # 只有成功取消（任务不会执行）才需要手动减计数，
                # 运行中的任务会在自己的 finally 里减。
                if future is not None and future.cancel() and not record.get('urgent'):
                    self._prefetch_pending = max(0, self._prefetch_pending - 1)

    @staticmethod
    def _render_preview(folder, filename, box):
        """解码并生成缩略图（后台线程执行，不碰 Tk）"""
        path = os.path.join(folder, filename)
        with Image.open(path) as im:
            orig_size = im.size
            # JPEG 直接按 1/2、1/4、1/8 降采样解码，大图能快 2-5 倍
            if getattr(im, 'format', None) == 'JPEG':
                try:
                    im.draft('RGB', box)
                except Exception:
                    pass
            scale = min(box[0] / im.width, box[1] / im.height)
            if scale != 1.0:
                new_w = max(1, int(im.width * scale))
                new_h = max(1, int(im.height * scale))
                img = im.resize((new_w, new_h), Image.LANCZOS, reducing_gap=2.0)
            else:
                img = im.copy()
        return prepare_for_tk(img), orig_size

    def _load_task(self, folder, filename, box, folder_gen, box_gen, key, record, urgent):
        """解码 → 缓存 → 返回结果；只有紧急 / 被提升的任务才会被主线程显示"""
        try:
            with self._cache_lock:
                if self._closing or folder_gen != self._folder_gen or box_gen != self._box_gen:
                    return None
                if not urgent and not record.get('promoted') and key not in self._desired:
                    return None
            img, orig_size = self._render_preview(folder, filename, box)
            self._cache_put(key, img, orig_size, folder_gen, box_gen)
            return {'img': img, 'orig_size': orig_size, 'error': None}
        except Exception as e:
            return {'img': None, 'orig_size': None, 'error': str(e)}
        finally:
            with self._cache_lock:
                if self._inflight.get(key) is record:
                    del self._inflight[key]
                if not urgent:
                    self._prefetch_pending = max(0, self._prefetch_pending - 1)

    def _set_prefetch_window(self, folder, folder_key, anchor, box):
        """登记预取窗口并提交缺失的预取任务"""
        total = len(self.image_files)
        candidates = []
        for d in range(1, PREVIEW_FORWARD + 1):
            i = anchor + d
            if i < total:
                candidates.append(i)
            if d <= PREVIEW_BACKWARD:
                j = anchor - d
                if j >= 0:
                    candidates.append(j)

        desired = set(self._make_cache_key(folder_key, self.image_files[i], box)
                      for i in candidates)
        with self._cache_lock:
            self._desired = desired

        folder_gen, box_gen = self._folder_gen, self._box_gen
        for i in candidates:
            filename = self.image_files[i]
            key = self._make_cache_key(folder_key, filename, box)
            with self._cache_lock:
                if self._closing or key in self._cache or key in self._inflight:
                    continue
                if self._prefetch_pending >= PREVIEW_PREFETCH_QUEUE_MAX:
                    continue
                self._prefetch_pending += 1
                record = {'future': None, 'urgent': False, 'promoted': False}
                self._inflight[key] = record
            future = self._prefetch_executor.submit(
                self._load_task, folder, filename, box,
                folder_gen, box_gen, key, record, False)
            record['future'] = future

    def _ensure_warmup(self, folder, folder_key, box):
        """文件数不多的文件夹：后台整目录预热，之后任意跳转都是缓存命中"""
        if len(self.image_files) > PREVIEW_WARMUP_MAX_FILES or not self.image_files:
            return
        warm_key = (self._folder_gen, self._box_gen, folder_key)
        if self._warmup_key == warm_key:
            return
        self._warmup_key = warm_key
        self._prefetch_executor.submit(
            self._warmup_task, folder, folder_key, box, list(self.image_files),
            self._folder_gen, self._box_gen, self.current_index)

    def _warmup_task(self, folder, folder_key, box, files, folder_gen, box_gen, anchor):
        total = len(files)

        def build_order(start):
            order = [start]
            for d in range(1, total):
                if start + d < total:
                    order.append(start + d)
                if start - d >= 0:
                    order.append(start - d)
            return order

        anchor = min(max(0, anchor), total - 1)
        order = build_order(anchor)
        i = 0
        while i < len(order):
            if self._closing or folder_gen != self._folder_gen or box_gen != self._box_gen:
                return
            # 用户浏览位置变化后，从新位置附近继续
            if i % 32 == 0:
                new_anchor = self._warmup_anchor
                if abs(new_anchor - anchor) >= 8:
                    anchor = min(max(0, new_anchor), total - 1)
                    order = build_order(anchor)
                    i = 0
            idx = order[i]
            i += 1
            filename = files[idx]
            key = self._make_cache_key(folder_key, filename, box)
            with self._cache_lock:
                if key in self._cache or key in self._inflight:
                    continue
                if self._cache_bytes >= PREVIEW_CACHE_BUDGET * PREVIEW_WARMUP_STOP_RATIO:
                    return
            try:
                img, orig_size = self._render_preview(folder, filename, box)
            except Exception:
                continue
            self._cache_put(key, img, orig_size, folder_gen, box_gen)

    def _cancel_pending_requests(self):
        """取消尚未开始执行的显示请求（运行中的任务靠 token 丢弃结果）"""
        keep = []
        for req in self._pending_requests:
            if req['future'].cancel():
                record = req.get('record')
                if record is not None:
                    with self._cache_lock:
                        if self._inflight.get(req['key']) is record:
                            del self._inflight[req['key']]
                        if not record.get('urgent'):
                            self._prefetch_pending = max(0, self._prefetch_pending - 1)
                continue
            keep.append(req)
        self._pending_requests = keep

    def _start_pump(self):
        if self._pump_running or self._closing:
            return
        self._pump_running = True
        self._pump_results()

    def _show_load_error(self, message):
        self.image_canvas.itemconfig(self.image_id, image=None)
        self.current_image = None
        self.original_image = None
        self._displayed_path = None
        self._displayed_img = None
        self._displayed_orig_size = None
        if hasattr(self, 'drag_hint'):
            self.drag_hint.config(text=f"加载失败：{message}")
            self.drag_hint.place(relx=0.5, rely=0.5, anchor=tk.CENTER)

    def _pump_results(self):
        """主线程轮询后台结果：只显示最新一次请求，过期结果丢弃（但已进缓存）"""
        if self._closing:
            self._pump_running = False
            return

        keep = []
        for req in self._pending_requests:
            future = req['future']
            if not future.done():
                keep.append(req)
                continue
            try:
                result = future.result()
            except Exception as e:
                result = {'img': None, 'orig_size': None, 'error': str(e)}

            if req['token'] != self._request_token:
                continue

            if result is None:
                # 极少数：被提升的预取任务刚好被窗口检查跳过，延后重新请求一次
                if (self.image_files and req['index'] < len(self.image_files)
                        and self.image_files[req['index']] == req['filename']):
                    self.parent.after(0, lambda i=req['index']: self.show_image(i))
                continue

            if result.get('error'):
                self._show_load_error(result['error'])
                continue

            self._display_image(result['img'], result['orig_size'],
                                req['index'], req['token'], req['path'])

        self._pending_requests = keep
        if keep:
            self.parent.after(PREVIEW_POLL_MS, self._pump_results)
        else:
            self._pump_running = False

    def show_image(self, index):
        """显示指定索引的图片（缓存命中立即显示，未命中后台加载，过期结果自动丢弃）"""
        if not self.image_files or index < 0 or index >= len(self.image_files):
            return

        self.current_index = index
        self._warmup_anchor = index
        self._request_token += 1
        token = self._request_token

        folder = self.folder_path.get()
        filename = self.image_files[index]
        folder_key = os.path.normcase(os.path.abspath(folder))
        box = self._get_canvas_box()
        self._canvas_box = box
        key = self._make_cache_key(folder_key, filename, box)
        path = os.path.join(folder, filename)

        # 立即更新列表选中状态
        if self.listbox is not None:
            self.listbox.selection_clear(0, tk.END)
            self.listbox.selection_set(index)
            self.listbox.activate(index)
            self.listbox.see(index)
        self.update_listbox_colors()

        # 取消还没开始执行的旧请求，运行中的旧任务靠 token 丢弃结果
        self._cancel_pending_requests()

        # 不等当前图片解码完，先把预取窗口登记好（快速连续切换时这一点很关键）
        self._set_prefetch_window(folder, folder_key, index, box)

        entry = self._cache_get(key)
        if entry is not None:
            self._display_image(entry['img'], entry['orig_size'], index, token, path)
            self._ensure_warmup(folder, folder_key, box)
            return

        record = None
        with self._cache_lock:
            record = self._inflight.get(key)
            if record is not None and record['future'].cancel():
                # 还在排队的预取任务：取消后改为紧急加载
                del self._inflight[key]
                if not record.get('urgent'):
                    self._prefetch_pending = max(0, self._prefetch_pending - 1)
                record = None
            if record is not None:
                record['promoted'] = True

        if record is not None:
            future = record['future']
            if future.done():
                # 极小概率：预取任务刚被跳过，重新走紧急加载
                entry = self._cache_get(key)
                if entry is not None:
                    self._display_image(entry['img'], entry['orig_size'], index, token, path)
                    self._ensure_warmup(folder, folder_key, box)
                    return
            else:
                self._pending_requests.append({
                    'token': token, 'index': index, 'filename': filename,
                    'key': key, 'path': path, 'future': future, 'record': record,
                })
                self._ensure_warmup(folder, folder_key, box)
                self._start_pump()
                return

        record = {'future': None, 'urgent': True, 'promoted': True}
        folder_gen, box_gen = self._folder_gen, self._box_gen
        with self._cache_lock:
            self._inflight[key] = record
        future = self._urgent_executor.submit(
            self._load_task, folder, filename, box,
            folder_gen, box_gen, key, record, True)
        record['future'] = future
        self._pending_requests.append({
            'token': token, 'index': index, 'filename': filename,
            'key': key, 'path': path, 'future': future, 'record': record,
        })
        self._ensure_warmup(folder, folder_key, box)
        self._start_pump()

    def _display_image(self, img, orig_size, index, token, path):
        """在主线程中显示已加载好的图片"""
        if token != self._request_token or self._closing:
            return

        self.current_index = index
        self.original_image = img
        self._displayed_path = path
        self._displayed_img = img
        self._displayed_orig_size = orig_size
        self.zoom_level = 1.0
        self.drag_offset_x = 0
        self.drag_offset_y = 0

        canvas_width = max(self.image_canvas.winfo_width(), PREVIEW_MIN_CANVAS_W)
        x_pos = 0 if self.image_align == tk.W else canvas_width
        self.image_canvas.coords(self.image_id, (x_pos, 0))

        # 缩略图已在后台线程做过 prepare_for_tk，这里不再重复处理
        self.current_image = ImageTk.PhotoImage(img)
        self.image_canvas.itemconfig(self.image_id, image=self.current_image)

        if hasattr(self, 'drag_hint'):
            self.drag_hint.place_forget()

        self.update_status_with_resolution(orig_size[0], orig_size[1])
        if self.listbox is not None:
            self.listbox.selection_clear(0, tk.END)
            self.listbox.selection_set(index)
            self.listbox.activate(index)
            self.listbox.see(index)
        self.update_listbox_colors()

        if self.main_window and hasattr(self.main_window, 'enable_export_button'):
            self.main_window.enable_export_button()

        self._notify_pair_changed()

    def get_displayed_info(self):
        """返回屏幕上当前图片的路径 / 缩略图 / 原始尺寸（对比模式复用）"""
        if self._displayed_img is None:
            return None
        return {
            'path': self._displayed_path,
            'img': self._displayed_img,
            'orig_size': self._displayed_orig_size,
        }

    def _notify_pair_changed(self):
        if self.main_window and hasattr(self.main_window, '_on_pair_changed'):
            self.main_window._on_pair_changed()

    def _on_canvas_configure(self, event=None):
        """画布尺寸变化后防抖，避免拖动窗口时反复重新解码"""
        if self._configure_job is not None:
            try:
                self.parent.after_cancel(self._configure_job)
            except tk.TclError:
                pass
        self._configure_job = self.parent.after(
            PREVIEW_RESIZE_DEBOUNCE_MS, self._apply_canvas_resize)

    def _apply_canvas_resize(self):
        self._configure_job = None
        if self._closing or not self.image_files:
            return
        box = self._get_canvas_box()
        old = self._canvas_box
        if (old is not None
                and abs(box[0] - old[0]) < PREVIEW_RESIZE_MIN_DELTA
                and abs(box[1] - old[1]) < PREVIEW_RESIZE_MIN_DELTA):
            return

        # 旧尺寸的缩略图不可再用：清缓存并让在途任务失效
        self._box_gen += 1
        self._request_token += 1
        self._canvas_box = box
        self._cache_clear()
        self._warmup_key = None
        self._cancel_pending_requests()

        # 用户手动缩放 / 拖拽过就不打断，等下一次切换图片时按新尺寸加载
        if self.zoom_level != 1.0 or self.drag_offset_x or self.drag_offset_y:
            return
        self.show_image(self.current_index)

    def on_mouse_wheel(self, event):
        """处理鼠标滚轮缩放"""
        if self.original_image is None:
            return

        # Windows/Mac: event.delta, Linux: event.num (4=上滚，5=下滚)
        if hasattr(event, 'delta'):  # Windows/Mac
            delta = event.delta
        elif hasattr(event, 'num'):  # Linux
            delta = 120 if event.num == 4 else -120
        else:
            return

        # 计算新的缩放级别
        zoom_factor = 1.1 if delta > 0 else 0.9
        new_zoom = self.zoom_level * zoom_factor

        # 限制缩放范围
        if new_zoom < self.min_zoom or new_zoom > self.max_zoom:
            return

        # 鼠标在 Canvas 中的位置
        mouse_x = event.x
        mouse_y = event.y

        old_zoom = self.zoom_level
        self.zoom_level = new_zoom

        # 应用缩放
        new_width = int(self.original_image.width * self.zoom_level)
        new_height = int(self.original_image.height * self.zoom_level)

        img_resized = self.original_image.resize((new_width, new_height), Image.LANCZOS)
        self.current_image = ImageTk.PhotoImage(prepare_for_tk(img_resized))
        self.image_canvas.itemconfig(self.image_id, image=self.current_image)

        # 获取图片在 Canvas 上的锚点基准位置
        canvas_width = max(self.image_canvas.winfo_width(), 400)
        canvas_height = max(self.image_canvas.winfo_height(), IMAGE_AREA_HEIGHT)

        # 锚点基准坐标（不应用偏移时的位置）
        if self.image_align == tk.W:
            base_x = 0
        else:
            base_x = canvas_width
        base_y = 0

        # 缩放前鼠标相对于图片上对应点的偏移
        old_width = self.original_image.width * old_zoom
        old_img_x_at_mouse = mouse_x - (base_x + self.drag_offset_x)
        # 缩放后该点应处于图片上的新位置
        new_img_x_at_mouse = old_img_x_at_mouse * (new_zoom / old_zoom)
        new_x = mouse_x - new_img_x_at_mouse

        old_height = self.original_image.height * old_zoom
        old_img_y_at_mouse = mouse_y - (base_y + self.drag_offset_y)
        new_img_y_at_mouse = old_img_y_at_mouse * (new_zoom / old_zoom)
        new_y = mouse_y - new_img_y_at_mouse

        self.image_canvas.coords(self.image_id, (new_x, new_y))

        # 更新拖拽偏移量以保持一致性
        self.drag_offset_x = new_x - base_x
        self.drag_offset_y = new_y - base_y

        # 更新状态显示缩放级别
        zoom_percent = int(self.zoom_level * 100)
        self.status_label.config(text=f"{zoom_percent}%")

    def clear_preview(self):
        """清除预览"""
        self._request_token += 1
        self.image_canvas.itemconfig(self.image_id, image=None)
        self.current_image = None
        self.original_image = None
        self._displayed_path = None
        self._displayed_img = None
        self._displayed_orig_size = None

        # 显示提示标签
        if hasattr(self, 'drag_hint'):
            self.drag_hint.config(text="暂无图片")
            self.drag_hint.place(relx=0.5, rely=0.5, anchor=tk.CENTER)

    def prev_image(self):
        """上一个图片"""
        if self.current_index > 0:
            self.current_index -= 1
            self.show_image(self.current_index)

    def next_image(self):
        """下一个图片"""
        if self.current_index < len(self.image_files) - 1:
            self.current_index += 1
            self.show_image(self.current_index)

    def delete_image(self):
        """删除当前选中的图片"""
        if not self.image_files or self.current_index >= len(self.image_files):
            messagebox.showwarning("警告", "没有可删除的图片")
            return

        folder = self.folder_path.get()
        image_name = self.image_files[self.current_index]
        image_path = os.path.join(folder, image_name)

        if messagebox.askyesno("确认", f"确定要删除 {image_name} 吗？"):
            try:
                os.remove(image_path)
                # 删除对应标注 txt（与同步删除保持一致的规则）
                if self.main_window and hasattr(self.main_window, '_delete_related_txt'):
                    self.main_window._delete_related_txt(image_path)
                self.image_files.pop(self.current_index)
                if self.listbox is not None:
                    self.listbox.delete(self.current_index)

                # 删除后缓存 / 在途任务失效，预热重新开始
                self._folder_gen += 1
                self._purge_cached_name(image_name)
                self._warmup_key = None
                self._row_colors = {}

                if self.current_index >= len(self.image_files):
                    self.current_index = max(0, len(self.image_files) - 1)

                # 刷新列表序号
                self.refresh_listbox_display()

                if self.image_files:
                    self.show_image(self.current_index)
                else:
                    self.clear_preview()

                self.update_status()
            except Exception as e:
                messagebox.showerror("错误", f"删除失败：{str(e)}")

    def get_current_image_path(self):
        """获取当前图片路径"""
        if not self.image_files or self.current_index >= len(self.image_files):
            return None
        folder = self.folder_path.get()
        return os.path.join(folder, self.image_files[self.current_index])

    def update_status(self):
        """更新状态显示"""
        if self.image_files:
            self.status_label.config(text=f"当前：{self.current_index + 1}/{len(self.image_files)}",
                                     fg="blue" if not self.dark_mode else "#4da6ff")
        else:
            self.status_label.config(text="无图片",
                                     fg="blue" if not self.dark_mode else "#4da6ff")

    def update_status_with_resolution(self, width, height):
        """更新状态显示，包含分辨率信息"""
        if self.image_files:
            self.status_label.config(text=f"当前：{self.current_index + 1}/{len(self.image_files)} | 分辨率：{width}x{height}",
                                     fg="blue" if not self.dark_mode else "#4da6ff")
        else:
            self.status_label.config(text=f"无图片 | 分辨率：{width}x{height}",
                                     fg="blue" if not self.dark_mode else "#4da6ff")

    def _row_state(self, image_name):
        """行状态：手动标记优先于已导出"""
        if image_name in self.marked_images:
            return 'marked'
        if image_name in self.paired_images:
            return 'paired'
        return None

    def _row_colors_tuple(self, state):
        if state == 'marked':
            return MARKED_BG, MARKED_FG
        if state == 'paired':
            return '#2d7a3e', 'white'
        return (DARK_ENTRY_BG if self.dark_mode else None,
                DARK_FG if self.dark_mode else None)

    def _paint_row(self, index, state):
        bg, fg = self._row_colors_tuple(state)
        self.listbox.itemconfig(index, bg=bg, fg=fg)

    def _apply_row_color(self, image_name):
        """只重绘一个文件对应的行（状态未变时直接跳过）"""
        if self.listbox is None:
            return
        state = self._row_state(image_name)
        if self._row_colors.get(image_name) == state:
            return
        try:
            index = self.image_files.index(image_name)
        except ValueError:
            return
        self._paint_row(index, state)
        self._row_colors[image_name] = state

    def mark_as_paired(self, image_name):
        """标记图片为已导出（只重绘这一行；已被手动标记的行保持橙色）"""
        self.paired_images.add(image_name)
        self._apply_row_color(image_name)

    def set_marked_images(self, names):
        """设置当前文件夹中被手动标记的文件名集合（由主窗口调用）"""
        names = set(names)
        if names == self.marked_images:
            return
        self.marked_images = names
        self.update_listbox_colors()

    def update_listbox_colors(self):
        """更新列表项颜色：橙色=手动标记，绿色=已导出（只改动状态变化的行）"""
        if self.listbox is None:
            return
        index_map = None
        for image_name in self.image_files:
            state = self._row_state(image_name)
            if self._row_colors.get(image_name) == state:
                continue
            if index_map is None:
                index_map = {n: i for i, n in enumerate(self.image_files)}
            index = index_map.get(image_name)
            if index is not None:
                self._paint_row(index, state)
            self._row_colors[image_name] = state
        # 清理已经不在列表中的旧记录
        current = set(self.image_files)
        if any(name not in current for name in self._row_colors):
            self._row_colors = {n: s for n, s in self._row_colors.items()
                                if n in current}

    def notify_files_changed(self, deleted_name=None):
        """外部直接改动 image_files / listbox 后调用：失效缓存并重启预热"""
        # 先推进代数，确保在途任务不会把旧结果写回缓存
        self._folder_gen += 1
        if deleted_name:
            self._purge_cached_name(deleted_name)
        self._warmup_key = None
        self._row_colors = {}
        self.update_listbox_colors()

    def shutdown(self):
        """关闭面板：取消排队任务，避免预热拖慢程序退出"""
        self._closing = True
        self._folder_gen += 1
        self._box_gen += 1
        try:
            self._urgent_executor.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
        try:
            self._prefetch_executor.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass

    def get_filename_from_listbox(self, index):
        """从列表框中获取文件名（去除序号前缀）"""
        if index < 0 or index >= self.listbox.size():
            return None
        text = self.listbox.get(index)
        # 从格式 "1. filename.jpg" 中提取文件名
        if '. ' in text:
            return text.split('. ', 1)[1]
        return text

    def refresh_listbox_display(self):
        """刷新列表框显示（保留配对状态和序号）"""
        # 保存当前配对状态
        paired_set = self.paired_images.copy()

        # 重新填充列表框（带序号）
        if self.listbox is not None:
            self.listbox.delete(0, tk.END)
            for i, img in enumerate(self.image_files):
                self.listbox.insert(tk.END, f"{i + 1}. {img}")

        # 恢复配对颜色（列表控件重建后，之前的着色记录作废）
        self.paired_images = paired_set
        self._row_colors = {}
        self.update_listbox_colors()
