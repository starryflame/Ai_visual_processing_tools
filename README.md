<div align="center">

# AI 视觉处理工具集

**面向 AI 训练数据生产的本地工具箱：打标、筛选、配对、清洗、转换、ComfyUI 批处理，一个 Web 启动器全部搞定。**

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/Platform-Windows-0078D4?style=flat-square&logo=windows&logoColor=white)](https://www.microsoft.com/windows)
[![Launcher](https://img.shields.io/badge/Launcher-FastAPI-C8512F?style=flat-square&logo=fastapi&logoColor=white)](toolkit_launcher.py)
[![Tools](https://img.shields.io/badge/Tools-24-brightgreen?style=flat-square)](#-工具一览)
[![UI](https://img.shields.io/badge/UI-Web%20%7C%20PyQt5%20%7C%20Tkinter-orange?style=flat-square)](#-技术栈)

<img src="docs/screenshots/launcher-light.png" alt="统一启动器 · 浅色主题" width="100%">

</div>

## ✨ 简介

**AI 视觉处理工具集** 是一套运行在本机的 AI 训练数据生产工具，覆盖从图片 / 视频打标、标签整理、图片配对，到格式处理、批量重命名与 ComfyUI 批处理的完整工作流。

- **24 个工具，一个入口**：统一 WebUI 启动器按分类展示全部工具，一键打开，无需记脚本路径。
- **三种界面形态**：独立 WebUI（浏览器里的完整工作台）、内嵌工具页（批量小工具的即开即用页面）、桌面窗口 / 命令行。
- **本地优先**：所有文件都在本机处理；AI 能力可选，接入任意 OpenAI 兼容的视觉模型即可使用。
- **统一设计语言**：启动器与各 WebUI 共用同一套暖纸色 / 深色双主题。

## 📸 界面预览

| 统一启动器 · 浅色 | 统一启动器 · 深色 |
| :---: | :---: |
| ![统一启动器 · 浅色主题](docs/screenshots/launcher-light.png) | ![统一启动器 · 深色主题](docs/screenshots/launcher-dark.png) |

| 内嵌工具页 · 文件夹批处理 | 内嵌工具页 · 视频转图片（深色） |
| :---: | :---: |
| ![文件夹批处理工具页](docs/screenshots/tool-folder-batch.png) | ![视频转图片工具页](docs/screenshots/tool-video-to-image-dark.png) |

| 图片打标器 · WebUI | 图片配对工具 · WebUI |
| :---: | :---: |
| ![图片打标器 WebUI](docs/screenshots/image-tagger.png) | ![图片配对工具 WebUI](docs/screenshots/image-pairing.png) |

<img src="docs/screenshots/image-crop.png" alt="图片批量裁剪 · 网页版" width="100%">

<p align="center"><sub>图片批量裁剪（网页版）· 纯浏览器运行，图片不会上传</sub></p>

## 🧰 工具一览

形态说明：`WebUI` 独立浏览器工作台 · `启动器` 启动器内嵌工具页 · `网页` 单文件纯前端网页 · `GUI` 桌面窗口 · `CLI` 命令行脚本

| 分类 | 工具 | 形态 | 功能 |
| :--- | :--- | :---: | :--- |
| **打标 / 标签** | 图片打标器 | `WebUI` | 网格浏览、标签编辑、AI 提示词生成、多选批量操作、导出重命名 |
| | 视频打标器 | `GUI` | 视频逐帧标注、AI 标签生成、片段裁剪导出、标签预设 |
| | 标签预览管理器 | `GUI` | 图片 / 视频混合浏览、标签编辑、拖拽导入、视频播放 |
| | 词频统计工具 | `GUI` | 标签词频统计排序、批量替换、AI 重新生成 |
| | 图片视频标签过滤 | `GUI` | 缩略图网格按标签筛选、多选批量导出或删除 |
| | 数据集标签提取 | `启动器` | 递归汇总目录下所有 txt 标签为单个文本文件 |
| **图片处理** | 图片缩放工具 | `GUI` | 拖拽导入、批量压缩到指定体积、质量 / 分辨率调节 |
| | 图片过滤工具 | `GUI` | AI 按自定义条件 YES / NO 筛选图片 |
| | 图片批量裁剪 | `网页` | 多比例裁剪预设、拖拽导入、ZIP 打包导出、纯浏览器运行 |
| **视频处理** | 视频转图片 | `启动器` | 逐帧导出 PNG 序列，支持单文件 / 整个文件夹 |
| | 视频拆分工具 | `启动器` | 按指定秒数切分视频并保留音频 |
| | 视频时长扩充 | `启动器` | 重复帧拉伸到目标时长（默认 5 秒 / 16fps） |
| | 批量修改帧率 | `启动器` | 批量调整视频帧率（默认 30fps），保留音频流 |
| **配对工具** | 图片配对工具 | `WebUI` | 双面板对照浏览、手动 / 自动配对、对比模式、裁剪与批量导出 |
| | 相似度配对工具 | `GUI` | 自动查找内容相近的图片，支持一对多导出 |
| **文件处理** | 文件夹批处理工具 | `启动器` | 拆分大文件夹、扁平化、按名称提取文件夹、打乱文件名（图片与标签同组） |
| | 批量改文件名 | `启动器` | 批量删除文件名中的指定后缀，可自定义列表 |
| | TXT 逗号分隔转换 | `启动器` | 中文逗号转英文并清除空格 |
| | 硬链接去重瘦身 | `CLI` | 相同图片合并为硬链接释放空间，可还原 |
| | 原图统一库迁移 | `CLI` | control 原图收进统一原图库并硬链接回原位置 |
| **ComfyUI AI 工具** | 批量动漫转写实 | `CLI` | 浏览器控制的批处理台：参数预设、任务控制、双图对比浏览 |
| | 批量图片放大 | `GUI` | 连接 ComfyUI 使用 SeedVR2 批量放大、断点续跑 |
| | 提示词提取 | `启动器` | 从 ComfyUI 生成的 PNG / 视频中提取提示词并写出 txt |
| | 插帧工具 | `CLI` | 连接 ComfyUI 使用 VHS 节点提升视频流畅度 |

## 🚀 快速开始

### 环境要求

- Windows 10 / 11
- Python 3.11+
- 可选：[ffmpeg](https://ffmpeg.org/)（视频拆分、批量修改帧率等需要，加入系统 `PATH` 即可）
- 可选：[ComfyUI](https://github.com/comfyanonymous/ComfyUI)（仅 ComfyUI 系列工具需要）

### 安装

```bash
git clone https://github.com/starryflame/Ai_visual_processing_tools.git
cd Ai_visual_processing_tools

# 推荐：使用 uv（https://docs.astral.sh/uv/）
uv sync

# 或使用 pip
pip install -r requirements.txt
```

### 启动

```bash
uv run toolkit_launcher.py
# 或
python toolkit_launcher.py
```

Windows 下也可以直接双击 `启动工具集.bat`。启动后会自动打开 `http://127.0.0.1:8770/`。

| 参数 | 说明 |
| :--- | :--- |
| `--port 9000` | 指定启动器端口（默认 8770） |
| `--no-browser` | 启动后不自动打开浏览器 |
| `--host 0.0.0.0` | 允许局域网访问（注意：可借本机拉起工具） |

## 🧭 使用方式

- **统一启动器**：按分类浏览全部工具，`/` 快速聚焦搜索，浅色 / 深色主题一键切换，常用工具自动靠前。
- **内嵌工具页**：批量小工具点击「打开」后在当前页面进入工具页——填写参数 → 开始运行 → 查看实时进度与日志 → 得到结果统计，任务可随时取消。
- **独立 WebUI**：图片打标器、图片配对工具、漫转写实控制台会在独立窗口中启动本地服务并自动打开浏览器，关闭启动器不影响它们。
- **桌面 GUI / CLI**：与普通桌面软件一致，在独立窗口或控制台运行。

### 接入 AI 视觉模型（可选）

在图片打标器的「模型与生成」或图片过滤工具的设置中填写任意 OpenAI 兼容接口即可：Base URL（以 `/v1` 结尾）、API Key、模型名。本地 LM Studio / Ollama / vLLM 均可；不配置也能使用全部手动功能。

## 📁 项目结构

```
Ai_visual_processing_tools/
├── toolkit_launcher.py          # 启动器入口
├── 启动工具集.bat                # Windows 一键启动
├── launcher/                    # 统一启动器（FastAPI + 原生 JS）
│   ├── server.py  config.py     # 服务、API 与工具清单
│   ├── jobs.py                  # 后台任务：进度 / 日志 / 取消
│   ├── webtools/                # 内嵌工具页适配
│   └── webui/                   # 启动器与工具页前端
├── tools/
│   ├── tagging/                 # 打标 / 标签
│   ├── image_processing/        # 图片处理
│   ├── video_processing/        # 视频处理
│   ├── pairing/                 # 图片配对
│   ├── file_operations/         # 文件处理
│   └── comfyui/                 # ComfyUI 批处理
├── docs/screenshots/            # README 截图
└── pyproject.toml  uv.lock  requirements.txt
```

## 🛠 技术栈

- **后端**：Python 3.11 · FastAPI + uvicorn · Flask · OpenCV · Pillow · NumPy · ffmpeg · OpenAI SDK
- **前端**：原生 HTML / CSS / JavaScript，无构建步骤，暖纸色 / 深色双主题
- **桌面界面**：PyQt5 · Tkinter
- **依赖管理**：uv（`pyproject.toml` + `uv.lock`）

## ❓ 常见问题

**Q：工具报 `ffmpeg 不是内部或外部命令`？**
安装 ffmpeg 并加入系统 `PATH`；启动器内嵌的视频工具在找不到时会回退到 `imageio-ffmpeg` 自带的 ffmpeg。

**Q：AI 打标 / 筛选一直失败或返回空？**
检查 Base URL 是否带 `/v1`、服务是否已启动并加载视觉模型、模型名是否一致；本地服务的 API Key 可填 `ollama` 或 `EMPTY`。

**Q：哪些工具会直接改原文件？**
「视频时长扩充」和「批量修改帧率」成功后是原地替换原文件的；其余工具大多把结果写入新目录，破坏性操作均有确认或可还原。

**Q：启动器里的卡片顺序变了？**
卡片按使用次数排序，记录在 `launcher_usage.json` 中，删除该文件即可恢复默认顺序。

**Q：端口被占用怎么办？**
启动器会自动尝试后续端口，也可以用 `--port 指定端口`。

---

<p align="center"><sub>如果这个项目对你有帮助，欢迎点个 ⭐ Star</sub></p>