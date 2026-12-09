#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
双面板图片配对工具 - GUI 主界面
"""

import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import os
import re
import threading
from collections import OrderedDict
from pathlib import Path
import shutil
import random
from concurrent.futures import ThreadPoolExecutor, as_completed
from PIL import Image, ImageTk, ImageDraw

from config import (
    DARK_BG, DARK_FG, DARK_ENTRY_BG, DARK_BUTTON_BG, DARK_BUTTON_FG,
    DARK_CONTAINER_BG, DARK_HIGHLIGHT, DEFAULT_WINDOW_WIDTH, DEFAULT_WINDOW_HEIGHT,
    IMAGE_EXTENSIONS, COMPARE_CACHE_BUDGET, COMPARE_WORKERS,
    COMPARE_RESIZE_DEBOUNCE_MS, COMPARE_POLL_MS, COMPARE_MIN_CANVAS
)
from panel import ImagePanel
from utils import fill_image_with_background, crop_to_square, crop_to_region, generate_renamed_filename, get_image_files, stitch_pair_preview, prepare_for_tk


def _batch_shuffle_default():
    """读取动漫转写实最近一次运行的乱序设置，作为读图顺序的默认值。"""
    try:
        import json
        state = (Path(__file__).resolve().parents[2]
                 / "comfyui" / "batch_anime2real_state.json")
        return bool(json.loads(state.read_text("utf-8")).get("shuffle_order"))
    except Exception:
        return False


class ImagePairToolGUI:
    """图片配对工具 GUI 界面"""

    def __init__(self, root):
        self.root = root
        self.root.title("双面板图片配对工具 - 深色模式")
        self.root.geometry(f"{DEFAULT_WINDOW_WIDTH}x{DEFAULT_WINDOW_HEIGHT}")

        # 设置深色模式
        self.dark_mode = True
        self.setup_dark_mode()

        self.export_folder = tk.StringVar()
        self.export_disabled = False
        self.ask_export_options = tk.BooleanVar(value=False)  # 默认不勾选，导出时不询问处理选项
        self.preview_var = tk.BooleanVar(value=False)  # 导出时生成配对预览拼接图
        self.only_marked_var = tk.BooleanVar(value=False)  # 批量导出时只导出被手动标记的配对
        self.pair_format_var = tk.BooleanVar(value=False)  # 导出为 start/end 格式：N_start / N_end 直接存入输出文件夹（不勾选则导出 control/target）
        self.crop_var = tk.BooleanVar(value=False)  # 使用手动裁剪区域
        # 读图顺序：默认跟随动漫转写实最近一次的乱序设置
        self.shuffle_read_var = tk.BooleanVar(value=_batch_shuffle_default())
        self._crop_region = None  # 相对比例 (x0, y0, x1, y1)，0~1
        self._crop_ratio = None   # 锁定的宽高比 (w, h)，用于精确对齐裁剪像素

        # 进度条变量
        self.progress_var = tk.DoubleVar()

        self.create_widgets()

        # 绑定键盘快捷键
        self.bind_keyboard_shortcuts()

        # 模态对话框状态（打开时屏蔽全局快捷键，防止误删）
        self._dialog_open = False

        # 全屏模式状态
        self.is_fullscreen = False

        # 手动标记的配对：{(左文件夹, 左文件名, 右文件夹, 右文件名)}
        self.marked_pairs = set()

        # 对比模式状态
        self.compare_mode = False
        self._compare_img_left = None
        self._compare_img_right = None
        self._compare_disp_w = 0
        self._compare_disp_h = 0
        self._compare_divider = 0
        self._compare_photo = None
        self._compare_dragging = False

        # 对比模式异步渲染：先用面板缩略图立即占位，高分辨率图在后台生成
        self._compare_executor = ThreadPoolExecutor(
            max_workers=COMPARE_WORKERS, thread_name_prefix="compare")
        self._compare_lock = threading.Lock()
        self._compare_cache = OrderedDict()  # (path, mtime, size, w, h) -> (img, bytes)
        self._compare_cache_bytes = 0
        self._compare_pending = []           # 待完成的高清渲染请求
        self._compare_pump_job = None
        self._compare_seq = 0
        self._compare_render_key = None
        self._compare_shown_key = None    # 当前画布上显示的图片对
        self._compare_resize_job = None
        self._compare_refresh_job = None
        self._compare_last_canvas = (0, 0)

        # 关闭窗口时取消后台任务，避免预热拖慢退出
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    def setup_dark_mode(self):
        """设置深色模式"""
        if self.dark_mode:
            self.root.config(bg=DARK_BG)
            style = ttk.Style()
            style.theme_use('clam')
            style.configure('TFrame', background=DARK_BG)
            style.configure('TLabel', background=DARK_BG, foreground=DARK_FG)
            style.configure('TButton', background=DARK_BUTTON_BG, foreground=DARK_BUTTON_FG)

    def create_widgets(self):
        """创建界面组件"""
        # 顶部工具栏
        self.toolbar = tk.Frame(self.root, pady=10, bg=DARK_BG if self.dark_mode else None)
        self.toolbar.pack(fill=tk.X, padx=10)
        toolbar = self.toolbar

        tk.Label(toolbar, text="导出文件夹:", width=12,
                 bg=DARK_BG if self.dark_mode else None,
                 fg=DARK_FG if self.dark_mode else None).pack(side=tk.LEFT)
        tk.Entry(toolbar, textvariable=self.export_folder, width=40,
                 bg=DARK_ENTRY_BG if self.dark_mode else None,
                 fg=DARK_FG if self.dark_mode else None).pack(side=tk.LEFT, padx=5)
        tk.Button(toolbar, text="浏览", command=self.select_export_folder, width=8,
                  bg=DARK_BUTTON_BG if self.dark_mode else None,
                  fg=DARK_BUTTON_FG if self.dark_mode else None).pack(side=tk.LEFT)

        # 左图覆盖右图按钮
        tk.Button(toolbar, text="左图覆盖右图", command=self.copy_left_to_right, width=15,
                  bg="#d98e04" if self.dark_mode else "#d98e04",
                  fg="white").pack(side=tk.RIGHT, padx=5)

        # 一键自动配对按钮
        tk.Button(toolbar, text="一键自动配对", command=self.auto_pair_all, width=15,
                  bg="#0078d4" if self.dark_mode else "#0078d4",
                  fg="white").pack(side=tk.RIGHT, padx=5)

        # 导出按钮
        self.export_button = tk.Button(toolbar, text="导出配对", command=self.export_pairs,
                                       width=15, bg="#2d7a3e" if self.dark_mode else "#4CAF50",
                                       fg="white")
        self.export_button.pack(side=tk.RIGHT, padx=10)

        # 导出格式勾选框：勾选后平铺导出为 N_start / N_end，不勾选则导出到 control / target
        self.pair_format_checkbutton = tk.Checkbutton(
            toolbar,
            text="导出为 start/end 格式",
            variable=self.pair_format_var,
            bg=DARK_BG if self.dark_mode else None,
            fg=DARK_FG if self.dark_mode else None,
            activebackground=DARK_BG if self.dark_mode else None,
            activeforeground=DARK_FG if self.dark_mode else None,
            selectcolor=DARK_HIGHLIGHT
        )
        self.pair_format_checkbutton.pack(side=tk.RIGHT, padx=10)

        # 导出时询问选项勾选框
        self.ask_options_checkbutton = tk.Checkbutton(
            toolbar,
            text="导出时询问处理选项",
            variable=self.ask_export_options,
            bg=DARK_BG if self.dark_mode else None,
            fg=DARK_FG if self.dark_mode else None,
            activebackground=DARK_BG if self.dark_mode else None,
            activeforeground=DARK_FG if self.dark_mode else None,
            selectcolor=DARK_HIGHLIGHT  # 勾选时的背景色
        )
        self.ask_options_checkbutton.pack(side=tk.RIGHT, padx=10)

        # 导出配对预览勾选框
        self.preview_checkbutton = tk.Checkbutton(
            toolbar,
            text="生成配对预览图",
            variable=self.preview_var,
            bg=DARK_BG if self.dark_mode else None,
            fg=DARK_FG if self.dark_mode else None,
            activebackground=DARK_BG if self.dark_mode else None,
            activeforeground=DARK_FG if self.dark_mode else None,
            selectcolor=DARK_HIGHLIGHT
        )
        self.preview_checkbutton.pack(side=tk.RIGHT, padx=10)

        # 对比模式切换按钮
        self.compare_btn = tk.Button(toolbar, text="对比模式", command=self.toggle_compare_mode, width=10,
                                      bg=DARK_BUTTON_BG if self.dark_mode else None,
                                      fg=DARK_BUTTON_FG if self.dark_mode else None)
        self.compare_btn.pack(side=tk.RIGHT, padx=5)

        # 主体区域
        main_frame = tk.Frame(self.root, bg=DARK_BG if self.dark_mode else None)
        main_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)
        self.main_frame = main_frame

        # ========== 左列：文件列表（上下放置）==========
        self.list_column_frame = tk.Frame(main_frame, bg=DARK_BG if self.dark_mode else None, width=250)
        self.list_column_frame.pack(side=tk.LEFT, fill=tk.BOTH, padx=(0, 5))
        self.list_column_frame.pack_propagate(False)  # 固定宽度
        list_column_frame = self.list_column_frame

        # 读图顺序：与动漫转写实相同的固定乱序（按文件名哈希）
        shuffle_row = tk.Frame(list_column_frame,
                               bg=DARK_BG if self.dark_mode else None)
        shuffle_row.pack(fill=tk.X, pady=(0, 5))
        tk.Checkbutton(
            shuffle_row,
            text="乱序读取（与转写实一致）",
            variable=self.shuffle_read_var,
            command=self.on_shuffle_read_changed,
            bg=DARK_BG if self.dark_mode else None,
            fg=DARK_FG if self.dark_mode else None,
            activebackground=DARK_BG if self.dark_mode else None,
            activeforeground=DARK_FG if self.dark_mode else None,
            selectcolor=DARK_HIGHLIGHT,
            anchor="w",
        ).pack(fill=tk.X)

        # 左侧面板列表框（上半部分）
        left_list_frame = tk.LabelFrame(list_column_frame, text="左侧面板列表",
                                        padx=5, pady=5,
                                        bg=DARK_BG if self.dark_mode else None,
                                        fg=DARK_FG if self.dark_mode else None)
        left_list_frame.pack(fill=tk.BOTH, expand=True, pady=(0, 5))

        # 右侧面板列表框（下半部分）
        right_list_frame = tk.LabelFrame(list_column_frame, text="右侧面板列表",
                                         padx=5, pady=5,
                                         bg=DARK_BG if self.dark_mode else None,
                                         fg=DARK_FG if self.dark_mode else None)
        right_list_frame.pack(fill=tk.BOTH, expand=True)

        # ========== 中列：左侧图片预览 ==========
        self.left_preview_frame = tk.Frame(main_frame, bg=DARK_BG if self.dark_mode else None, width=400)
        self.left_preview_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 1))
        self.left_preview_frame.pack_propagate(False)  # 固定宽度，防止子组件影响
        left_preview_frame = self.left_preview_frame

        # ========== 右列：右侧图片预览 ==========
        self.right_preview_frame = tk.Frame(main_frame, bg=DARK_BG if self.dark_mode else None, width=400)
        self.right_preview_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(1, 5))
        self.right_preview_frame.pack_propagate(False)  # 固定宽度，防止子组件影响
        right_preview_frame = self.right_preview_frame

        # 创建左侧面板（不带列表框，图片靠右对齐）
        self.left_panel = ImagePanel(left_preview_frame, "左侧面板 (control)",
                                     self, dark_mode=self.dark_mode, with_listbox=False,
                                     image_align=tk.E)
        # 在左列创建左侧列表框
        self.left_panel.create_listbox(left_list_frame, height=15)

        # 创建右侧面板（不带列表框，图片靠左对齐）
        self.right_panel = ImagePanel(right_preview_frame, "右侧面板 (target)",
                                      self, dark_mode=self.dark_mode, with_listbox=False,
                                      image_align=tk.W)
        # 在左列创建右侧列表框
        self.right_panel.create_listbox(right_list_frame, height=15)

        # ========== 最右列：同步操作按钮 ==========
        self.sync_column_frame = tk.Frame(main_frame, bg=DARK_BG if self.dark_mode else None, width=90)
        self.sync_column_frame.pack(side=tk.LEFT, fill=tk.Y)
        sync_column_frame = self.sync_column_frame

        self.sync_column_frame.columnconfigure(0, weight=1)
        self.sync_column_frame.rowconfigure(0, weight=1)
        self.sync_column_frame.rowconfigure(1, weight=1)
        self.sync_column_frame.rowconfigure(2, weight=1)

        tk.Button(self.sync_column_frame, text="同步上一张", command=self.sync_prev_image,
                  bg=DARK_BUTTON_BG if self.dark_mode else None,
                  fg=DARK_BUTTON_FG if self.dark_mode else None) \
            .grid(row=0, column=0, sticky="nsew", padx=8, pady=(20, 8))

        tk.Button(self.sync_column_frame, text="同步下一张", command=self.sync_next_image,
                  bg=DARK_BUTTON_BG if self.dark_mode else None,
                  fg=DARK_BUTTON_FG if self.dark_mode else None) \
            .grid(row=1, column=0, sticky="nsew", padx=8, pady=8)

        tk.Button(self.sync_column_frame, text="同步删除", command=self.sync_delete_images,
                  bg="#d9534f" if self.dark_mode else "#d9534f",
                  fg="white") \
            .grid(row=2, column=0, sticky="nsew", padx=8, pady=(8, 20))

        # ========== 对比模式框架（初始隐藏）==========
        self.compare_frame = tk.Frame(main_frame, bg=DARK_BG if self.dark_mode else None)
        self.compare_canvas = tk.Canvas(self.compare_frame,
                                         bg=DARK_CONTAINER_BG if self.dark_mode else "#f0f0f0",
                                         highlightthickness=0)
        self.compare_canvas.pack(fill=tk.BOTH, expand=True)
        self.compare_canvas.bind('<Motion>', self._on_compare_mouse_move)
        self.compare_canvas.bind('<ButtonPress-1>', self._on_compare_mouse_down)
        self.compare_canvas.bind('<ButtonRelease-1>', self._on_compare_mouse_up)
        self.compare_canvas.bind('<Configure>', self._on_compare_canvas_resize)

        # 绑定主体区域大小变化，让同步列高度始终填充
        main_frame.bind('<Configure>', lambda e: self.sync_column_frame.config(height=e.height))

        # 进度条区域
        self.progress_frame = tk.Frame(self.root, pady=5, bg=DARK_BG if self.dark_mode else None)
        self.progress_frame.pack(fill=tk.X, padx=10)
        progress_frame = self.progress_frame

        self.progress_bar = ttk.Progressbar(progress_frame, variable=self.progress_var,
                                            maximum=100, mode='determinate',
                                            style='dark.Horizontal.TProgressbar' if self.dark_mode else 'Horizontal.TProgressbar')
        self.progress_bar.pack(fill=tk.X)

        # 配置进度条样式
        if self.dark_mode:
            style = ttk.Style()
            style.configure('dark.Horizontal.TProgressbar',
                            background=DARK_HIGHLIGHT,
                            troughcolor=DARK_ENTRY_BG,
                            bordercolor=DARK_BG,
                            lightcolor=DARK_HIGHLIGHT,
                            darkcolor=DARK_HIGHLIGHT)

        # 底部状态栏
        self.status_frame = tk.Frame(self.root, pady=5, bg=DARK_BG if self.dark_mode else None)
        self.status_frame.pack(fill=tk.X, padx=10)
        status_frame = self.status_frame
        self.status_label = tk.Label(status_frame, text="就绪", relief=tk.SUNKEN, anchor=tk.W,
                                     bg=DARK_ENTRY_BG if self.dark_mode else None,
                                     fg=DARK_FG if self.dark_mode else None)
        self.status_label.pack(fill=tk.X)

    def on_shuffle_read_changed(self):
        """切换读图顺序后重排两侧列表（保持各自当前图片）。"""
        left = getattr(self, "left_panel", None)
        right = getattr(self, "right_panel", None)
        if left is not None and left.image_files:
            left.refresh_images(preserve_current=True)
            # 开启乱序时左栏刷新会顺带重排右栏；关闭时需手动补一次
            if (right is not None and right.image_files
                    and not self.shuffle_read_var.get()):
                right.refresh_images(preserve_current=True)
        elif right is not None and right.image_files:
            right.refresh_images(preserve_current=True)

    def bind_keyboard_shortcuts(self):
        """绑定键盘快捷键"""
        # Tab: 全屏切换（override 所有控件类的默认 Tab 焦点切换）
        self._setup_tab_binding()

        # 上下键：当焦点不在图片列表时，上=同步上一张，下=同步下一张
        # 焦点在图片列表时，正常列表导航（单侧切换也会触发另一侧同步）
        self.root.bind_all('<KeyPress-Up>', lambda e: self._on_arrow_key('prev'))
        self.root.bind_all('<KeyPress-Down>', lambda e: self._on_arrow_key('next'))
        self.root.bind_all('<KeyPress-KP_Up>', lambda e: self._on_arrow_key('prev'))
        self.root.bind_all('<KeyPress-KP_Down>', lambda e: self._on_arrow_key('next'))

        # 左右键：标记 / 取消标记当前配对（两种模式下都可用）
        self.root.bind_all('<KeyPress-Left>', lambda e: self._on_left_right_key(-1))
        self.root.bind_all('<KeyPress-Right>', lambda e: self._on_left_right_key(1))
        self.root.bind_all('<KeyPress-KP_Left>', lambda e: self._on_left_right_key(-1))
        self.root.bind_all('<KeyPress-KP_Right>', lambda e: self._on_left_right_key(1))
        # 对比模式下用 Shift+左右键微调中线，避免和标记快捷键冲突
        self.root.bind_all('<Shift-KeyPress-Left>', lambda e: self._on_compare_divider_key(-0.03))
        self.root.bind_all('<Shift-KeyPress-Right>', lambda e: self._on_compare_divider_key(0.03))

        # Backspace: 同步删除（智能确认）
        self.root.bind_all('<KeyPress-BackSpace>', lambda e: self._on_backspace_key())

        # 删除确认对话框引用
        self.delete_confirm_dialog = None
        self.pending_delete = None

    def _on_backspace_key(self):
        """Backspace 入口：对话框打开或正在输入文本时不触发删除"""
        if self._dialog_open:
            return
        if self._is_text_input_focused():
            return  # 焦点在输入框/文本框时，Backspace 只用于编辑文字
        self.sync_delete_images_smart()

    def _is_text_input_focused(self):
        """检查焦点是否在文本输入类控件上"""
        focused = self.root.focus_get()
        if focused is None:
            return False
        return focused.winfo_class() in (
            'Entry', 'TEntry', 'Text', 'Spinbox', 'TSpinbox', 'TCombobox'
        )

    def _on_arrow_key(self, direction):
        """处理上下箭头键：对比模式下始终同步切换，否则列表聚焦时放行"""
        if self._dialog_open:
            return
        if self.compare_mode:
            # 对比模式下始终同步两侧面板
            if direction == 'prev':
                self.sync_prev_image()
            else:
                self.sync_next_image()
            return "break"
        focused = self.root.focus_get()
        if focused is self.left_panel.listbox or focused is self.right_panel.listbox:
            return  # 列表聚焦时交给 Listbox 自己的导航处理
        if direction == 'prev':
            self.sync_prev_image()
        else:
            self.sync_next_image()
        return "break"

    # ── 手动标记当前配对（← 标记 / → 取消） ──

    def _on_left_right_key(self, direction):
        """左右键入口：标记 / 取消标记当前配对"""
        if self._dialog_open:
            return
        if self._is_text_input_focused():
            return  # 焦点在输入框时左右键用于移动光标
        if direction < 0:
            self.mark_current_pair()
        else:
            self.unmark_current_pair()
        return "break"

    @staticmethod
    def _folder_key(folder):
        return os.path.normcase(os.path.abspath(folder)) if folder else ""

    def _current_pair_key(self):
        """当前显示的配对：(左文件夹, 左文件名, 右文件夹, 右文件名)"""
        if not self.left_panel.image_files or not self.right_panel.image_files:
            return None
        left_path = self.left_panel.get_current_image_path()
        right_path = self.right_panel.get_current_image_path()
        if not left_path or not right_path:
            return None
        return (self._folder_key(self.left_panel.folder_path.get()),
                Path(left_path).name,
                self._folder_key(self.right_panel.folder_path.get()),
                Path(right_path).name)

    def _marked_names_for_current_folders(self):
        """当前左右文件夹下已标记的 (左文件名, 右文件名) 集合"""
        left_key = self._folder_key(self.left_panel.folder_path.get())
        right_key = self._folder_key(self.right_panel.folder_path.get())
        return {(l, r) for (fk_l, l, fk_r, r) in self.marked_pairs
                if fk_l == left_key and fk_r == right_key}

    def _refresh_mark_highlights(self):
        """把标记状态同步到两侧列表颜色（按文件夹隔离，换文件夹自动失效）"""
        left_key = self._folder_key(self.left_panel.folder_path.get())
        right_key = self._folder_key(self.right_panel.folder_path.get())
        left_names = {l for (fk_l, l, fk_r, r) in self.marked_pairs if fk_l == left_key}
        right_names = {r for (fk_l, l, fk_r, r) in self.marked_pairs if fk_r == right_key}
        self.left_panel.set_marked_images(left_names)
        self.right_panel.set_marked_images(right_names)

    def mark_current_pair(self):
        """标记当前显示的图片对"""
        key = self._current_pair_key()
        if key is None:
            self.status_label.config(text="两侧都有图片时才能标记配对")
            return
        self.marked_pairs.add(key)
        self._refresh_mark_highlights()
        count = len(self._marked_names_for_current_folders())
        self.status_label.config(
            text=f"✓ 已标记当前配对（当前文件夹共 {count} 对）| ← 标记 / → 取消")

    def unmark_current_pair(self):
        """取消标记当前显示的图片对"""
        key = self._current_pair_key()
        if key is None:
            self.status_label.config(text="两侧都有图片时才能标记配对")
            return
        if key not in self.marked_pairs:
            self.status_label.config(text="当前配对未标记（← 标记 / → 取消）")
            return
        self.marked_pairs.discard(key)
        self._refresh_mark_highlights()
        count = len(self._marked_names_for_current_folders())
        self.status_label.config(
            text=f"✓ 已取消标记当前配对（当前文件夹共 {count} 对）")

    def _on_compare_divider_key(self, delta):
        """对比模式下左右键微调中线"""
        if self._dialog_open:
            return
        if not self.compare_mode or not self._compare_disp_w:
            return
        focused = self.root.focus_get()
        if isinstance(focused, tk.Entry):
            return  # 不在输入框中拦截
        self._compare_divider = max(10, min(self._compare_disp_w - 10,
                                             int(self._compare_divider + self._compare_disp_w * delta)))
        self._render_compare_composite()

    def _setup_tab_binding(self):
        """覆盖 Tab 焦点切换，改为全屏切换"""
        # 用 Tcl 直接设置 break 来阻止默认焦点切换
        self.root.tk.call('bind', 'all', '<Tab>', 'break')

        # 全局绑定 Tab
        self.root.bind_all('<Tab>', lambda e: self.toggle_fullscreen())

        # 给所有已创建的控件绑定 Tab
        for widget in self._all_widgets():
            widget.bind('<Tab>', lambda e: self.toggle_fullscreen() or "break")

    def _all_widgets(self):
        """递归获取所有子控件"""
        widgets = []
        def collect(parent):
            for child in parent.winfo_children():
                widgets.append(child)
                collect(child)
        collect(self.root)
        return widgets

    def toggle_fullscreen(self, event=None):
        """Tab键切换全屏模式：隐藏所有组件只保留两个图片展示区域"""
        if self.compare_mode:
            return "break"  # 对比模式下禁用全屏
        self.is_fullscreen = not self.is_fullscreen

        if self.is_fullscreen:
            # 进入全屏模式
            self.toolbar.pack_forget()
            self.list_column_frame.pack_forget()
            self.sync_column_frame.pack_forget()
            self.progress_frame.pack_forget()
            self.status_frame.pack_forget()

            for panel in [self.left_panel, self.right_panel]:
                panel.folder_frame.pack_forget()

            # 移除并恢复图片面板（放在最后，确保它们占满剩余空间）
            self.left_preview_frame.pack_forget()
            self.right_preview_frame.pack_forget()
            self.left_preview_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True,
                                         padx=5, pady=5)
            self.right_preview_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True,
                                          padx=5, pady=5)

            self.status_label.config(text="全屏模式 (按Tab退出)")
        else:
            # 退出全屏模式
            self.left_preview_frame.pack_forget()
            self.right_preview_frame.pack_forget()

            self.toolbar.pack(fill=tk.X, padx=10)

            main_frame = self.left_preview_frame.master
            self.list_column_frame.pack(side=tk.LEFT, fill=tk.BOTH, padx=(0, 5), in_=main_frame)
            self.list_column_frame.pack_propagate(False)

            self.left_preview_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True,
                                         padx=(0, 1), in_=main_frame)
            self.left_preview_frame.pack_propagate(False)

            self.right_preview_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True,
                                          padx=(1, 5), in_=main_frame)
            self.right_preview_frame.pack_propagate(False)

            self.sync_column_frame.pack(side=tk.LEFT, fill=tk.Y, in_=main_frame)

            self.progress_frame.pack(fill=tk.X, padx=10)
            self.status_frame.pack(fill=tk.X, padx=10)

            for panel in [self.left_panel, self.right_panel]:
                panel.folder_frame.pack(fill=tk.X, pady=5, in_=panel.panel_frame)

            self.status_label.config(text="退出全屏模式")

        return "break"  # 阻止 tkinter 默认的 Tab 焦点切换行为

    def toggle_compare_mode(self):
        """切换对比模式：将左右图重叠显示，中线随鼠标滑动"""
        if self.is_fullscreen:
            self.toggle_fullscreen()
        self.compare_mode = not self.compare_mode

        if self.compare_mode:
            self.left_preview_frame.pack_forget()
            self.right_preview_frame.pack_forget()
            self.compare_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True,
                                     in_=self.main_frame)
            self.compare_btn.config(bg=DARK_HIGHLIGHT if self.dark_mode else "#0078d4", fg="white")
            self.status_label.config(text="对比模式 (中线跟随鼠标，Shift+← → 微调；← 标记 / → 取消)")
            self._schedule_compare_refresh(150)
        else:
            # 退出对比模式：丢弃在途的高清渲染结果
            self._compare_seq += 1
            self._compare_render_key = None
            self._cancel_compare_jobs()
            self.compare_frame.pack_forget()
            self.left_preview_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True,
                                         padx=(0, 1), in_=self.main_frame)
            self.left_preview_frame.pack_propagate(False)
            self.right_preview_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True,
                                          padx=(1, 5), in_=self.main_frame)
            self.right_preview_frame.pack_propagate(False)
            self.compare_btn.config(bg=DARK_BUTTON_BG if self.dark_mode else None,
                                    fg=DARK_BUTTON_FG if self.dark_mode else None)
            self.status_label.config(text="已退出对比模式")

    # ── 对比模式渲染 ──

    # ── 对比模式异步渲染 ──

    def _schedule_compare_refresh(self, delay=10):
        """合并多次刷新请求（左右面板各触发一次），避免重复解码"""
        if not self.compare_mode:
            return
        if self._compare_refresh_job is not None:
            try:
                self.root.after_cancel(self._compare_refresh_job)
            except tk.TclError:
                pass
        self._compare_refresh_job = self.root.after(delay, self._refresh_compare_view)

    def _cancel_compare_jobs(self):
        for attr in ('_compare_refresh_job', '_compare_resize_job'):
            job = getattr(self, attr)
            if job is not None:
                try:
                    self.root.after_cancel(job)
                except tk.TclError:
                    pass
                setattr(self, attr, None)

    @staticmethod
    def _compare_cache_key(path, stat_result, disp_w, disp_h):
        return (path, stat_result.st_mtime_ns, stat_result.st_size, disp_w, disp_h)

    def _compare_cache_get(self, key):
        with self._compare_lock:
            entry = self._compare_cache.get(key)
            if entry is not None:
                self._compare_cache.move_to_end(key)
            return entry

    def _compare_cache_put(self, key, img):
        nbytes = img.width * img.height * 3
        with self._compare_lock:
            old = self._compare_cache.pop(key, None)
            if old is not None:
                self._compare_cache_bytes -= old[1]
            self._compare_cache[key] = (img, nbytes)
            self._compare_cache_bytes += nbytes
            while self._compare_cache_bytes > COMPARE_CACHE_BUDGET and self._compare_cache:
                oldest = next(iter(self._compare_cache))
                _, size = self._compare_cache.pop(oldest)
                self._compare_cache_bytes -= size

    def _refresh_compare_view(self):
        """对比视图入口（主线程，只做轻量工作）：先用面板缩略图占位，高清图后台渲染"""
        self._compare_refresh_job = None
        self._compare_resize_job = None
        if not self.compare_mode:
            return

        left_path = self.left_panel.get_current_image_path()
        right_path = self.right_panel.get_current_image_path()

        if not left_path or not right_path:
            self._clear_compare_view()
            return

        cw = self.compare_canvas.winfo_width()
        ch = self.compare_canvas.winfo_height()
        if cw <= 1 or ch <= 1:
            # 画布还没完成布局，稍后重试
            self._schedule_compare_refresh(COMPARE_RESIZE_DEBOUNCE_MS)
            return
        cw = max(cw, COMPARE_MIN_CANVAS)
        ch = max(ch, COMPARE_MIN_CANVAS)

        try:
            left_stat = os.stat(left_path)
            right_stat = os.stat(right_path)
        except OSError:
            self._clear_compare_view()
            return

        key = (left_path, left_stat.st_mtime_ns, left_stat.st_size,
               right_path, right_stat.st_mtime_ns, right_stat.st_size, cw, ch)

        # 这一对图片已经在渲染 / 已渲染：只补一个占位图（如果面板刚刚才显示好）
        if key == self._compare_render_key:
            if self._compare_shown_key != key:
                self._build_compare_placeholder(left_path, right_path, cw, ch, key)
            return
        for rec in self._compare_pending:
            if rec['key'] == key:
                return

        self._compare_render_key = key
        self._compare_seq += 1
        seq = self._compare_seq

        # 立即用两侧面板已经解码好的缩略图拼一个占位图，保证切换不卡
        self._build_compare_placeholder(left_path, right_path, cw, ch, key)
        if self._compare_shown_key != key:
            # 面板还没切到新图，先清空画布，避免继续显示上一对造成误判
            self.compare_canvas.delete("all")

        # 后台渲染高分辨率版本，完成后替换占位图
        record = {'seq': seq, 'key': key, 'future': None}
        self._compare_pending.append(record)
        record['future'] = self._compare_executor.submit(
            self._compare_render_task, left_path, right_path,
            left_stat, right_stat, cw, ch)
        self._start_compare_pump()

    def _build_compare_placeholder(self, left_path, right_path, cw, ch, key):
        """用面板已解码的缩略图立即拼一个占位图（主线程，几十毫秒内完成）"""
        if self._compare_shown_key == key:
            return True
        left_info = self.left_panel.get_displayed_info()
        right_info = self.right_panel.get_displayed_info()
        if not (left_info and right_info and left_info['path'] == left_path
                and right_info['path'] == right_path):
            return False

        lw, lh = left_info['orig_size']
        rw, rh = right_info['orig_size']
        max_w = max(lw, rw)
        max_h = max(lh, rh)
        scale = min(cw / max_w, ch / max_h, 1.0)
        disp_w = max(1, int(max_w * scale))
        disp_h = max(1, int(max_h * scale))

        self._compare_img_left = left_info['img'].resize(
            (disp_w, disp_h), Image.BILINEAR).convert('RGB')
        self._compare_img_right = right_info['img'].resize(
            (disp_w, disp_h), Image.BILINEAR).convert('RGB')
        self._compare_disp_w = disp_w
        self._compare_disp_h = disp_h
        self._compare_divider = disp_w // 2
        self._compare_shown_key = key
        self._render_compare_composite()
        return True

    def _clear_compare_view(self):
        self._compare_seq += 1
        self._compare_render_key = None
        self._compare_shown_key = None
        self._compare_img_left = None
        self._compare_img_right = None
        self._compare_disp_w = 0
        self._compare_disp_h = 0
        self.compare_canvas.delete("all")

    def _render_compare_side(self, path, stat_result, disp_w, disp_h):
        """后台线程：生成单侧对比图（不碰 Tk）"""
        key = self._compare_cache_key(path, stat_result, disp_w, disp_h)
        entry = self._compare_cache_get(key)
        if entry is not None:
            return entry[0]
        with Image.open(path) as im:
            if getattr(im, 'format', None) == 'JPEG':
                try:
                    im.draft('RGB', (disp_w, disp_h))
                except Exception:
                    pass
            img = im.convert('RGB')
            gap = 2.0 if max(disp_w / img.width, disp_h / img.height) < 1.0 else None
            img = img.resize((disp_w, disp_h), Image.LANCZOS, reducing_gap=gap)
            img = img.copy()
        self._compare_cache_put(key, img)
        return img

    def _compare_render_task(self, left_path, right_path, left_stat, right_stat, cw, ch):
        """后台线程：按原尺寸计算显示尺寸并渲染两侧高清图"""
        try:
            with Image.open(left_path) as im:
                lw, lh = im.size
            with Image.open(right_path) as im:
                rw, rh = im.size
            max_w = max(lw, rw)
            max_h = max(lh, rh)
            scale = min(cw / max_w, ch / max_h, 1.0)
            disp_w = max(1, int(max_w * scale))
            disp_h = max(1, int(max_h * scale))
            left_img = self._render_compare_side(left_path, left_stat, disp_w, disp_h)
            right_img = self._render_compare_side(right_path, right_stat, disp_w, disp_h)
            return {'disp_w': disp_w, 'disp_h': disp_h,
                    'left': left_img, 'right': right_img, 'error': None}
        except Exception as e:
            return {'error': str(e)}

    def _start_compare_pump(self):
        if self._compare_pump_job is None:
            self._compare_pump_job = self.root.after(
                COMPARE_POLL_MS, self._pump_compare_results)

    def _pump_compare_results(self):
        self._compare_pump_job = None
        keep = []
        for rec in self._compare_pending:
            if not rec['future'].done():
                keep.append(rec)
                continue
            try:
                result = rec['future'].result()
            except Exception as e:
                result = {'error': str(e)}
            if rec['seq'] != self._compare_seq or not self.compare_mode:
                continue
            if result.get('error'):
                self.status_label.config(text=f"对比渲染失败：{result['error']}")
                continue
            self._compare_img_left = result['left']
            self._compare_img_right = result['right']
            self._compare_disp_w = result['disp_w']
            self._compare_disp_h = result['disp_h']
            self._compare_shown_key = rec['key']
            self._compare_divider = max(
                10, min(self._compare_disp_w - 10,
                        self._compare_divider or self._compare_disp_w // 2))
            self._render_compare_composite()
        self._compare_pending = keep
        if keep:
            self._compare_pump_job = self.root.after(
                COMPARE_POLL_MS, self._pump_compare_results)

    def _render_compare_composite(self):
        """使用 PIL 拼接左右图并绘制中线和手柄"""
        if self._compare_img_left is None or self._compare_img_right is None:
            return

        x = self._compare_divider
        w = self._compare_disp_w
        h = self._compare_disp_h

        composite = Image.new('RGB', (w, h), (30, 30, 40))

        if x > 0:
            composite.paste(self._compare_img_left.crop((0, 0, min(x, w), h)), (0, 0))
        if x < w:
            composite.paste(self._compare_img_right.crop((max(0, x), 0, w, h)), (max(0, x), 0))

        draw = ImageDraw.Draw(composite)
        draw.line([(x, 0), (x, h)], fill=(233, 69, 96), width=3)

        r = 18
        cy = h // 2
        draw.ellipse([(x - r, cy - r), (x + r, cy + r)],
                     fill=(233, 69, 96), outline=(255, 255, 255), width=3)
        # 左右箭头
        draw.polygon([(x - 8, cy - 5), (x - 8, cy + 5), (x - 12, cy)], fill='white')
        draw.polygon([(x + 8, cy - 5), (x + 8, cy + 5), (x + 12, cy)], fill='white')

        self._compare_photo = ImageTk.PhotoImage(composite)

        cw = self.compare_canvas.winfo_width()
        ch = self.compare_canvas.winfo_height()
        self.compare_canvas.delete("all")
        self.compare_canvas.create_image(cw // 2, ch // 2,
                                          image=self._compare_photo, anchor=tk.CENTER)

    # ── 对比模式鼠标事件 ──

    def _update_divider_from_event(self, event):
        if not self._compare_disp_w:
            return
        cw = self.compare_canvas.winfo_width()
        ox = (cw - self._compare_disp_w) // 2
        x = event.x - ox
        x = max(10, min(self._compare_disp_w - 10, x))
        if x != self._compare_divider:
            self._compare_divider = x
            self._render_compare_composite()

    def _on_compare_mouse_move(self, event):
        if self._compare_dragging:
            self._update_divider_from_event(event)

    def _on_compare_mouse_down(self, event):
        self._compare_dragging = True
        self._update_divider_from_event(event)

    def _on_compare_mouse_up(self, event):
        self._compare_dragging = False

    def _on_compare_canvas_resize(self, event):
        """对比画布尺寸变化：防抖后重新渲染，避免拖动窗口时反复解码"""
        if not self.compare_mode:
            return
        size = (event.width, event.height)
        if size == self._compare_last_canvas:
            return
        self._compare_last_canvas = size
        if self._compare_resize_job is not None:
            try:
                self.root.after_cancel(self._compare_resize_job)
            except tk.TclError:
                pass
        self._compare_resize_job = self.root.after(
            COMPARE_RESIZE_DEBOUNCE_MS, self._refresh_compare_view)

    def _on_pair_changed(self):
        """图片切换后刷新对比视图（合并左右面板的两次通知，异步渲染）"""
        if self.compare_mode:
            self._schedule_compare_refresh(10)

    def on_close(self):
        """关闭窗口：取消后台任务后退出"""
        self._compare_seq += 1
        self._cancel_compare_jobs()
        if self._compare_pump_job is not None:
            try:
                self.root.after_cancel(self._compare_pump_job)
            except tk.TclError:
                pass
            self._compare_pump_job = None
        for panel in (self.left_panel, self.right_panel):
            panel.shutdown()
        try:
            self._compare_executor.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
        self.root.destroy()

    def enable_export_button(self):
        """恢复导出按钮为可点击状态"""
        if self.export_disabled:
            self.export_button.config(state=tk.NORMAL, bg="#2d7a3e" if self.dark_mode else "#4CAF50")
            self.export_disabled = False

    def disable_export_button(self):
        """禁用导出按钮"""
        self.export_button.config(state=tk.DISABLED, bg="#666666")
        self.export_disabled = True

    def select_export_folder(self):
        """选择导出文件夹"""
        folder = filedialog.askdirectory()
        if folder:
            self.export_folder.set(folder)

    def sync_next_image(self):
        """两侧面板同时切换到下一张图片"""
        left_has_next = self.left_panel.current_index < len(self.left_panel.image_files) - 1
        right_has_next = self.right_panel.current_index < len(self.right_panel.image_files) - 1

        if not left_has_next and not right_has_next:
            messagebox.showinfo("提示", "两侧都已到最后一张图片")
            return

        if left_has_next:
            self.left_panel.next_image()
        if right_has_next:
            self.right_panel.next_image()

        left_info = f"左:{self.left_panel.current_index + 1}/{len(self.left_panel.image_files)}" if self.left_panel.image_files else "左：无"
        right_info = f"右:{self.right_panel.current_index + 1}/{len(self.right_panel.image_files)}" if self.right_panel.image_files else "右：无"
        self.status_label.config(text=f"✓ 同步切换完成 | {left_info} | {right_info}")
        self._on_pair_changed()

    def sync_prev_image(self):
        """两侧面板同时切换到上一张图片"""
        left_has_prev = self.left_panel.current_index > 0
        right_has_prev = self.right_panel.current_index > 0

        if not left_has_prev and not right_has_prev:
            messagebox.showinfo("提示", "两侧都已到第一张图片")
            return

        if left_has_prev:
            self.left_panel.prev_image()
        if right_has_prev:
            self.right_panel.prev_image()

        left_info = f"左:{self.left_panel.current_index + 1}/{len(self.left_panel.image_files)}" if self.left_panel.image_files else "左：无"
        right_info = f"右:{self.right_panel.current_index + 1}/{len(self.right_panel.image_files)}" if self.right_panel.image_files else "右：无"
        self.status_label.config(text=f"✓ 同步切换完成 | {left_info} | {right_info}")
        self._on_pair_changed()

    def sync_delete_images(self):
        """同时删除左右两侧选中的图片（带确认）"""
        left_path = self.left_panel.get_current_image_path()
        right_path = self.right_panel.get_current_image_path()

        if not left_path and not right_path:
            messagebox.showwarning("警告", "两侧都没有可删除的图片")
            return

        left_name = Path(left_path).name if left_path else "无"
        right_name = Path(right_path).name if right_path else "无"

        confirm_msg = f"确定要删除以下图片吗？\n\n左侧：{left_name}\n右侧：{right_name}"
        if messagebox.askyesno("确认", confirm_msg):
            self._delete_images_internal(left_path, right_path, left_name, right_name)

    def sync_delete_images_smart(self):
        """智能删除：第一次按 Backspace 弹窗询问，询问时再按 Backspace 相当于点击'是'"""
        # 如果确认对话框正在显示，再次按 Backspace 直接确认删除
        if self.delete_confirm_dialog is not None:
            self._confirm_and_delete()
            return

        # 第一次按 Backspace，显示确认对话框
        left_path = self.left_panel.get_current_image_path()
        right_path = self.right_panel.get_current_image_path()

        if not left_path and not right_path:
            self.status_label.config(text="两侧都没有可删除的图片")
            return

        left_name = Path(left_path).name if left_path else "无"
        right_name = Path(right_path).name if right_path else "无"

        # 保存待删除信息
        self.pending_delete = (left_path, right_path, left_name, right_name)

        # 创建自定义确认对话框（非阻塞）
        self._show_delete_confirm_dialog(left_name, right_name)

    def _show_delete_confirm_dialog(self, left_name, right_name):
        """显示自定义确认对话框"""
        dialog = tk.Toplevel(self.root)
        dialog.title("确认删除")
        dialog.transient(self.root)
        dialog.grab_set()

        # 对话框居中
        dialog_width = 300
        dialog_height = 150
        x = (self.root.winfo_width() - dialog_width) // 2
        y = (self.root.winfo_height() - dialog_height) // 2
        dialog.geometry(f"{dialog_width}x{dialog_height}+{x}+{y}")
        dialog.resizable(False, False)

        # 消息标签
        msg = f"确定要删除以下图片吗？\n\n左侧：{left_name}\n右侧：{right_name}"
        tk.Label(dialog, text=msg, pady=20).pack()

        # 按钮框架
        btn_frame = tk.Frame(dialog)
        btn_frame.pack()

        def on_yes():
            self.delete_confirm_dialog = None
            dialog.destroy()
            if self.pending_delete:
                left_path, right_path, left_name, right_name = self.pending_delete
                self.pending_delete = None
                self._delete_images_internal(left_path, right_path, left_name, right_name)

        def on_no():
            self.delete_confirm_dialog = None
            self.pending_delete = None
            dialog.destroy()

        tk.Button(btn_frame, text="是", command=on_yes, width=10).pack(side=tk.LEFT, padx=10)
        tk.Button(btn_frame, text="否", command=on_no, width=10).pack(side=tk.LEFT, padx=10)

        # 保存对话框引用
        self.delete_confirm_dialog = dialog

        # 为对话框绑定 Backspace 事件
        dialog.bind('<KeyPress-BackSpace>', lambda e: on_yes())

    def _confirm_and_delete(self):
        """确认并执行删除"""
        if self.delete_confirm_dialog:
            self.delete_confirm_dialog.destroy()
            self.delete_confirm_dialog = None
            if self.pending_delete:
                left_path, right_path, left_name, right_name = self.pending_delete
                self.pending_delete = None
                self._delete_images_internal(left_path, right_path, left_name, right_name)

    def sync_delete_images_no_confirm(self):
        """同时删除左右两侧选中的图片（无确认，快捷键使用）"""
        left_path = self.left_panel.get_current_image_path()
        right_path = self.right_panel.get_current_image_path()

        if not left_path and not right_path:
            self.status_label.config(text="两侧都没有可删除的图片")
            return

        left_name = Path(left_path).name if left_path else "无"
        right_name = Path(right_path).name if right_path else "无"

        self._delete_images_internal(left_path, right_path, left_name, right_name)

    def _delete_related_txt(self, image_path):
        """删除图片对应的标注 txt（删图时一并清理，避免残留）

        两种命名约定都处理：
        - 同名 txt：control/target 模式，1.jpg -> 1.txt
        - start/end 共用 txt：N_start.jpg / N_end.jpg 共用同一个 N.txt，
          只有配对的另一张图也已不存在时才删，避免误删还有图的标注
        """
        img_path = Path(image_path)

        # 同名 txt
        same_txt = img_path.with_suffix('.txt')
        if same_txt.exists():
            try:
                os.remove(same_txt)
            except OSError:
                pass

        # start/end 共用标注
        m = re.match(r'^(\d+)_(start|end)$', img_path.stem, re.IGNORECASE)
        if not m:
            return

        num, side = m.group(1), m.group(2).lower()
        other_side = 'end' if side == 'start' else 'start'
        # 配对的另一张图还在，标注保留
        for f in img_path.parent.glob(f"{num}_{other_side}.*"):
            if f.suffix.lower() in IMAGE_EXTENSIONS:
                return

        pair_txt = img_path.parent / f"{num}.txt"
        if pair_txt.exists():
            try:
                os.remove(pair_txt)
            except OSError:
                pass

    def _delete_images_internal(self, left_path, right_path, left_name, right_name):
        """内部删除逻辑"""
        # 删除左侧图片及对应标注.txt 文件
        if left_path and os.path.exists(left_path):
            try:
                os.remove(left_path)
                self._delete_related_txt(left_path)
                self.left_panel.image_files.pop(self.left_panel.current_index)
                self.left_panel.listbox.delete(self.left_panel.current_index)
                self.left_panel.notify_files_changed(left_name)
                if self.left_panel.current_index >= len(self.left_panel.image_files):
                    self.left_panel.current_index = max(0, len(self.left_panel.image_files) - 1)
                if self.left_panel.image_files:
                    self.left_panel.show_image(self.left_panel.current_index)
                else:
                    self.left_panel.clear_preview()
                self.left_panel.update_status()
            except Exception as e:
                messagebox.showerror("错误", f"左侧删除失败：{str(e)}")
                return

        # 删除右侧图片及对应标注.txt 文件
        if right_path and os.path.exists(right_path):
            try:
                os.remove(right_path)
                self._delete_related_txt(right_path)
                self.right_panel.image_files.pop(self.right_panel.current_index)
                self.right_panel.listbox.delete(self.right_panel.current_index)
                self.right_panel.notify_files_changed(right_name)
                if self.right_panel.current_index >= len(self.right_panel.image_files):
                    self.right_panel.current_index = max(0, len(self.right_panel.image_files) - 1)
                if self.right_panel.image_files:
                    self.right_panel.show_image(self.right_panel.current_index)
                else:
                    self.right_panel.clear_preview()
                self.right_panel.update_status()
            except Exception as e:
                messagebox.showerror("错误", f"右侧删除失败：{str(e)}")
                return

        left_info = f"左:{self.left_panel.current_index + 1}/{len(self.left_panel.image_files)}" if self.left_panel.image_files else "左：无"
        right_info = f"右:{self.right_panel.current_index + 1}/{len(self.right_panel.image_files)}" if self.right_panel.image_files else "右：无"
        self.status_label.config(text=f"✓ 同步删除完成 | {left_info} | {right_info}")

        self.enable_export_button()
        self._on_pair_changed()

    def copy_left_to_right(self):
        """将当前左图复制并覆盖右图"""
        left_path = self.left_panel.get_current_image_path()
        right_path = self.right_panel.get_current_image_path()

        if not left_path:
            messagebox.showwarning("警告", "左侧面板没有选中的图片")
            return

        if not right_path:
            messagebox.showwarning("警告", "右侧面板没有选中的图片，无法覆盖")
            return

        left_name = Path(left_path).name
        right_name = Path(right_path).name

        confirm_msg = f"确定要用左图覆盖右图吗？\n\n源文件：{left_name}\n目标文件：{right_name}\n\n注意：右侧原文件将被永久替换！"
        if not messagebox.askyesno("确认", confirm_msg):
            return

        try:
            shutil.copy2(left_path, right_path)

            self.right_panel.refresh_images()

            if right_name in self.right_panel.image_files:
                new_index = self.right_panel.image_files.index(right_name)
                self.right_panel.current_index = new_index
                self.right_panel.show_image(new_index)
                self.right_panel.listbox.selection_clear(0, tk.END)
                self.right_panel.listbox.selection_set(new_index)

            self.status_label.config(text=f"✓ 已用左图 ({left_name}) 覆盖右图 ({right_name})")

            self.enable_export_button()
            self._on_pair_changed()

        except Exception as e:
            messagebox.showerror("错误", f"覆盖失败：{str(e)}")
            self.status_label.config(text="覆盖失败")

    def _show_export_config_dialog(self, show_marked_option=False):
        """弹出导出配置对话框，返回配置字典或 None（用户取消）

        show_marked_option: 批量导出时显示“仅导出已标记配对”选项
        """
        self._dialog_open = True
        dialog = tk.Toplevel(self.root)
        dialog.title("导出配置")
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.resizable(False, False)

        bg = DARK_BG if self.dark_mode else "#f0f0f0"
        fg = DARK_FG if self.dark_mode else "#000000"
        dialog.config(bg=bg)

        size_mode = tk.IntVar(value=1)   # 0=较小值, 1=裁剪, 2=填充, 3=指定分辨率
        rename_mode = tk.IntVar(value=1)  # 0=原名, 1=序号
        shuffle_var = tk.BooleanVar(value=False)
        marked_count = getattr(self, '_pending_marked_count', 0)
        # 没有标记时不要默认勾选，避免一打开就导出 0 对
        marked_only = tk.BooleanVar(value=self.only_marked_var.get() and marked_count > 0)
        portrait_crop = tk.StringVar(value="top")
        landscape_crop = tk.StringVar(value="center")
        rotate_var = tk.BooleanVar(value=False)
        custom_w_var = tk.StringVar(value="")
        custom_h_var = tk.StringVar(value="")

        body = tk.Frame(dialog, bg=bg)
        body.pack(padx=24, pady=16)

        def label(text, bold=False):
            tk.Label(body, text=text, font=("", 10, "bold") if bold else ("", 10),
                     bg=bg, fg=fg, anchor="w").pack(fill=tk.X, pady=(6, 2))

        def radio(text, var, value, **extra):
            tk.Radiobutton(body, text=text, variable=var, value=value,
                          bg=bg, fg=fg, selectcolor=bg, anchor="w",
                          **extra).pack(fill=tk.X, padx=(16, 0), pady=1)

        def checkbox(text, var):
            tk.Checkbutton(body, text=text, variable=var,
                          bg=bg, fg=fg, selectcolor=bg, anchor="w").pack(fill=tk.X, padx=(32, 0), pady=1)

        label("图片尺寸处理", bold=True)
        radio("调整为两者中较小的宽高值", size_mode, 0)
        radio("转为 1:1 正方形（裁剪：横图居中，竖图方向见下方）", size_mode, 1)
        radio("转为 1:1 正方形（白色背景填充，保留完整内容）", size_mode, 2)
        radio("统一调整为指定分辨率（直接缩放，不做裁剪/填充）", size_mode, 3)

        # 裁剪方向区域（竖图 + 横图）—— 仅 1:1 裁剪模式显示
        crop_holder = tk.Frame(body, bg=bg)
        crop_holder.pack(fill=tk.X)

        # 竖图裁剪方向
        portrait_crop_row = tk.Frame(crop_holder, bg=bg)
        tk.Label(portrait_crop_row, text="竖图裁剪方向：", bg=bg, fg=fg).pack(side=tk.LEFT)
        portrait_crop_cb = ttk.Combobox(portrait_crop_row, textvariable=portrait_crop,
                                        values=["上方（top）", "中间（center）", "下方（bottom）"],
                                        state="readonly", width=16)
        portrait_crop_cb.pack(side=tk.LEFT)

        # 横图裁剪方向
        landscape_crop_row = tk.Frame(crop_holder, bg=bg)
        tk.Label(landscape_crop_row, text="横图裁剪方向：", bg=bg, fg=fg).pack(side=tk.LEFT)
        landscape_crop_cb = ttk.Combobox(landscape_crop_row, textvariable=landscape_crop,
                                         values=["左方（left）", "中间（center）", "右方（right）"],
                                         state="readonly", width=16)
        landscape_crop_cb.pack(side=tk.LEFT)

        # 初始隐藏裁剪方向（默认选中 mode 1，所以需要显示）
        portrait_crop_row.pack(fill=tk.X, padx=(32, 0), pady=1)
        landscape_crop_row.pack(fill=tk.X, padx=(32, 0), pady=1)

        def on_mode_change(*_):
            if size_mode.get() == 1:
                portrait_crop_row.pack(fill=tk.X, padx=(32, 0), pady=1)
                landscape_crop_row.pack(fill=tk.X, padx=(32, 0), pady=1)
            else:
                portrait_crop_row.pack_forget()
                landscape_crop_row.pack_forget()

        size_mode.trace_add("write", on_mode_change)

        # 目标分辨率（始终可见，所有模式均可指定最终输出分辨率）
        tk.Label(body, text="", bg=bg).pack()  # 间距
        custom_size_row = tk.Frame(body, bg=bg)
        custom_size_row.pack(fill=tk.X, pady=(4, 0))
        tk.Label(custom_size_row, text="输出分辨率：", bg=bg, fg=fg).pack(side=tk.LEFT)
        tk.Entry(custom_size_row, textvariable=custom_w_var, width=6,
                 bg=DARK_ENTRY_BG if self.dark_mode else "white",
                 fg=fg).pack(side=tk.LEFT)
        tk.Label(custom_size_row, text=" × ", bg=bg, fg=fg).pack(side=tk.LEFT)
        tk.Entry(custom_size_row, textvariable=custom_h_var, width=6,
                 bg=DARK_ENTRY_BG if self.dark_mode else "white",
                 fg=fg).pack(side=tk.LEFT)
        tk.Label(custom_size_row, text="  （留空则使用处理后的原始尺寸）", bg=bg,
                 fg="#888888" if self.dark_mode else "#666666").pack(side=tk.LEFT)

        label("文件命名方式", bold=True)
        text_input = None
        if self.pair_format_var.get():
            tk.Label(body, text="两两配对：1_start.jpg / 1_end.jpg（直接存入输出文件夹）",
                     bg=bg, fg=DARK_HIGHLIGHT if self.dark_mode else "#0078d4",
                     anchor="w").pack(fill=tk.X, padx=(16, 0), pady=1)
            tk.Label(body, text="TXT 内容（留空则不生成 数字.txt）：", bg=bg, fg=fg, anchor="w").pack(fill=tk.X, padx=(16, 0), pady=(4, 0))
            text_input = tk.Text(body, height=3, width=48,
                                 bg=DARK_ENTRY_BG if self.dark_mode else "white", fg=fg)
            text_input.pack(fill=tk.X, padx=(16, 0), pady=(2, 0))
        else:
            radio("保留原始文件名（统一导出为 .png）", rename_mode, 0)
            radio("按序号重命名（pair_001.png, pair_002.png...）", rename_mode, 1)
        checkbox("随机打乱顺序", shuffle_var)

        label("裁剪区域", bold=True)
        crop_row = tk.Frame(body, bg=bg)
        crop_row.pack(fill=tk.X, padx=(16, 0))
        tk.Checkbutton(crop_row, text="使用手动裁剪区域（按相同比例应用到两张图）",
                       variable=self.crop_var, bg=bg, fg=fg, selectcolor=bg, anchor="w").pack(side=tk.LEFT)
        tk.Button(crop_row, text="设置区域", command=self._open_crop_region_editor, width=10).pack(side=tk.RIGHT)

        label("数据增强", bold=True)
        checkbox("每个图片对导出4个旋转版本（0°/90°/180°/270°）", rotate_var)

        if show_marked_option:
            label("导出范围", bold=True)
            marked_check = tk.Checkbutton(
                body,
                text=f"仅导出已手动标记的配对（当前已标记 {marked_count} 对，← 标记 / → 取消）",
                variable=marked_only,
                bg=bg, fg=fg, selectcolor=bg, anchor="w")
            marked_check.pack(fill=tk.X, padx=(16, 0), pady=1)
            if marked_count == 0:
                tk.Label(body, text="提示：先用 ← 标记需要导出的配对",
                         bg=bg, fg="#888888" if self.dark_mode else "#666666",
                         anchor="w").pack(fill=tk.X, padx=(32, 0), pady=(0, 2))

        total_count = self._pending_export_count
        count_label = tk.Label(body, text="",
                               bg=bg, fg=DARK_HIGHLIGHT if self.dark_mode else "#0078d4",
                               font=("", 10, "bold"))
        count_label.pack(pady=(12, 8), anchor="w")

        def update_count(*_):
            count = marked_count if (show_marked_option and marked_only.get()) else total_count
            count_label.config(text=f"将导出 {count} 对图片")

        if show_marked_option:
            marked_only.trace_add("write", update_count)
        update_count()

        btn_frame = tk.Frame(dialog, bg=bg)
        btn_frame.pack(pady=(0, 12))

        result = {"ok": False}

        def on_ok():
            result["ok"] = True
            result["fill_ratio"] = size_mode.get() >= 1
            result["size_mode"] = size_mode.get()
            if size_mode.get() == 1:
                # 竖图裁剪
                if portrait_crop.get().startswith("下方"):
                    result["portrait_crop"] = 'bottom'
                elif portrait_crop.get().startswith("中间"):
                    result["portrait_crop"] = 'center'
                else:
                    result["portrait_crop"] = 'top'
                # 横图裁剪
                if landscape_crop.get().startswith("右方"):
                    result["landscape_crop"] = 'right'
                elif landscape_crop.get().startswith("中间"):
                    result["landscape_crop"] = 'center'
                else:
                    result["landscape_crop"] = 'left'
            else:
                result["portrait_crop"] = None
                result["landscape_crop"] = None
            # 自定义分辨率（始终可指定，留空则不强制缩放）
            cw_str = custom_w_var.get().strip()
            ch_str = custom_h_var.get().strip()
            if cw_str and ch_str:
                try:
                    cw = int(cw_str)
                    ch = int(ch_str)
                    if cw <= 0 or ch <= 0:
                        raise ValueError
                    result["custom_size"] = (cw, ch)
                except ValueError:
                    messagebox.showwarning("输入错误", "请输入有效的正整数分辨率，或留空使用原始尺寸", parent=dialog)
                    return
            else:
                result["custom_size"] = None
            result["enable_rename"] = rename_mode.get() == 1 and not self.pair_format_var.get()
            result["rename_mode"] = 2 if self.pair_format_var.get() else rename_mode.get()
            result["shuffle_order"] = shuffle_var.get() and (result["enable_rename"] or self.pair_format_var.get())
            result["rotate"] = rotate_var.get()
            result["text_content"] = text_input.get("1.0", "end-1c").strip() if text_input else ""
            result["crop_region"] = self._crop_region if self.crop_var.get() else None
            result["crop_ratio"] = self._crop_ratio if self.crop_var.get() else None
            result["only_marked"] = marked_only.get() if show_marked_option else False
            if show_marked_option:
                self.only_marked_var.set(result["only_marked"])
            dialog.destroy()

        def on_cancel():
            dialog.destroy()

        tk.Button(btn_frame, text="确定", command=on_ok, width=10).pack(side=tk.LEFT, padx=10)
        tk.Button(btn_frame, text="取消", command=on_cancel, width=10).pack(side=tk.LEFT, padx=10)

        # 对话框居中显示
        dialog.update_idletasks()
        dw = dialog.winfo_reqwidth()
        dh = dialog.winfo_reqheight()
        rw = self.root.winfo_rootx()
        rh = self.root.winfo_rooty()
        ww = self.root.winfo_width()
        wh = self.root.winfo_height()
        x = rw + (ww - dw) // 2
        y = rh + (wh - dh) // 2
        dialog.geometry(f"+{x}+{y}")

        dialog.wait_window()
        self._dialog_open = False
        return result if result["ok"] else None

    def _open_crop_region_editor(self):
        """弹出裁剪区域编辑器：画布为屏幕一半大小、居中弹出，拖框移动、拖角拉伸，可选比例预设"""
        left_path = self.left_panel.get_current_image_path()
        if not left_path:
            messagebox.showwarning("提示", "请先在左侧面板选中一张图片")
            return

        try:
            img = Image.open(left_path)
        except Exception as e:
            messagebox.showerror("错误", f"无法打开图片：{e}")
            return

        dialog = tk.Toplevel(self.root)
        dialog.title("设置裁剪区域（拖框移动，拖角拉伸）")
        dialog.transient(self.root)
        dialog.grab_set()

        bg = DARK_BG if self.dark_mode else "#f0f0f0"
        fg = DARK_FG if self.dark_mode else "#000000"
        dialog.config(bg=bg)

        # 画布 = 屏幕长宽的一半，图片等比缩放居中放置
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        canvas_w, canvas_h = screen_w // 2, screen_h // 2
        iw, ih = img.size
        scale = min(canvas_w / iw, canvas_h / ih)
        disp_w, disp_h = max(1, int(iw * scale)), max(1, int(ih * scale))
        ox, oy = (canvas_w - disp_w) // 2, (canvas_h - disp_h) // 2

        state = {'mode': None, 'corner': None, 'region': None, 'start': None, 'ratio': None}

        def parse_ratio(s):
            try:
                parts = s.replace('：', ':').split(':')
                w, h = int(parts[0]), int(parts[1])
                if w <= 0 or h <= 0:
                    return None
                return (w, h)
            except (ValueError, IndexError):
                messagebox.showwarning("提示", "比例格式应为 宽:高，如 4:3", parent=dialog)
                return None

        def apply_ratio(r):
            state['ratio'] = r
            if r is None:
                redraw()
                return
            x0, y0, x1, y1 = state['region']
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            cur_w, cur_h = x1 - x0, y1 - y0
            if cur_w / cur_h > r[0] / r[1]:
                new_h = min(cur_h, disp_h)
                new_w = new_h * r[0] / r[1]
            else:
                new_w = min(cur_w, disp_w)
                new_h = new_w * r[1] / r[0]
            nx0 = max(ox, min(ox + disp_w - new_w, cx - new_w / 2))
            ny0 = max(oy, min(oy + disp_h - new_h, cy - new_h / 2))
            state['region'] = [nx0, ny0, nx0 + new_w, ny0 + new_h]
            redraw()

        # 比例预设行
        preset_row = tk.Frame(dialog, bg=bg)
        preset_row.pack(fill=tk.X, padx=10, pady=(8, 0))
        for txt, r in [("1:1", (1, 1)), ("4:3", (4, 3)), ("16:9", (16, 9)),
                       ("3:2", (3, 2)), ("9:16", (9, 16)), ("自由", None)]:
            tk.Button(preset_row, text=txt, width=6, command=lambda r=r: apply_ratio(r)).pack(side=tk.LEFT, padx=2)
        ratio_entry = tk.Entry(preset_row, width=8,
                               bg=DARK_ENTRY_BG if self.dark_mode else "white", fg=fg)
        ratio_entry.insert(0, "1:1")
        ratio_entry.pack(side=tk.LEFT, padx=(8, 2))
        tk.Button(preset_row, text="应用", width=6,
                  command=lambda: apply_ratio(parse_ratio(ratio_entry.get()))).pack(side=tk.LEFT, padx=2)

        canvas = tk.Canvas(dialog, width=canvas_w, height=canvas_h,
                           bg=DARK_CONTAINER_BG if self.dark_mode else "#dddddd")
        canvas.pack(padx=10, pady=10)
        photo = ImageTk.PhotoImage(prepare_for_tk(img.resize((disp_w, disp_h), Image.LANCZOS)))
        canvas.create_image(ox, oy, anchor=tk.NW, image=photo)

        if self._crop_region:
            rx0, ry0, rx1, ry1 = self._crop_region
            state['region'] = [ox + rx0 * disp_w, oy + ry0 * disp_h,
                               ox + rx1 * disp_w, oy + ry1 * disp_h]
        else:
            state['region'] = [ox + disp_w * 0.2, oy + disp_h * 0.2,
                               ox + disp_w * 0.8, oy + disp_h * 0.8]

        HANDLE = 8
        info_label = tk.Label(dialog, text="", bg=bg,
                              fg="#888888" if self.dark_mode else "#666666")
        info_label.pack(fill=tk.X, padx=10)

        def update_info():
            x0, y0, x1, y1 = state['region']
            px0, py0 = int((x0 - ox) / disp_w * iw), int((y0 - oy) / disp_h * ih)
            px1, py1 = int((x1 - ox) / disp_w * iw), int((y1 - oy) / disp_h * ih)
            info_label.config(text=f"原图裁剪框：({px0}, {py0}) → ({px1}, {py1})，{px1 - px0}×{py1 - py1} px")

        def redraw():
            canvas.delete('overlay')
            x0, y0, x1, y1 = state['region']
            canvas.create_rectangle(x0, y0, x1, y1, outline=DARK_HIGHLIGHT, width=2, tags='overlay')
            for cx, cy in [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]:
                canvas.create_rectangle(cx - HANDLE // 2, cy - HANDLE // 2,
                                        cx + HANDLE // 2, cy + HANDLE // 2,
                                        fill=DARK_HIGHLIGHT, outline=DARK_HIGHLIGHT, tags='overlay')
            update_info()

        def on_press(event):
            x0, y0, x1, y1 = state['region']
            corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
            for i, (cx, cy) in enumerate(corners):
                if abs(event.x - cx) <= HANDLE and abs(event.y - cy) <= HANDLE:
                    state['mode'] = 'corner'
                    state['corner'] = i
                    return
            if x0 <= event.x <= x1 and y0 <= event.y <= y1:
                state['mode'] = 'move'
                state['start'] = (event.x, event.y)

        def on_motion(event):
            if not state['mode']:
                return
            x0, y0, x1, y1 = state['region']
            if state['mode'] == 'move':
                dx, dy = event.x - state['start'][0], event.y - state['start'][1]
                w, h = x1 - x0, y1 - y0
                nx0 = max(ox, min(ox + disp_w - w, x0 + dx))
                ny0 = max(oy, min(oy + disp_h - h, y0 + dy))
                state['region'] = [nx0, ny0, nx0 + w, ny0 + h]
            else:
                nx, ny = max(ox, min(ox + disp_w, event.x)), max(oy, min(oy + disp_h, event.y))
                i = state['corner']
                if i == 0:
                    x0, y0 = nx, ny
                elif i == 1:
                    x1, y0 = nx, ny
                elif i == 2:
                    x1, y1 = nx, ny
                else:
                    x0, y1 = nx, ny
                if state['ratio']:
                    # 保持比例：以拖动的角为基准，向对角锚点方向调整另一边
                    r = state['ratio']
                    anchors = [(x1, y1), (x0, y1), (x0, y0), (x1, y0)]
                    ax, ay = anchors[i]
                    w, h = abs(ax - nx), abs(ay - ny)
                    if w / h > r[0] / r[1]:
                        h = w * r[1] / r[0]
                    else:
                        w = h * r[0] / r[1]
                    dxs = 1 if ax >= nx else -1
                    dys = 1 if ay >= ny else -1
                    max_w = (ox + disp_w - nx) if dxs == 1 else (nx - ox)
                    max_h = (oy + disp_h - ny) if dys == 1 else (ny - oy)
                    w = min(w, max_w)
                    h = w * r[1] / r[0]
                    if h > max_h:
                        h = max_h
                        w = h * r[0] / r[1]
                    state['region'] = [min(nx, nx + dxs * w), min(ny, ny + dys * h),
                                       max(nx, nx + dxs * w), max(ny, ny + dys * h)]
                else:
                    state['region'] = [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]
            state['start'] = (event.x, event.y)
            redraw()

        canvas.bind('<ButtonPress-1>', on_press)
        canvas.bind('<B1-Motion>', on_motion)
        canvas.bind('<ButtonRelease-1>', lambda e: state.update(mode=None))

        btn_frame = tk.Frame(dialog, bg=bg)
        btn_frame.pack(pady=(0, 10))

        def on_ok():
            x0, y0, x1, y1 = state['region']
            if (x1 - x0) < 10 or (y1 - y0) < 10:
                messagebox.showwarning("提示", "裁剪区域太小", parent=dialog)
                return
            self._crop_region = ((x0 - ox) / disp_w, (y0 - oy) / disp_h,
                                 (x1 - ox) / disp_w, (y1 - oy) / disp_h)
            self._crop_ratio = state['ratio']
            self.crop_var.set(True)
            dialog.destroy()

        def on_clear():
            self._crop_region = None
            self._crop_ratio = None
            self.crop_var.set(False)
            dialog.destroy()

        redraw()

        tk.Button(btn_frame, text="确定", command=on_ok, width=10).pack(side=tk.LEFT, padx=10)
        tk.Button(btn_frame, text="清除", command=on_clear, width=10).pack(side=tk.LEFT, padx=10)
        tk.Button(btn_frame, text="取消", command=dialog.destroy, width=10).pack(side=tk.LEFT, padx=10)

        # 居中弹出
        dialog.update_idletasks()
        dw, dh = dialog.winfo_reqwidth(), dialog.winfo_reqheight()
        dialog.geometry(f"+{(screen_w - dw) // 2}+{(screen_h - dh) // 2}")

        dialog.wait_window()

    def auto_pair_all(self):
        """一键自动配对所有同名文件并导出 (多线程优化版)"""
        export_folder = self.export_folder.get()

        if not export_folder:
            messagebox.showerror("错误", "请先选择导出文件夹")
            return

        left_folder = self.left_panel.folder_path.get()
        right_folder = self.right_panel.folder_path.get()

        if not left_folder or not os.path.exists(left_folder):
            messagebox.showerror("错误", "左侧面板未选择有效文件夹")
            return

        if not right_folder or not os.path.exists(right_folder):
            messagebox.showerror("错误", "右侧面板未选择有效文件夹")
            return

        # 获取左右两侧的图片文件列表
        left_files = set(f for f in os.listdir(left_folder)
                        if Path(f).suffix.lower() in ['.jpg', '.jpeg', '.png', '.webp', '.bmp'])
        right_files = set(f for f in os.listdir(right_folder)
                         if Path(f).suffix.lower() in ['.jpg', '.jpeg', '.png', '.webp', '.bmp'])

        # 按主文件名(stem)配对：批量生成图保存为 ComfyUI 实际的格式(通常是
        # .png)，而原图副本保留原始扩展名(可能是 .jpg/.webp)，扩展名可以不同。
        same_folder = os.path.normcase(os.path.abspath(left_folder)) == os.path.normcase(os.path.abspath(right_folder))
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

        # start/end 文件夹：按数字配对（N_start ↔ N_end）
        # 与导出格式无关：即使导出为 control/target，也按数字把 start 和 end 配成一对
        start_end_pairs = []
        end_by_num = {}
        for g in right_files:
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
            messagebox.showinfo("提示", "没有找到可配对的文件（同名(主文件名)文件，或 数字_start / 数字_end）")
            return

        from utils import crop_to_square

        # 显示导出配置对话框（批量导出可勾选“仅导出已标记配对”）
        all_pairs = start_end_pairs if start_end_pairs else common_pairs
        self._pending_export_count = len(all_pairs)
        marked_names = self._marked_names_for_current_folders()
        self._pending_marked_count = sum(1 for p in all_pairs if p in marked_names)
        cfg = self._show_export_config_dialog(show_marked_option=True)
        if not cfg:
            return

        # 只导出被手动标记的配对（← 标记 / → 取消）
        if cfg.get("only_marked"):
            common_pairs = [p for p in common_pairs if p in marked_names]
            start_end_pairs = [p for p in start_end_pairs if p in marked_names]
            if not common_pairs and not start_end_pairs:
                messagebox.showinfo(
                    "提示",
                    "当前文件夹没有已标记的配对可导出。\n"
                    "先用 ← 标记配对，再重新执行一键自动配对。")
                return

        fill_ratio = cfg["fill_ratio"]
        portrait_crop = cfg.get("portrait_crop", "top")
        landscape_crop = cfg.get("landscape_crop", "center")
        size_mode = cfg.get("size_mode", 0)
        custom_size = cfg.get("custom_size", None)
        enable_rename = cfg["enable_rename"]
        rename_mode_val = cfg.get("rename_mode", 1)
        shuffle_order = cfg["shuffle_order"]
        do_rotate = cfg["rotate"]
        do_preview = self.preview_var.get()
        text_content = cfg.get("text_content", "")

        ROTATION_ANGLES = [0, 90, 180, 270] if do_rotate else [0]
        ROT_SUFFIX = {0: "", 90: "_r90", 180: "_r180", 270: "_r270"}

        # 创建导出子文件夹（模式2直接存入输出文件夹，不创建子文件夹）
        if rename_mode_val == 2:
            control_folder = target_folder = export_folder
        else:
            control_folder = os.path.join(export_folder, "control")
            target_folder = os.path.join(export_folder, "target")
            os.makedirs(control_folder, exist_ok=True)
            os.makedirs(target_folder, exist_ok=True)
        preview_folder = os.path.join(export_folder, "配对预览") if do_preview else None
        if preview_folder:
            os.makedirs(preview_folder, exist_ok=True)

        # 先展开旋转版本，再打乱（任务为 左文件名/右文件名/角度）
        task_list = []
        if start_end_pairs:
            for left_f, right_f in start_end_pairs:
                for angle in ROTATION_ANGLES:
                    task_list.append((left_f, right_f, angle))
        else:
            for left_f, right_f in sorted(common_pairs):
                for angle in ROTATION_ANGLES:
                    task_list.append((left_f, right_f, angle))
        if shuffle_order:
            random.shuffle(task_list)
        total_count = len(task_list)

        # 如果启用重命名，先扫描已存在的文件，获取已使用的序号和文件
        used_indices = set()
        existing_files = []  # 已存在的文件列表
        if rename_mode_val == 2:
            # 扫描输出文件夹中已存在的 序号_start.jpg，序号从已有最大编号累增
            for f in os.listdir(export_folder):
                m = re.match(r"(\d+)_start\.jpg$", f, re.IGNORECASE)
                if m:
                    used_indices.add(int(m.group(1)))
        elif enable_rename:
            image_extensions = ('.jpg', '.jpeg', '.png', '.webp', '.bmp')
            for folder in [control_folder, target_folder]:
                for f in os.listdir(folder):
                    if f.startswith("pair_") and f.lower().endswith(image_extensions):
                        try:
                            num = int(f[5:8])
                            used_indices.add(num)
                            existing_files.append(f)
                        except ValueError:
                            pass

        # 为每个任务分配序号
        file_index_map = {}
        existing_index_map = {}  # 已存在文件的序号映射：旧序号 -> 新序号
        if rename_mode_val == 2:
            # 每对图（同一文件名）分配一个序号，旋转版本共用该序号
            next_index = 1
            for left_f, right_f, angle in task_list:
                if left_f not in file_index_map:
                    while next_index in used_indices:
                        next_index += 1
                    file_index_map[left_f] = next_index
                    next_index += 1
        elif enable_rename and shuffle_order:
            # 彻底打乱模式：所有文件（已存在 + 新导出）一起分配随机序号
            total_files = len(used_indices) + total_count  # 总文件数
            all_indices = list(range(1, total_files + 1))  # 连续序号 1 到总数
            random.shuffle(all_indices)  # 打乱序号

            # 先为已存在的文件分配序号
            used_indices_list = sorted(list(used_indices))  # 排序保证一致性
            for i, old_idx in enumerate(used_indices_list):
                existing_index_map[old_idx] = all_indices[i]

            # 再为新任务分配剩余的序号
            remaining_indices = all_indices[len(used_indices_list):]
            for i, (left_f, right_f, angle) in enumerate(task_list):
                file_index_map[(left_f, angle)] = remaining_indices[i]
        else:
            # 顺序模式：从 1 开始依次分配，跳过已使用的
            next_index = 1
            for left_f, right_f, angle in task_list:
                while next_index in used_indices:
                    next_index += 1
                file_index_map[(left_f, angle)] = next_index
                next_index += 1

        # 如果启用打乱，先重命名已存在的文件（包括图片和 TXT，含旋转后缀）
        if enable_rename and shuffle_order and existing_index_map:
            image_extensions = ('.jpg', '.jpeg', '.png', '.webp', '.bmp')
            for folder in [control_folder, target_folder]:
                # 第一步：将所有文件重命名为临时名称（包括 TXT）
                temp_map = {}  # 旧序号 -> [(临时名称，新序号, rotation_suffix)]
                for f in os.listdir(folder):
                    if f.startswith("pair_") and f.lower().endswith(image_extensions):
                        try:
                            old_idx = int(f[5:8])
                            if old_idx in existing_index_map:
                                new_idx = existing_index_map[old_idx]
                                ext = Path(f).suffix
                                # 提取旋转后缀（如 _r90, _r180, _r270 或无）
                                rot_part = ""
                                if len(f) > 11 and f[8] == '_':
                                    rot_part = f[8:Path(f).stem.rfind('_')] if f[8:].startswith('_r') else ""
                                    # simpler: extract everything between index and ext
                                    stem = f[:-len(ext)]  # e.g. "pair_001_r90"
                                    rot_part = stem[8:]   # e.g. "_r90" or ""
                                temp_name = f"_temp_{old_idx:03d}{rot_part}{ext}"
                                old_path = os.path.join(folder, f)
                                temp_path = os.path.join(folder, temp_name)
                                os.rename(old_path, temp_path)
                                if old_idx not in temp_map:
                                    temp_map[old_idx] = []
                                temp_map[old_idx].append((temp_name, new_idx, rot_part))
                        except ValueError:
                            pass

                # 同时处理 TXT 文件
                txt_temp_map = {}
                for f in os.listdir(folder):
                    if f.startswith("pair_") and f.lower().endswith('.txt'):
                        try:
                            old_idx = int(f[5:8])
                            if old_idx in existing_index_map:
                                new_idx = existing_index_map[old_idx]
                                stem = f[:-4]  # e.g. "pair_001" or "pair_001_r90"
                                rot_part = stem[8:] if len(stem) > 8 else ""
                                temp_name = f"_temp_{old_idx:03d}{rot_part}.txt"
                                old_path = os.path.join(folder, f)
                                temp_path = os.path.join(folder, temp_name)
                                os.rename(old_path, temp_path)
                                if old_idx not in txt_temp_map:
                                    txt_temp_map[old_idx] = []
                                txt_temp_map[old_idx].append((temp_name, new_idx, rot_part))
                        except ValueError:
                            pass

                # 第二步：将临时文件重命名为最终名称（包括 TXT）
                for old_idx, items in temp_map.items():
                    for temp_name, new_idx, rot_part in items:
                        ext = Path(temp_name).suffix
                        temp_path = os.path.join(folder, temp_name)
                        new_path = os.path.join(folder, f"pair_{new_idx:03d}{rot_part}{ext}")
                        os.rename(temp_path, new_path)

                # 重命名 TXT 文件
                for old_idx, items in txt_temp_map.items():
                    for temp_name, new_idx, rot_part in items:
                        temp_path = os.path.join(folder, temp_name)
                        new_path = os.path.join(folder, f"pair_{new_idx:03d}{rot_part}.txt")
                        os.rename(temp_path, new_path)

            self.status_label.config(text=f"已重命名已存在的文件，正在导出新文件...")
            self.root.update()

        # 重置进度条和状态
        self.progress_var.set(0)
        self.status_label.config(text=f"正在初始化线程池...")
        self.root.update()

        success_count = 0
        error_count = 0
        errors = []
        paired_files = set()

        def process_task(task):
            left_name, right_name, angle = task
            left_path = os.path.join(left_folder, left_name)
            right_path = os.path.join(right_folder, right_name)

            try:
                img_left_raw = Image.open(left_path)
                img_right_raw = Image.open(right_path)

                w1, h1 = img_left_raw.size
                w2, h2 = img_right_raw.size

                target_w = min(w1, w2)
                target_h = min(h1, h2)

                # 旋转
                img_left = img_left_raw.rotate(angle, expand=True)
                img_right = img_right_raw.rotate(angle, expand=True)

                # 处理尺寸
                if size_mode == 3:
                    # 模式3：不做中间处理，直接走后面的自定义分辨率缩放
                    img_left_processed = img_left
                    img_right_processed = img_right
                elif fill_ratio:
                    target_square_size = max(target_w, target_h)
                    if portrait_crop or landscape_crop:
                        img_left_cropped = crop_to_square(img_left, portrait_crop, landscape_crop)
                        img_right_cropped = crop_to_square(img_right, portrait_crop, landscape_crop)
                        img_left_processed = img_left_cropped.resize((target_square_size, target_square_size), Image.LANCZOS)
                        img_right_processed = img_right_cropped.resize((target_square_size, target_square_size), Image.LANCZOS)
                    else:
                        img_left_processed = fill_image_with_background(img_left, (target_square_size, target_square_size))
                        img_right_processed = fill_image_with_background(img_right, (target_square_size, target_square_size))
                else:
                    img_left_processed = img_left.resize((target_w, target_h), Image.LANCZOS)
                    img_right_processed = img_right.resize((target_w, target_h), Image.LANCZOS)

                # 如果指定了自定义分辨率，最终缩放到目标分辨率（所有模式通用）
                if custom_size:
                    cw, ch = custom_size
                    img_left_processed = img_left_processed.resize((cw, ch), Image.LANCZOS)
                    img_right_processed = img_right_processed.resize((cw, ch), Image.LANCZOS)

                # 生成导出文件名
                suffix = ROT_SUFFIX[angle]

                if rename_mode_val == 2:
                    # 两两配对格式：直接存入输出文件夹，命名为 序号_start.jpg / 序号_end.jpg
                    pair_idx = file_index_map[left_name]
                    left_out_name = f"{pair_idx}_start{suffix}.jpg"
                    right_out_name = f"{pair_idx}_end{suffix}.jpg"
                    img_left_processed.convert("RGB").save(os.path.join(export_folder, left_out_name))
                    img_right_processed.convert("RGB").save(os.path.join(export_folder, right_out_name))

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

                    # 生成配对预览拼接图
                    if preview_folder:
                        stitched = stitch_pair_preview(img_left_processed, img_right_processed)
                        stitched.convert("RGB").save(os.path.join(preview_folder, f"{pair_idx}_pair{suffix}.jpg"))

                    return (left_name, right_name, True, None)

                if enable_rename:
                    file_index = file_index_map[(left_name, angle)]
                    export_name = f"pair_{file_index:03d}{suffix}.png"
                else:
                    export_name = f"{Path(left_name).stem}{suffix}.png"

                img_left_processed.save(os.path.join(control_folder, export_name))
                img_right_processed.save(os.path.join(target_folder, export_name))

                # 导出同名 TXT 标注文件
                txt_name = Path(left_name).stem + '.txt'
                left_txt = os.path.join(left_folder, txt_name)
                right_txt = os.path.join(right_folder, txt_name)

                if os.path.exists(left_txt):
                    if enable_rename:
                        txt_export_name = f"pair_{file_index:03d}{suffix}.txt"
                    else:
                        txt_export_name = f"{Path(left_name).stem}{suffix}.txt"
                    shutil.copy2(left_txt, os.path.join(control_folder, txt_export_name))

                if os.path.exists(right_txt):
                    if enable_rename:
                        txt_export_name = f"pair_{file_index:03d}{suffix}.txt"
                    else:
                        txt_export_name = f"{Path(right_name).stem}{suffix}.txt"
                    shutil.copy2(right_txt, os.path.join(target_folder, txt_export_name))

                # 生成配对预览拼接图
                if preview_folder:
                    stitched = stitch_pair_preview(img_left_processed, img_right_processed)
                    stitched.save(os.path.join(preview_folder, export_name))

                return (left_name, right_name, True, None)

            except Exception as e:
                return (left_name, right_name, False, str(e))

        with ThreadPoolExecutor() as executor:
            future_to_task = {executor.submit(process_task, task): task for task in task_list}

            completed = 0
            for future in as_completed(future_to_task):
                left_name, right_name, success, error_msg = future.result()
                completed += 1

                if success:
                    success_count += 1
                    paired_files.add((left_name, right_name))
                else:
                    error_count += 1
                    errors.append(f"{left_name} ↔ {right_name}: {error_msg}")

                progress_percent = (completed / total_count) * 100
                self.progress_var.set(progress_percent)
                self.status_label.config(text=f"正在处理 {completed}/{total_count}... 成功:{success_count} 失败:{error_count}")
                self.root.update_idletasks()

        # 显示结果
        rotate_info = "（4旋转版本）" if do_rotate else ""
        if error_count == 0:
            # 构建处理描述
            if size_mode == 3:
                fill_info = ""
            elif fill_ratio:
                if portrait_crop or landscape_crop:
                    fill_info = "（已裁剪为 1:1）"
                else:
                    fill_info = "（已填充为 1:1 白色背景）"
            else:
                fill_info = ""
            if custom_size:
                fill_info += f" → 已缩放至 {custom_size[0]}×{custom_size[1]}"
            preview_line = f"\n- {preview_folder}" if preview_folder else ""
            if rename_mode_val == 2:
                save_lines = f"- {export_folder}"
            else:
                save_lines = f"- {control_folder}\n- {target_folder}"
            messagebox.showinfo("完成", f"成功导出 {success_count} 对图片！{fill_info}{rotate_info}\n所有文件保存到:\n{save_lines}{preview_line}")
        else:
            error_details = "\n".join(errors[:5])
            if error_count > 5:
                error_details += f"\n... 还有 {error_count - 5} 个错误"
            messagebox.showwarning("部分完成",
                                   f"成功导出 {success_count} 对图片，失败 {error_count} 对。\n{rotate_info}\n\n错误详情:\n{error_details}")

        preview_note = " | 预览图已生成" if preview_folder else ""
        self.status_label.config(text=f"✓ 自动配对完成 | 成功:{success_count} | 失败:{error_count}{preview_note}")

        for left_name, right_name in paired_files:
            self.left_panel.mark_as_paired(left_name)
            self.right_panel.mark_as_paired(right_name)

        self.left_panel.update_listbox_colors()
        self.right_panel.update_listbox_colors()

    def export_pairs(self):
        """导出配对图片：未勾选询问选项时直接复制原图重命名；勾选时按配置处理后保存"""
        export_folder = self.export_folder.get()

        if not export_folder:
            messagebox.showerror("错误", "请选择导出文件夹")
            return

        left_path = self.left_panel.get_current_image_path()
        right_path = self.right_panel.get_current_image_path()

        if not left_path:
            messagebox.showerror("错误", "左侧面板没有选中的图片")
            return

        if not right_path:
            messagebox.showerror("错误", "右侧面板没有选中的图片")
            return

        startend = self.pair_format_var.get()

        # 未勾选"导出时询问选项"：直接复制原图重命名（不做任何尺寸处理）
        if not self.ask_export_options.get():
            IMAGE_EXTS = ('.jpg', '.jpeg', '.png', '.webp', '.bmp')
            if startend:
                out_dir_l = out_dir_r = export_folder
                used = set()
                for f in os.listdir(export_folder):
                    m = re.match(r"(\d+)_start\.[A-Za-z0-9]+$", f)
                    if m:
                        used.add(int(m.group(1)))
                pair_index = 1
                while pair_index in used:
                    pair_index += 1
                l_name = f"{pair_index}_start{Path(left_path).suffix}"
                r_name = f"{pair_index}_end{Path(right_path).suffix}"
            else:
                out_dir_l = os.path.join(export_folder, "control")
                out_dir_r = os.path.join(export_folder, "target")
                os.makedirs(out_dir_l, exist_ok=True)
                os.makedirs(out_dir_r, exist_ok=True)
                if Path(left_path).name == Path(right_path).name:
                    # 左右同名：保留原名直接复制，不重命名
                    l_name = r_name = Path(left_path).name
                else:
                    used = set()
                    for folder in [out_dir_l, out_dir_r]:
                        for f in os.listdir(folder):
                            if f.startswith("pair_") and Path(f).suffix.lower() in IMAGE_EXTS:
                                try:
                                    used.add(int(f[5:8]))
                                except ValueError:
                                    pass
                    pair_index = 1
                    while pair_index in used:
                        pair_index += 1
                    l_name = f"pair_{pair_index:03d}{Path(left_path).suffix}"
                    r_name = f"pair_{pair_index:03d}{Path(right_path).suffix}"

            shutil.copy2(left_path, os.path.join(out_dir_l, l_name))
            shutil.copy2(right_path, os.path.join(out_dir_r, r_name))

            base_name = Path(left_path).stem
            left_txt = Path(left_path).parent / (base_name + '.txt')
            right_txt = Path(right_path).parent / (base_name + '.txt')
            if startend:
                # start/end 文件夹：标注是单个 N.txt，复制一次
                num = base_name.split('_')[0]
                pair_txt = Path(left_path).parent / (num + '.txt')
                if pair_txt.exists():
                    shutil.copy2(pair_txt, os.path.join(out_dir_l, f"{num}.txt"))
            else:
                if left_txt.exists():
                    shutil.copy2(left_txt, os.path.join(out_dir_l, Path(l_name).stem + '.txt'))
                if right_txt.exists():
                    shutil.copy2(right_txt, os.path.join(out_dir_r, Path(r_name).stem + '.txt'))

            if self.preview_var.get():
                preview_folder = os.path.join(export_folder, "配对预览")
                os.makedirs(preview_folder, exist_ok=True)
                img_l = Image.open(left_path)
                img_r = Image.open(right_path)
                stitched = stitch_pair_preview(img_l, img_r)
                preview_name = Path(l_name).stem.replace("_start", "_pair") + '.jpg'
                stitched.convert("RGB").save(os.path.join(preview_folder, preview_name))

            fmt_text = "start/end" if startend else "control/target"
            self.status_label.config(text=f"✓ 已直接复制（{fmt_text}）：{l_name} / {r_name} | 切换图片后可再次导出")
            self.disable_export_button()
            self.left_panel.mark_as_paired(Path(left_path).name)
            self.right_panel.mark_as_paired(Path(right_path).name)
            return

        # 勾选"导出时询问选项"：弹出配置对话框，尺寸处理对两种格式均有效
        self._pending_export_count = 1
        cfg = self._show_export_config_dialog()
        if not cfg:
            return
        fill_ratio = cfg["fill_ratio"]
        portrait_crop = cfg.get("portrait_crop", "top")
        landscape_crop = cfg.get("landscape_crop", "center")
        size_mode = cfg.get("size_mode", 0)
        custom_size = cfg.get("custom_size", None)
        do_rotate = cfg.get("rotate", False)
        do_preview = self.preview_var.get()
        rename_mode_val = cfg.get("rename_mode", 1)
        text_content = cfg.get("text_content", "")
        crop_region = cfg.get("crop_region", None)
        crop_ratio = cfg.get("crop_ratio", None)

        if rename_mode_val == 2:
            # 两两配对格式：直接存入输出文件夹
            control_folder = target_folder = export_folder
            used_indices = set()
            for f in os.listdir(export_folder):
                m = re.match(r"(\d+)_start\.jpg$", f, re.IGNORECASE)
                if m:
                    used_indices.add(int(m.group(1)))
            pair_index = 1
            while pair_index in used_indices:
                pair_index += 1
        else:
            control_folder = os.path.join(export_folder, "control")
            target_folder = os.path.join(export_folder, "target")
            os.makedirs(control_folder, exist_ok=True)
            os.makedirs(target_folder, exist_ok=True)

        left_name = Path(left_path).name
        right_name = Path(right_path).name
        base_name = Path(left_name).stem

        left_folder = Path(left_path).parent
        right_folder = Path(right_path).parent

        # TXT 标注文件路径
        left_txt = Path(left_folder) / (base_name + '.txt')
        right_txt = Path(right_folder) / (base_name + '.txt')

        # 分配不重复的文件名
        def alloc_name(suffix):
            name = f"{base_name}{suffix}.png"
            counter = 1
            while (os.path.exists(os.path.join(control_folder, name)) or
                   os.path.exists(os.path.join(target_folder, name))):
                name = f"{base_name}_{counter}{suffix}.png"
                counter += 1
            return name

        ROTATIONS = [0, 90, 180, 270] if do_rotate else [0]
        ROT_SUFFIX = {0: "", 90: "_r90", 180: "_r180", 270: "_r270"}
        exported = []

        try:
            img_left_raw = Image.open(left_path).copy()
            img_right_raw = Image.open(right_path).copy()

            w1, h1 = img_left_raw.size
            w2, h2 = img_right_raw.size

            for angle in ROTATIONS:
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
                    # 模式3：不做中间处理，直接走后面的自定义分辨率缩放
                    img_left_processed = img_left
                    img_right_processed = img_right
                elif fill_ratio:
                    target_square_size = max(lw, rw, lh, rh)
                    if portrait_crop or landscape_crop:
                        img_left_cropped = crop_to_square(img_left, portrait_crop, landscape_crop)
                        img_right_cropped = crop_to_square(img_right, portrait_crop, landscape_crop)
                        img_left_processed = img_left_cropped.resize((target_square_size, target_square_size), Image.LANCZOS)
                        img_right_processed = img_right_cropped.resize((target_square_size, target_square_size), Image.LANCZOS)
                    else:
                        img_left_processed = fill_image_with_background(img_left, (target_square_size, target_square_size))
                        img_right_processed = fill_image_with_background(img_right, (target_square_size, target_square_size))
                else:
                    target_w = min(lw, rw)
                    target_h = min(lh, rh)
                    img_left_processed = img_left.resize((target_w, target_h), Image.LANCZOS)
                    img_right_processed = img_right.resize((target_w, target_h), Image.LANCZOS)

                # 如果指定了自定义分辨率，最终缩放到目标分辨率（所有模式通用）
                if custom_size:
                    cw, ch = custom_size
                    img_left_processed = img_left_processed.resize((cw, ch), Image.LANCZOS)
                    img_right_processed = img_right_processed.resize((cw, ch), Image.LANCZOS)
                    final_size = f"{cw}x{ch}"
                elif size_mode == 3:
                    final_size = "原始尺寸"
                elif size_mode == 1 or size_mode == 2:
                    final_size = f"{target_square_size}x{target_square_size}"
                else:
                    final_size = f"{target_w}x{target_h}"

                suffix = ROT_SUFFIX[angle]

                if rename_mode_val == 2:
                    left_out_name = f"{pair_index}_start{suffix}.jpg"
                    right_out_name = f"{pair_index}_end{suffix}.jpg"
                    img_left_processed.convert("RGB").save(os.path.join(export_folder, left_out_name))
                    img_right_processed.convert("RGB").save(os.path.join(export_folder, right_out_name))
                    exported.append((left_out_name, right_out_name))
                else:
                    export_name = alloc_name(suffix)
                    img_left_processed.save(os.path.join(control_folder, export_name))
                    img_right_processed.save(os.path.join(target_folder, export_name))
                    exported.append(export_name)

            # 导出 TXT 标注文件
            if rename_mode_val == 2:
                if text_content:
                    # 写入对话框中的文本内容（留空则不生成）
                    with open(os.path.join(export_folder, f"{pair_index}.txt"), 'w', encoding='utf-8') as f:
                        f.write(text_content)
                else:
                    pair_txt = Path(left_path).parent / (Path(left_path).stem.split('_')[0] + '.txt')
                    if pair_txt.exists():
                        # start/end 文件夹：复制源文件夹中的单个 N.txt
                        shutil.copy2(pair_txt, os.path.join(export_folder, f"{pair_index}.txt"))
                    else:
                        for name in exported:
                            left_out_name, right_out_name = name
                            if left_txt.exists():
                                shutil.copy2(left_txt, os.path.join(export_folder, Path(left_out_name).stem + '.txt'))
                            if right_txt.exists():
                                shutil.copy2(right_txt, os.path.join(export_folder, Path(right_out_name).stem + '.txt'))
            else:
                for name in exported:
                    txt_export_name = Path(name).stem + '.txt'
                    if left_txt.exists():
                        shutil.copy2(left_txt, os.path.join(control_folder, txt_export_name))
                    if right_txt.exists():
                        shutil.copy2(right_txt, os.path.join(target_folder, txt_export_name))

            # 生成配对预览拼接图
            if do_preview:
                preview_folder = os.path.join(export_folder, "配对预览")
                os.makedirs(preview_folder, exist_ok=True)
                for name in exported:
                    if rename_mode_val == 2:
                        left_out_name, right_out_name = name
                        img_left = Image.open(os.path.join(export_folder, left_out_name))
                        img_right = Image.open(os.path.join(export_folder, right_out_name))
                        stitched = stitch_pair_preview(img_left, img_right)
                        preview_name = Path(left_out_name).stem.replace("_start", "_pair") + '.jpg'
                        stitched.convert("RGB").save(os.path.join(preview_folder, preview_name))
                    else:
                        img_left = Image.open(os.path.join(control_folder, name))
                        img_right = Image.open(os.path.join(target_folder, name))
                        stitched = stitch_pair_preview(img_left, img_right)
                        stitched.save(os.path.join(preview_folder, name))
                self.status_label.config(text=self.status_label.cget("text") + f" | 预览图已保存至 配对预览/")

            if size_mode == 3:
                fill_text = ""
            elif fill_ratio:
                if portrait_crop or landscape_crop:
                    fill_text = "（已裁剪为 1:1）"
                else:
                    fill_text = "（已填充为 1:1 白色背景）"
            else:
                fill_text = ""
            if custom_size:
                fill_text += f" → 已缩放至 {custom_size[0]}×{custom_size[1]}"

            rotate_info = "（4旋转版本）" if do_rotate else ""
            crop_info = "（已按指定区域裁剪）" if crop_region else ""
            self.status_label.config(text=f"✓ 已导出{crop_info}{fill_text}{rotate_info}：共 {len(exported)} 对 ({final_size}) | 切换图片后可再次导出")
            self.disable_export_button()

            self.left_panel.mark_as_paired(left_name)
            self.right_panel.mark_as_paired(right_name)

        except Exception as e:
            messagebox.showerror("错误", f"导出失败：{str(e)}")
            self.status_label.config(text="导出失败")
