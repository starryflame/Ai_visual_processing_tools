#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
图片配对工具 · 预览缩略图

服务端按请求框尺寸生成缩略图（内存 LRU 缓存，按 路径+修改时间+大小+框尺寸 命中），
浏览器端直接 <img src> 展示；全尺寸原图走 FileResponse。
"""

from __future__ import annotations

import io
import os
import threading
from collections import OrderedDict

from PIL import Image, ImageOps

from config import (
    THUMB_CACHE_BUDGET, THUMB_DEFAULT_H, THUMB_DEFAULT_W,
    THUMB_JPEG_QUALITY, THUMB_MAX_BOX, THUMB_MIN_BOX,
)

_MEDIA_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
}

_lock = threading.Lock()
_cache: "OrderedDict[tuple, tuple[bytes, str]]" = OrderedDict()
_cache_bytes = 0


def guess_media_type(path: str) -> str:
    return _MEDIA_TYPES.get(os.path.splitext(path)[1].lower(), "application/octet-stream")


def _clamp_box(w, h):
    try:
        w = int(w or 0)
    except Exception:
        w = 0
    try:
        h = int(h or 0)
    except Exception:
        h = 0
    if w <= 0 and h <= 0:
        return THUMB_DEFAULT_W, THUMB_DEFAULT_H
    w = w if w > 0 else h * 4 // 3
    h = h if h > 0 else w * 3 // 4
    w = max(THUMB_MIN_BOX, min(THUMB_MAX_BOX, w))
    h = max(THUMB_MIN_BOX, min(THUMB_MAX_BOX, h))
    return w, h


def _cache_get(key):
    global _cache_bytes
    with _lock:
        entry = _cache.get(key)
        if entry is not None:
            _cache.move_to_end(key)
        return entry


def _cache_put(key, data: bytes, media: str):
    global _cache_bytes
    with _lock:
        old = _cache.pop(key, None)
        if old is not None:
            _cache_bytes -= len(old[0])
        if len(data) > THUMB_CACHE_BUDGET:
            return
        _cache[key] = (data, media)
        _cache_bytes += len(data)
        while _cache_bytes > THUMB_CACHE_BUDGET and len(_cache) > 1:
            _oldest = next(iter(_cache))
            _entry = _cache.pop(_oldest)
            _cache_bytes -= len(_entry[0])


def clear_cache():
    global _cache_bytes
    with _lock:
        _cache.clear()
        _cache_bytes = 0


def render_thumb(path: str, box_w, box_h):
    """返回 (图片字节, MIME 类型)；失败抛异常由路由层转 404/500。"""
    st = os.stat(path)
    box_w, box_h = _clamp_box(box_w, box_h)
    key = (path, st.st_mtime_ns, st.st_size, box_w, box_h)
    entry = _cache_get(key)
    if entry is not None:
        return entry

    with Image.open(path) as im:
        if (getattr(im, "format", "") or "").upper() == "JPEG":
            try:
                im.draft("RGB", (box_w, box_h))
            except Exception:
                pass
        try:
            im = ImageOps.exif_transpose(im)
        except Exception:
            pass

        has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
        scale = min(box_w / max(1, im.width), box_h / max(1, im.height), 1.0)
        if scale < 1.0:
            new_w = max(1, int(round(im.width * scale)))
            new_h = max(1, int(round(im.height * scale)))
            img = im.resize((new_w, new_h), Image.LANCZOS, reducing_gap=2.0)
        else:
            img = im.copy()

    buf = io.BytesIO()
    if has_alpha:
        img.convert("RGBA").save(buf, "PNG", optimize=False)
        media = "image/png"
    else:
        if img.mode != "RGB":
            img = img.convert("RGB")
        img.save(buf, "JPEG", quality=THUMB_JPEG_QUALITY)
        media = "image/jpeg"
    data = buf.getvalue()
    _cache_put(key, data, media)
    return data, media