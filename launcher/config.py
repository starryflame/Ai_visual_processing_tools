"""AI 视觉处理工具集 · 启动器配置。

集中维护工具清单与项目路径；新增工具时只改这里。
"""

from __future__ import annotations

from pathlib import Path

# 项目根目录（本文件位于 <root>/launcher/config.py）
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# 启动次数记录（键为工具的相对路径），用于卡片排序
USAGE_FILE = PROJECT_ROOT / "launcher_usage.json"

# ============================================================
# 工具配置数据
# 每个工具可选的 "venv" 字段：指向独立 Python 解释器（如某个工具需要单独的
# 依赖环境）。路径不存在时自动回退到启动器自身的解释器，不需要该项就不写。
# ============================================================
TOOLS_CONFIG = {
    "打标 / 标签": [
        {
            "name": "图片打标器 (WebUI)",
            "path": "tools/tagging/image_tagger/main.py",
            "desc": "浏览器 WebUI：网格浏览、标签编辑、AI 提示词生成、多选批量操作、导出重命名、安全打乱",
            "icon": "🖼️", "icon_color": "#4A90D9",
            "ui": "web"
        },
        {
            "name": "视频打标器",
            "path": "tools/tagging/video_tagger/code/video_tagger.py",
            "desc": "视频逐帧标记、AI标签生成、片段裁剪导出、标签预设管理",
            "icon": "🎬", "icon_color": "#5B9ED4",
            "ui": "gui"
        },
        {
            "name": "标签预览管理器",
            "path": "tools/tagging/label_manager/pic_video_label_manager.py",
            "desc": "图片/视频混合浏览、标签编辑、拖拽导入、视频播放、双击快速删除",
            "icon": "📁", "icon_color": "#6DB3D9",
            "ui": "gui"
        },
        {
            "name": "词频统计工具",
            "path": "tools/tagging/word_frequency/词频统计.py",
            "desc": "加载标签数据、词频统计排序、批量替换标签、AI重新生成标签",
            "icon": "📊", "icon_color": "#3D7AB5",
            "ui": "gui"
        },
        {
            "name": "图片视频标签过滤",
            "path": "tools/tagging/label_filter/label_filter_ui.py",
            "desc": "缩略图网格浏览、按标签筛选图片/视频、多选批量导出或删除",
            "icon": "🏷️", "icon_color": "#4488C5",
            "ui": "gui"
        },
        {
            "name": "数据集标签提取",
            "path": "tools/tagging/label_extractor/label_extractor.py",
            "desc": "Web 工具：从数据集目录递归收集所有 txt 标签文件，按顺序汇总合并为单一文本文件",
            "icon": "📋", "icon_color": "#7BA8CC",
            "ui": "web"
        }
    ],
    "图片处理": [
        {
            "name": "图片缩放工具",
            "path": "tools/image_processing/image_resizer/image_resizer.py",
            "desc": "拖拽导入图片、批量压缩到指定文件大小、质量/分辨率调节、格式转换",
            "icon": "📐", "icon_color": "#43A047",
            "ui": "gui"
        },
        {
            "name": "图片过滤工具",
            "path": "tools/image_processing/image_filter/main.py",
            "desc": "用AI视觉模型按自定义条件筛选图片、双栏YES/NO分类、一键导出",
            "icon": "🔍", "icon_color": "#66BB6A",
            "ui": "gui"
        },
        {
            "name": "图片批量裁剪 (网页版)",
            "path": "tools/image_processing/image_crop/batch_image_crop_offline.html",
            "desc": "浏览器内运行、多比例裁剪预设、拖拽导入、暗色模式、ZIP打包导出",
            "icon": "✂️", "icon_color": "#388E3C",
            "ui": "web"
        }
    ],
    "视频处理": [
        {
            "name": "视频转图片",
            "path": "tools/video_processing/video_to_image/视频转图片.py",
            "desc": "Web 工具：把视频逐帧导出为 PNG 图片序列，支持单文件或整个文件夹，实时进度、日志与取消",
            "icon": "🎞️", "icon_color": "#EF6C00",
            "ui": "web"
        },
        {
            "name": "视频拆分工具",
            "path": "tools/video_processing/video_splitter/通用拆分视频.py",
            "desc": "Web 工具：按指定秒数将视频切分为多个片段、保留音频（ffmpeg 流复制），实时进度与日志",
            "icon": "✂️", "icon_color": "#FB8C00",
            "ui": "web"
        },
        {
            "name": "视频时长扩充",
            "path": "tools/video_processing/video_extender/扩充视频时长.py",
            "desc": "Web 工具：把短视频通过重复帧拉伸到目标时长（默认 5 秒 / 16fps），原地替换，实时进度",
            "icon": "⏱️", "icon_color": "#F57C00",
            "ui": "web"
        },
        {
            "name": "批量修改帧率",
            "path": "tools/video_processing/frame_rate_changer/frame_rate_changer.py",
            "desc": "Web 工具：用 ffmpeg 批量调整文件夹内视频帧率（默认 30fps），保留音频流，成功后原地替换",
            "icon": "⚡", "icon_color": "#FF9800",
            "ui": "web"
        }
    ],
    "配对工具": [
        {
            "name": "图片配对工具 (WebUI)",
            "path": "tools/pairing/image_pairing/main.py",
            "desc": "浏览器 WebUI：双面板浏览、手动 / 自动配对、原图对比模式、手动裁剪区域、批量导出与预览拼接",
            "icon": "🔗", "icon_color": "#8E24AA",
            "ui": "web"
        },
        {
            "name": "相似度配对工具",
            "path": "tools/pairing/similarity_pairing/main.py",
            "desc": "拖拽多文件夹、硬线条图严格去重、2D哈希+颜色+结构精排、一对多阈值导出",
            "icon": "🧩", "icon_color": "#AB47BC",
            "ui": "gui"
        }
    ],
    "格式转换": [
        {
            "name": "全能媒体转换器",
            "path": "tools/media_conversion/media_converter/transform.py",
            "desc": "图片/视频/音频格式互转、视频转GIF(可控帧率分辨率)、批量处理",
            "icon": "🔄", "icon_color": "#00897B",
            "ui": "gui"
        },
        {
            "name": "改音频文件后缀",
            "path": "tools/media_conversion/music_kmg/music_kmg.py",
            "desc": "Web 工具：扫描目录下所有 .kgm.flac 文件，批量重命名为 .kgm 后缀，实时日志",
            "icon": "🔓", "icon_color": "#26A69A",
            "ui": "web"
        }
    ],
    "文件处理": [
        {
            "name": "文件夹批处理工具",
            "path": "tools/file_operations/folder_batch/folder_batch.py",
            "desc": "拆分大文件夹(保持图片/标签配对)、扁平化子目录、随机打乱文件名",
            "icon": "📂", "icon_color": "#6D4C41",
            "ui": "gui"
        },
        {
            "name": "批量改文件名",
            "path": "tools/file_operations/batch_rename/batch_rename.py",
            "desc": "Web 工具：批量删除文件名中的特定后缀（默认 _real/_fake/_hd/_sd，可在页面自定义）",
            "icon": "✏️", "icon_color": "#8D6E63",
            "ui": "web"
        },
        {
            "name": "TXT 逗号分隔转换",
            "path": "tools/file_operations/txt_formatter/txt_formatter.py",
            "desc": "Web 工具：批量将 TXT 文件中的中文逗号（，）替换为英文逗号（,）并删除所有空格，原地写回",
            "icon": "📝", "icon_color": "#A1887F",
            "ui": "web"
        },
        {
            "name": "硬链接去重瘦身",
            "path": "tools/file_operations/hardlink_dedup/hardlink_dedup.py",
            "desc": "扫描文件夹并把内容完全相同的图片合并为硬链接，释放重复占用的空间；默认预览，支持清单还原",
            "icon": "🧹", "icon_color": "#4DB6AC",
            "ui": "cli"
        },
        {
            "name": "原图统一库迁移",
            "path": "tools/file_operations/control_pool/control_pool_migrate.py",
            "desc": "把已有任务的 control 原图统一收进原图库，原位置换成指向库的硬链接（不复制数据）；默认预览",
            "icon": "🗄️", "icon_color": "#26A69A",
            "ui": "cli"
        }
    ],
    "文档处理": [
        {
            "name": "PDF 转图片工具",
            "path": "tools/document_processing/pdf_to_image/pdf_to_image.py",
            "desc": "单个PDF或批量文件夹扫描、每页转PNG/JPG/WEBP、加密PDF自动弹窗输入密码、DPI可调",
            "icon": "📄", "icon_color": "#607D8B",
            "ui": "gui"
        }
    ],
    "音频工具": [
        {
            "name": "多段音频拼接",
            "path": "tools/audio/audio_merger/audio_merger_gui.py",
            "desc": "多段音频合并拼接、支持按名称/修改时间排序、可选输出格式(mp3/wav/flac等)",
            "icon": "🎵", "icon_color": "#E91E63",
            "ui": "gui"
        }
    ],
    "ComfyUI AI 工具": [
        {
            "name": "批量动漫转写实",
            "path": "tools/comfyui/batch_anime2real_viewer.py",
            "desc": "浏览器控制完整批处理：参数/预设/进度日志/实时双图/对比浏览，平板可访问；启动后保留控制台窗口可看日志、Ctrl+C 退出",
            "icon": "🖥️", "icon_color": "#7986CB",
            "ui": "cli"
        },
        {
            "name": "批量图片放大",
            "path": "tools/comfyui/batch_image_upscale.py",
            "desc": "连接ComfyUI使用SeedVR2模型批量放大图片、分辨率控制、断点续传",
            "icon": "🔍", "icon_color": "#7986CB",
            "ui": "gui"
        },
        {
            "name": "提示词提取",
            "path": "tools/comfyui/提示词提取.py",
            "desc": "Web 工具：从 ComfyUI 生成的 PNG 图片或视频中提取提示词（节点 113 文本），写入同名 txt 并复制原文件",
            "icon": "💬", "icon_color": "#7E57C2",
            "ui": "web"
        },
        {
            "name": "插帧工具",
            "path": "tools/comfyui/插帧.py",
            "desc": "连接ComfyUI使用VHS节点对视频进行帧间插值、提升流畅度",
            "icon": "🎬", "icon_color": "#B39DDB",
            "ui": "cli"
        }
    ]
}