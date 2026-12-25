#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
双面板图片配对工具 · WebUI 配置
"""

from pathlib import Path

APP_ID = "image-pairing"
APP_NAME = "图片配对工具"
APP_VERSION = "2.0"
APP_EN_DISPLAY = "PAIRING DESK"

# 本地服务默认监听地址与端口（图片打标器 8766 / 漫转写实 8765）
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8767

BASE_DIR = Path(__file__).resolve().parent
WEBUI_DIR = BASE_DIR / "webui"

# 图片文件扩展名
IMAGE_EXTENSIONS = ['.jpg', '.jpeg', '.png', '.webp', '.bmp']

# 导出预览/拼接时固定的预览子目录名
PREVIEW_FOLDER_NAME = "配对预览"

# ── 预览缩略图缓存（服务端内存 LRU）──
THUMB_CACHE_BUDGET = 256 * 1024 * 1024  # 缩略图缓存上限（字节）
THUMB_MIN_BOX = 64                       # 请求框下限（像素）
THUMB_MAX_BOX = 2400                     # 请求框上限（像素）
THUMB_DEFAULT_W = 1200                   # 未指定 box 时的默认宽
THUMB_DEFAULT_H = 900                    # 未指定 box 时的默认高
THUMB_JPEG_QUALITY = 88                  # 缩略图 JPEG 质量

# 自动配对批量导出：并发线程上限（PIL 解码/缩放会释放 GIL，适度并发即可）
EXPORT_MAX_WORKERS = 8

# 与动漫转写实共用的乱序状态文件（读取 shuffle_order 作为「乱序读取」默认值）
BATCH_STATE_FILE = BASE_DIR.parents[1] / "comfyui" / "batch_anime2real_state.json"