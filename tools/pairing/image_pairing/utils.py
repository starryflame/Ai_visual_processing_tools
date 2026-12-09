#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
双面板图片配对工具 - 工具函数
"""

from PIL import Image


def prepare_for_tk(img):
    """为 Tk 显示准备图片，规避 Tk 8.6 透明像素的性能缺陷。

    Tk 的 Tk_PhotoPutBlock 在遇到不规则的 alpha=0 透明像素时会退化为极慢路径
    （Tk bug #919066 / Pillow issue #6022）：512x512 的透明图就可能耗时数秒，
    大图会直接让界面卡死。把 alpha=0 提升为 1（肉眼无法分辨）即可走快速路径。
    """
    # 带透明色的调色板图交给 Tk 时会先转成 RGBA，这里同样先转换再修正 alpha
    if img.mode == 'P' and 'transparency' in img.info:
        img = img.convert('RGBA')
    if img.mode != 'RGBA':
        return img
    alpha = img.getchannel('A')
    if alpha.getextrema()[0] > 0:
        return img
    img = img.copy()
    img.putalpha(alpha.point(lambda v: 1 if v == 0 else v))
    return img


def fill_image_with_background(img, target_size, bg_color=(255, 255, 255)):
    """将图片居中放置到指定尺寸的白色背景上"""
    target_w, target_h = target_size

    # 创建带 Alpha 通道的图像用于计算
    img_rgba = img.convert('RGBA')
    width, height = img.size

    # 计算缩放比例，确保图片完整显示在目标区域内（保持宽高比）
    scale = min(target_w / width, target_h / height)
    new_width = int(width * scale)
    new_height = int(height * scale)

    # 缩放图片
    img_resized = img.resize((new_width, new_height), Image.LANCZOS)

    # 创建白色背景图像
    background = Image.new('RGBA', (target_w, target_h), bg_color + (255,))

    # 计算居中位置
    paste_x = (target_w - new_width) // 2
    paste_y = (target_h - new_height) // 2

    # 将缩放后的图片粘贴到背景中央
    background.paste(img_resized, (paste_x, paste_y), img_resized if img.mode == 'RGBA' else None)

    return background.convert('RGB')


def crop_to_region(img, region, ratio=None):
    """按相对比例裁剪图片

    Args:
        img: PIL Image 对象
        region: (x0, y0, x1, y1) 相对比例（0~1），表示裁剪区域
        ratio: 可选 (w, h) 宽高比；传入时裁剪结果精确符合该比例（按像素对齐）

    Returns:
        裁剪后的图片
    """
    width, height = img.size
    x0 = int(round(region[0] * width))
    y0 = int(round(region[1] * height))
    x1 = int(round(region[2] * width))
    y1 = int(round(region[3] * height))

    if ratio:
        # 按目标比例精确对齐像素：宽取比例的整数倍，保证 宽/高 严格等于比例
        r0, r1 = ratio
        k = (x1 - x0) // r0
        if y0 + k * r1 > height:
            k = (height - y0) // r1
        if k < 1:
            return img.crop((x0, y0, x1, y1))
        w, h = k * r0, k * r1
        x1, y1 = x0 + w, y0 + h

    return img.crop((x0, y0, x1, y1))


def crop_to_square(img, portrait_crop='top', landscape_crop='center'):
    """
    将图片裁剪为 1:1 正方形

    Args:
        img: PIL Image 对象
        portrait_crop: 竖图裁剪方式
            - 'top': 保留顶部
            - 'center': 保留中间
            - 'bottom': 保留底部
        landscape_crop: 横图裁剪方式
            - 'left': 保留左边
            - 'center': 保留中间
            - 'right': 保留右边

    Returns:
        裁剪后的正方形图片
    """
    width, height = img.size
    size = min(width, height)

    if width == height:
        return img.copy()

    if width > height:
        # 横图：根据 landscape_crop 决定裁剪位置
        top = 0
        bottom = height
        if landscape_crop == 'left':
            left = 0
            right = size
        elif landscape_crop == 'right':
            left = width - size
            right = width
        else:  # 'center'
            left = (width - size) // 2
            right = left + size
    else:
        # 竖图：根据 portrait_crop 决定裁剪位置
        left = 0
        right = size
        if portrait_crop == 'bottom':
            top = height - size
            bottom = height
        elif portrait_crop == 'center':
            top = (height - size) // 2
            bottom = top + size
        else:  # 'top'
            top = 0
            bottom = size

    return img.crop((left, top, right, bottom))


def generate_renamed_filename(original_name, index, total_count):
    """根据索引生成新的文件名（pair_001.jpg, pair_002.jpg...）"""
    from pathlib import Path
    name_part = Path(original_name).stem
    ext_part = Path(original_name).suffix
    # 使用三位序号，如 001, 002, ...
    new_name = f"pair_{index:03d}{ext_part}"
    return new_name


def stitch_pair_preview(img_left, img_right, bg_color=(255, 255, 255)):
    """拼接左右图到接近正方形的预览图。
    横图→纵向拼接, 竖图→横向拼接, 混排自动选更优方案。
    """
    w1, h1 = img_left.size
    w2, h2 = img_right.size

    both_landscape = w1 >= h1 and w2 >= h2
    both_portrait = h1 > w1 and h2 > w2

    # 横向拼接 (side by side) 的宽高比
    w_side = w1 + w2
    h_side = max(h1, h2)
    side_ratio = max(w_side, h_side) / min(w_side, h_side) if min(w_side, h_side) > 0 else float('inf')

    # 纵向拼接 (stacked) 的宽高比
    w_stack = max(w1, w2)
    h_stack = h1 + h2
    stack_ratio = max(w_stack, h_stack) / min(w_stack, h_stack) if min(w_stack, h_stack) > 0 else float('inf')

    if both_landscape:
        mode = 'vertical'
    elif both_portrait:
        mode = 'horizontal'
    else:
        mode = 'horizontal' if side_ratio <= stack_ratio else 'vertical'

    if mode == 'horizontal':
        result = Image.new('RGB', (w_side, h_side), bg_color)
        result.paste(img_left, (0, (h_side - h1) // 2))
        result.paste(img_right, (w1, (h_side - h2) // 2))
    else:
        result = Image.new('RGB', (w_stack, h_stack), bg_color)
        result.paste(img_left, ((w_stack - w1) // 2, 0))
        result.paste(img_right, ((w_stack - w2) // 2, h1))

    return result


def get_image_files(folder_path):
    """获取文件夹中的所有图片文件"""
    from pathlib import Path
    import os
    from config import IMAGE_EXTENSIONS

    if not folder_path or not os.path.exists(folder_path):
        return []

    return [f for f in os.listdir(folder_path)
            if Path(f).suffix.lower() in IMAGE_EXTENSIONS]


def stable_shuffle_key(name):
    """与动漫转写实一致的固定乱序规则：按文件名（小写）的 SHA-256 排序。

    同一批文件名无论何时、在哪个工具里读取，顺序都完全一致。
    """
    import hashlib
    low = name.lower()
    return (hashlib.sha256(low.encode("utf-8")).hexdigest(), low)


def order_files_for_reading(files, reference_files=None):
    """按固定乱序排列读取顺序。

    传入 reference_files（通常是左栏/control 的列表）时，优先按参考列表中
    主文件名的位置对齐——target 与 control 扩展名不同也能保持同一顺序；
    参考列表里没有的文件按自身文件名的哈希排在后面。
    """
    from pathlib import Path

    if reference_files:
        order = {}
        for i, name in enumerate(reference_files):
            order.setdefault(Path(name).stem.lower(), i)
        if any(Path(f).stem.lower() in order for f in files):
            return sorted(files, key=lambda f: (
                order.get(Path(f).stem.lower(), len(order)),
                stable_shuffle_key(f),
            ))
    return sorted(files, key=stable_shuffle_key)
