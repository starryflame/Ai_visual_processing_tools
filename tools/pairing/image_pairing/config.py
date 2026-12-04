#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
双面板图片配对工具 - 配置文件
"""

# 深色模式配色方案
DARK_BG = "#2b2b2b"
DARK_FG = "#ffffff"
DARK_ENTRY_BG = "#3c3c3c"
DARK_BUTTON_BG = "#4a4a4a"
DARK_BUTTON_FG = "#ffffff"
DARK_CONTAINER_BG = "#1e1e1e"
DARK_HIGHLIGHT = "#0078d4"

# 手动标记（选择性导出）的列表行颜色
MARKED_BG = "#d98e04"
MARKED_FG = "#ffffff"

# 图片文件扩展名
IMAGE_EXTENSIONS = ['.jpg', '.jpeg', '.png', '.webp', '.bmp']

# 窗口默认尺寸
DEFAULT_WINDOW_WIDTH = 1400
DEFAULT_WINDOW_HEIGHT = 1000

# 图片展示区域默认高度
IMAGE_AREA_HEIGHT = 800

# ── 预览加载参数 ──
PREVIEW_CACHE_BUDGET = 512 * 1024 * 1024  # 每个面板缩略图缓存上限（字节）
PREVIEW_URGENT_WORKERS = 2               # 当前图片专用解码线程
PREVIEW_PREFETCH_WORKERS = 3             # 预取 / 整目录预热线程
PREVIEW_FORWARD = 12                     # 向后预取的张数
PREVIEW_BACKWARD = 4                     # 向前预取的张数
PREVIEW_WARMUP_MAX_FILES = 800           # 文件夹不超过该数量时后台整目录预热
PREVIEW_WARMUP_STOP_RATIO = 0.9          # 缓存用量达到该比例时停止预热
PREVIEW_BOX_MARGIN = 20                  # 缩略图四周留白
PREVIEW_MIN_CANVAS_W = 400               # 画布最小宽度（与旧逻辑一致）
PREVIEW_MIN_CANVAS_H = IMAGE_AREA_HEIGHT # 画布最小高度（与旧逻辑一致）
PREVIEW_RESIZE_DEBOUNCE_MS = 250         # 画布尺寸变化防抖
PREVIEW_RESIZE_MIN_DELTA = 8             # 尺寸变化小于该像素值不重新渲染
PREVIEW_POLL_MS = 8                      # 主线程轮询后台结果间隔
PREVIEW_PREFETCH_QUEUE_MAX = 24          # 预取队列上限，防止快速切换时堆积

# ── 对比模式参数 ──
COMPARE_CACHE_BUDGET = 128 * 1024 * 1024 # 对比模式高清图缓存上限（字节）
COMPARE_WORKERS = 2                      # 对比模式高清渲染线程
COMPARE_RESIZE_DEBOUNCE_MS = 200         # 对比画布尺寸变化防抖
COMPARE_POLL_MS = 12                     # 主线程轮询高清渲染结果间隔
COMPARE_MIN_CANVAS = 50                  # 画布小于该尺寸时认为尚未布局完成
