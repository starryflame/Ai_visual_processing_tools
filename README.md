<div align="center">

# AI 视觉处理工具集

**打标 → 筛选 → 配对 → 转换 → 清洗 → ComfyUI 批处理**

面向 AI 训练数据生产的一站式工具箱：28 个工具 · 9 大分类 · 统一 WebUI 启动器一键打开。

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/Platform-Windows-0078D4?style=flat-square&logo=windows&logoColor=white)](https://www.microsoft.com/windows)
[![Tools](https://img.shields.io/badge/Tools-28-brightgreen?style=flat-square)](#工具总览)
[![Launcher](https://img.shields.io/badge/Launcher-FastAPI-C8512F?style=flat-square&logo=fastapi&logoColor=white)](toolkit_launcher.py)
[![GUI](https://img.shields.io/badge/GUI-PyQt5%20%7C%20Tkinter%20%7C%20Web-orange?style=flat-square)](#技术栈)
[![AI](https://img.shields.io/badge/AI-OpenAI%20Compatible-8E44AD?style=flat-square)](#配置-ai-服务)

<img src="launcher_preview.png" alt="统一启动器预览" width="860">

</div>

---

## 目录

- [亮点](#亮点)
- [快速开始](#快速开始)
- [统一启动器](#统一启动器)
- [工具总览](#工具总览)
- [工具详解](#工具详解)
- [配置与数据](#配置与数据)
- [项目结构](#项目结构)
- [技术栈](#技术栈)
- [常见问题](#常见问题)
- [旧路径对照](#旧路径对照)

---

## 亮点

- **统一 WebUI 启动器** — FastAPI + uvicorn 后端 + 原生 JS 前端，暖纸色双主题、分类侧栏、卡片网格、实时搜索、按使用频次排序；有状态工具一键拉起独立窗口
- **无状态工具 Web 化** — 9 个「跑一次就完事」的纯脚本工具（视频转图片 / 拆分 / 扩充 / 改帧率、标签提取、改后缀、批量改名、TXT 格式化、提示词提取）在启动器内同标签页打开 `/t/<id>` 工具页：参数表单、系统对话框选路径、后台任务实时进度与日志、随时取消、结果一键复制
- **图片配对工具 WebUI** — 原 Tkinter 双面板配对工具搬进浏览器（独立 FastAPI 服务，默认 `http://127.0.0.1:8767/`）：对照浏览、标记、一键自动配对、原图对比模式、手动裁剪区域，以及完整的导出配置（尺寸 / 旋转 / 命名 / TXT / 预览拼接）全部保留
- **完整打标链路** — 打标 → 预览核对 → 词频统计 / 批量修改 → 过滤 → 汇总，全部遵循「标签与媒体同名 `.txt`」约定
- **AI 能力可选** — 通过 OpenAI 兼容接口接入 LM Studio / Ollama / vLLM / DeepSeek / SiliconCloud 等视觉语言模型；不配置也能用手动功能
- **配对与清洗** — 双面板人工配对、2D 哈希 + NCC 自动找同源图、硬链接去重瘦身、原图统一库迁移
- **安全操作** — 破坏性操作默认预览或二次确认；重命名三阶段可回滚；去重与迁移都留 manifest / 报告，可还原
- **界面统一** — 图片打标器、图片配对工具、漫转写实控制台、统一启动器共用一套暖纸色 / 深色设计语言

---

## 快速开始

### 环境要求

| 项目 | 要求 |
|------|------|
| 操作系统 | Windows 10/11（部分 CLI 脚本可跨平台运行） |
| Python | 3.11+ |
| 包管理 | [uv](https://docs.astral.sh/uv/)（推荐）或 pip |
| 外部程序 | `ffmpeg`（视频/音频相关工具）、[ComfyUI](https://github.com/comfyanonymous/ComfyUI)（AI 批处理工具） |

### 安装

```bash
# 任选其一
uv sync                            # 新建环境：按 pyproject.toml + uv.lock 装齐
uv sync --inexact                  # 已有环境：只补装，不清理手工装过的包
pip install -r requirements.txt    # 不使用 uv 时
```

> 依赖已按 `tools/` 下实际 import 收敛：OpenCV 使用 `headless` 版，避免其自带 Qt 与 PyQt5 插件冲突；`tkinterdnd2` 提供拖拽导入，缺失时相关工具会静默降级为按钮选择。

### 启动

```bash
# 方式一：双击（Windows）
启动工具集.bat

# 方式二：命令行
python toolkit_launcher.py
```

启动器本身也是网页应用（后端 FastAPI + uvicorn）：启动后自动在浏览器打开 `http://127.0.0.1:8770/`（`--port` 指定端口，`--no-browser` 不自动开浏览器）。批处理会先检查 `.venv\Scripts\python.exe`，缺失时提示先执行 `uv sync`。

### 配置 AI 服务

打标、AI 图片筛选通过 **OpenAI 兼容接口** 调用视觉语言模型。在对应工具的 `config.ini` 中填写：

```ini
api_base_url = http://127.0.0.1:1234/v1   # 多数服务需要 /v1 后缀
api_key = ollama                           # 本地服务通常为 ollama 或 EMPTY
model_name = qwen/qwen3.5-27b
```

未配置 AI 服务时，标注、筛选、配对等工具的**手动功能仍可正常使用**。

---

## 统一启动器

`toolkit_launcher.py` · `launcher/` · FastAPI + uvicorn + 原生 JS，默认 `http://127.0.0.1:8770/`

- **双主题界面**：暖纸色 / 深色一键切换（记住选择），左侧分类导航 + 卡片网格，窄屏自适应
- **卡片信息**：彩色图标、名称、描述、`WEB` / `GUI` / `CLI` 徽章、使用次数与操作按钮；文件缺失自动置灰
- **同标签页 Web 工具**：9 个无状态工具标记 `WEB`，点击 **打开** 直接跳到 `/t/<id>` 工具页（不新开窗口、不发 `/api/launch`）；工具页含参数表单、后端弹 Windows 原生对话框选路径、后台任务进度条 / 实时日志 / 取消 / 结果展示，左上角「工具箱」返回原页面
- **实时搜索**：顶部搜索框（按 `/` 聚焦）按工具名、描述、分类过滤，`Esc` 清空
- **使用频次排序**：使用次数记在 `launcher_usage.json`，常用的分类与卡片自动靠前（打开 Web 工具页计一次）
- **有状态 WebUI 工具独立进程**：图片打标器、图片配对工具、漫转写实、GUI 与 CLI 仍用 `subprocess.Popen` 拉起；独立 WebUI 在控制台窗口运行本地服务并自动打开浏览器，GUI 工具 `CREATE_NO_WINDOW`，CLI 工具 `CREATE_NEW_CONSOLE`，**关闭启动器页面不会连带结束已启动的工具**
- **路径自适应**：全部基于项目根目录解析，换盘符 / 换机器无需改代码；`.html` 工具直接用默认浏览器打开
- **退出**：网页右上角 ⏻ 二次确认后先取消运行中的 Web 工具任务，再停止本地服务；也可在控制台按 `Ctrl+C` / 关闭窗口

---

## 工具总览

**共 28 个工具：12 个桌面 GUI + 12 个 Web + 4 个命令行脚本。**

类型：`Web` 启动器内网页工具 / 独立 WebUI（浏览器打开）· `GUI` 桌面界面 · `CLI` 交互式脚本

| 分类 | 工具 | 类型 | 一句话说明 | 入口 |
|------|------|:----:|------------|------|
| 打标 / 标签 | 图片打标器（WebUI） | `Web` | 网格浏览、标签编辑、AI 提示词、多选批量、导出重命名 | `tools/tagging/image_tagger/main.py` |
| | 视频打标器 | `GUI` | 帧级标注、AI 预设标签、片段裁剪导出 | `tools/tagging/video_tagger/code/video_tagger.py` |
| | 标签预览管理器 | `GUI` | 图片/视频混合浏览、标签编辑、双击删除 | `tools/tagging/label_manager/pic_video_label_manager.py` |
| | 词频统计工具 | `GUI` | 标签词频排序、批量替换、AI 重新生成 | `tools/tagging/word_frequency/词频统计.py` |
| | 图片视频标签过滤 | `GUI` | 按标签筛选、多选批量导出或删除 | `tools/tagging/label_filter/label_filter_ui.py` |
| | 数据集标签提取 | `Web` | 递归汇总目录下全部 txt 标签，写成单个文本 | `tools/tagging/label_extractor/label_extractor.py` |
| 图片处理 | 图片缩放工具 | `GUI` | 批量压缩到指定文件大小 | `tools/image_processing/image_resizer/image_resizer.py` |
| | 图片过滤工具 | `GUI` | AI 按自定义条件 YES / NO 筛选 | `tools/image_processing/image_filter/main.py` |
| | 图片批量裁剪（网页版） | `Web` | 多比例裁剪、ZIP 导出、纯浏览器运行 | `tools/image_processing/image_crop/batch_image_crop_offline.html` |
| 视频处理 | 视频转图片 | `Web` | 逐帧导出 PNG 图片序列，支持单文件 / 文件夹 | `tools/video_processing/video_to_image/视频转图片.py` |
| | 视频拆分工具 | `Web` | 按秒切割并保留音频（ffmpeg 流复制） | `tools/video_processing/video_splitter/通用拆分视频.py` |
| | 视频时长扩充 | `Web` | 重复帧拉伸到目标时长（默认 5s / 16fps） | `tools/video_processing/video_extender/扩充视频时长.py` |
| | 批量修改帧率 | `Web` | ffmpeg 批量改 FPS，原地替换 | `tools/video_processing/frame_rate_changer/frame_rate_changer.py` |
| 配对工具 | 图片配对工具（WebUI） | `Web` | 双面板对照浏览、标记、一键自动配对、裁剪与批量导出 | `tools/pairing/image_pairing/main.py` |
| | 相似度配对工具 | `GUI` | 2D 哈希 + NCC 自动找同源图 | `tools/pairing/similarity_pairing/main.py` |
| 格式转换 | 全能媒体转换器 | `GUI` | 图片 / 视频 / 音频互转、视频转 GIF | `tools/media_conversion/media_converter/transform.py` |
| | 改音频文件后缀 | `Web` | `.kgm.flac` 批量改名为 `.kgm` | `tools/media_conversion/music_kmg/music_kmg.py` |
| 文件处理 | 文件夹批处理工具 | `GUI` | 拆分 / 展平 / 打乱（图片与标签同组） | `tools/file_operations/folder_batch/folder_batch.py` |
| | 批量改文件名 | `Web` | 删除文件名中的指定后缀，可自定义列表 | `tools/file_operations/batch_rename/batch_rename.py` |
| | TXT 逗号分隔转换 | `Web` | 中文逗号转英文并去空格 | `tools/file_operations/txt_formatter/txt_formatter.py` |
| | 硬链接去重瘦身 | `CLI` | SHA-256 相同图片合并为硬链接，可还原 | `tools/file_operations/hardlink_dedup/hardlink_dedup.py` |
| | 原图统一库迁移 | `CLI` | control 原图收进原图库并硬链接回原位置 | `tools/file_operations/control_pool/control_pool_migrate.py` |
| 文档处理 | PDF 转图片工具 | `GUI` | PDF 每页转 PNG / JPG / WEBP | `tools/document_processing/pdf_to_image/pdf_to_image.py` |
| 音频工具 | 多段音频拼接 | `GUI` | 多段音频按名称 / 时间排序合并 | `tools/audio/audio_merger/audio_merger_gui.py` |
| ComfyUI AI 工具 | 批量动漫转写实（网页控制台） | `CLI` | 批处理参数、任务控制、对比浏览、重生成（控制台启动） | `tools/comfyui/batch_anime2real_viewer.py` |
| | 批量图片放大（SeedVR2） | `GUI` | SeedVR2 批量放大，断点续跑 | `tools/comfyui/batch_image_upscale.py` |
| | 提示词提取 | `Web` | 从 PNG / 视频元数据反查工作流提示词 | `tools/comfyui/提示词提取.py` |
| | 插帧工具 | `CLI` | ComfyUI VHS 节点视频插帧 | `tools/comfyui/插帧.py` |

---

## 工具详解

### 打标与标签

数据生产的核心链路：**打标 → 预览核对 → 词频 / 批量修改 → 过滤筛除 → 汇总**。标签写在图片 / 视频**同名的 `.txt`** 中。

#### 图片打标器（WebUI）

`tools/tagging/image_tagger/` · Flask + 原生 JS · 默认 `http://127.0.0.1:8766/`（`--port / --host / --no-browser`）

浏览器内的打标工作台，图片与同名 `.txt` 始终留在原目录。

- **图库**：自然排序、两列 / 紧凑三列、搜索与已打标筛选；`Ctrl+单击` 逐个多选、`Shift+单击` 连续范围、`Ctrl+A` 选中当前筛选结果
- **标签 dock**：chips 就地编辑、拖拽重排、`×` 移除；支持一次粘贴多个标签（逗号 / 换行分隔），输入时提示图库已有标签；修改即时串行保存
- **多选批量**：选中 ≥ 2 张时切换为批量操作条——统一添加标签、套用预设组、批量 AI 生成、批量删除
- **AI 提示词**：兼容任意 OpenAI 格式 `/v1` 服务（长边 ≤1024 的 base64 输入），后台任务可看进度、当前文件与日志；`think` 清理、过滤词 / 过短 / 过长自动重试最多 10 次
- **统计与预设**：右栏按范围（当前图片 / 已选 / 全库只读）显示标签统计；预设组卡片一键整组套用
- **整理**：导出为「复制 + 改名」（前缀 + 起始编号 + 可选打乱）、三阶段安全重命名（失败自动回滚）、二次确认删除
- **配置与数据**：`code/config.ini`（`[OLLAMA]`、`[PROMPTS]`、`[FILTER_WORDS]`、`[MAX_CAPTION_LENGTH]`，命名配置以 `named-*` 存回同一文件）；运行期 `code/presets.json`、`code/workspace_state.json`、`.cache/image_tagger/thumbs/`（缩略图缓存，可删）

#### 视频打标器

`tools/tagging/video_tagger/` · Tkinter（详见该目录 `README.md`）

帧级视频标注：空格播放 / 暂停，`A` / `D` 设起止帧，输入标签添加标记；支持手动与 AI 生成两类预设标签、自动分段识别、批量重新生成、导出 mp4 + txt。AI 提示词独立存放在 `code/video_prompt.txt`，配置在 `code/config.ini`。

#### 标签预览管理器

`tools/tagging/label_manager/` · PyQt5

图片与视频混合浏览、标签查看与编辑的轻量核对工具：递归加载图片 + 视频、上下切换自动保存、双击确认删除（同时删关联标签）、QTimer 播放与进度条拖拽、**动画 WebP 完整播放**；自动查找 / 创建 `.txt / .xml / .json / .csv` 标签并提示保存状态。

#### 词频统计工具

`tools/tagging/word_frequency/` · Tkinter

加载数据集全部标签做词频排序，定位高频 / 异常标签；支持搜索、批量替换、删除，并可调用视觉模型对选中图片**重新生成标签**。

#### 图片视频标签过滤

`tools/tagging/label_filter/` · PyQt5

源文件夹 ↔ 目标文件夹双面板手动筛图：缩略图异步生成（视频取首帧封面）、逐张预览、复制到目标（自动带上同名 `.txt`）、双击确认删除当前媒体、内嵌视频播放与进度拖拽。

#### 数据集标签提取

`tools/tagging/label_extractor/label_extractor.py` · Web 工具（启动器内 `/t/label_extract`）

在工具页填入**源文件夹**与**目标文件夹**（目标不存在会自动创建），递归收集源目录下所有 `.txt` 标签内容，按顺序合并写入 `extracted_content_<时间戳>.txt`，每个文件内容后空两行，完成后页面直接给出结果统计与文本预览。原脚本仍可单独在命令行运行。

### 图片处理

#### 图片缩放工具

`tools/image_processing/image_resizer/` · PyQt5

拖拽文件夹导入，把图片批量压到指定文件大小以下（不达标时自动降级）：

| 格式 | 策略 |
|------|------|
| JPEG | 二分搜索 `quality`（10–100）；`quality ≤ 15` 仍超标则继续缩小尺寸 |
| PNG | 二分搜索 `compress_level`（1–9） |
| WebP | `quality` 二分 + `method=2` |

支持覆盖原图或输出到指定目录，逐文件结果列表（✓ / ⏭ / ✗），重名自动加序号。

#### 图片过滤工具（AI 筛选）

`tools/image_processing/image_filter/main.py` · Tkinter + tkinterdnd2

用一句话描述条件（如"画面中有水印""人物是正面"），由视觉模型逐张判断 **是 / 不是**：预设条件 + 自定义条件、异步批量判定、进度与实时日志、结果着色、手动确认覆盖、"全部导出确认项"批量复制。配置 `config.ini` 的 `[MODEL]` 与 `[FILTER]` 段。

#### 图片批量裁剪（网页版）

`tools/image_processing/image_crop/batch_image_crop_offline.html` · 单文件网页

双击或从启动器打开即可，无需安装依赖，图片只在本机浏览器内处理。

| 能力 | 说明 |
|------|------|
| 比例 | 自由 / 1:1 / 4:3 / 3:4 / 16:9 / 9:16 / 3:2 / 2:3 / 4:5 / 1.91:1 |
| 形状 | 矩形 / 圆形 / 圆角（半径可调） |
| 模式 | 统一裁剪（同一区域套用到全部）或逐张手动裁剪 |
| 输出 | JPEG / PNG / WebP，文件名模板支持原名、序号、宽、高、日期；ZIP 打包下载 |
| 界面 | 明暗主题切换，实时输出预览 |

> ZIP 打包使用 CDN 上的 JSZip：完全离线首次打开时裁剪仍可用，但"打包下载"会提示库未加载。

### 视频处理

四个工具均已 **Web 化**：在启动器卡片点 **打开** 进入 `/t/<id>` 工具页（同标签页跳转），路径可用文本框直接粘贴或点按钮弹 Windows 系统对话框选择；提交后任务在启动器后台线程执行，实时显示进度条、当前步骤与日志，可随时「取消任务」，完成后给出结果摘要。原脚本保持未改动，仍可在命令行独立运行。

| 工具 | 参数 | 功能 |
|------|------|------|
| 视频转图片 | 视频或文件夹路径、每秒张数（默认 1）、输出文件夹名（默认 `extracted_frames`） | OpenCV 逐帧导出 PNG 序列（`<原名>_<六位编号>.png`）；单文件输出到视频同级目录，文件夹模式按视频顺序处理（每个视频预留 100000 编号空间） |
| 视频拆分工具 | 视频文件路径、分割间隔秒数 | 按秒切分为 `<原名>_segments/<原名>_part_001.mp4` 等片段，保留音频（ffmpeg `-c copy` 流复制，不重新编码） |
| 视频时长扩充 | 视频文件夹路径（递归）、目标帧率（默认 16）、目标时长（默认 5 秒） | 对时长不足的视频通过重复帧拉伸到目标时长并统一帧率，**原地替换原文件**；已够长的视频跳过；逐条列出处理 / 跳过 / 失败数量 |
| 批量修改帧率 | 视频文件夹路径（当前层级）、目标帧率（默认 30） | ffmpeg `fps` 滤镜批量改帧率，音频流直接复制；**成功后原地替换原文件**，失败自动清理临时文件 |

### 配对工具

#### 图片配对工具（WebUI）

`tools/pairing/image_pairing/` · FastAPI + uvicorn + 原生 JS · 默认 `http://127.0.0.1:8767/`（`--port / --host / --no-browser`，也可双击 `启动图片配对工具.bat`）

浏览器里的双面板配对工作台（暖纸色 / 深色两套主题）：左侧对照图、右侧目标图，逐张核对、标记并导出。原 Tkinter 版已移除，界面与打标器、漫转写实控制台保持同一套设计语言。

- **打开**：左右面板头部的文件夹按钮（弹 Windows 原生对话框），也可点铅笔手动粘贴路径；smart 识别同一文件夹里的 `N_start.* / N_end.*` 命名或 `control/ + target/` 子目录时自动双填两侧，否则只加载到当前一侧；顶栏左侧的文件夹按钮（或铅笔）设置导出文件夹
- **拖放打开**：整个窗口都接受拖放，悬停时显示全屏拖放提示并高亮目标面板（拖到左侧预览 → 左栏、右侧预览 → 右栏、其他位置 → 自动识别）。拖入路径文字或 `file:///…` 链接（可带引号）直接打开；直接从资源管理器拖入文件夹 / 文件时，浏览器出于安全限制只给名字，本地服务会按名称**自动定位并直接打开**——先在已打开面板、导出目录的父 / 祖父 / 同级目录里找同名文件夹，没命中再有界扫描本机固定盘（限制深度、约 3.5 秒预算，跳过系统目录、`AppData`、`node_modules`、`.git` 等；环境变量 `IMAGE_PAIRING_EXTRA_ROOTS` 可用 `;` 追加优先扫描的根目录），找到后提示「已自动定位文件夹「xxx」：<完整路径>」；只有确实找不到时才会自动弹出 Windows 文件夹选择窗口（已定位到最接近的目录，直接选中即可，不用输入路径），取消则放弃打开
- **浏览**：右侧竖排按钮「上一张 / 下一张」同步切换两侧（各侧各有一组 刷新 / 上一张 / 下一张），都到头时提示无变化；「乱序读取」默认沿用漫转写实最近一次的乱序设置，开启后右栏按左栏顺序对齐；预览支持滚轮围绕光标缩放 10%–500%、拖拽平移、双击复位，相邻图片预取；缩略图由后端 LRU 缓存（256 MB）
- **列表与对齐**：点击任一行，另一侧按 同名 → 同主文件名 → `N_start↔N_end` 自动对齐；状态栏显示当前序号 / 分辨率 / 大小
- **标记**：`←` 标记 / `→` 取消（橙色高亮，已导出的配对显示绿色，图例见列表顶部）
- **对比模式**：「对比模式」按钮或 `Tab` 全屏后把左右图叠加在同一块画布，红线中线跟随鼠标拖拽，`Shift+←/→` 每次 ±3% 微调；对比模式下 `Tab` 不生效，`Esc` 或「退出对比」返回
- **全屏**：`Tab` 隐藏顶栏、列表、状态栏，只保留左右预览与最小提示
- **删除与覆盖**：`Backspace` 两次确认同步删除当前左右两张图（一并清理同名 `.txt`；start/end 共用的 `N.txt` 仅当另一侧图片也已不存在时才删）；面板 🗑 可只删单侧；「左图覆盖右图」二次确认后把左图写入右侧原路径
- **导出当前配对**：顶栏「导出配对」
  - 未勾选「导出时询问处理选项」：直接复制原图。start/end 格式按下一个空闲序号写成 `N_start / N_end`（保留源扩展名）并复制共用 `N.txt`；control/target 格式左右同名保留原名、否则写成 `pair_NNN`（并复制源 TXT）。导出后按钮置灰，切换图片后可再次导出
  - 勾选后弹出 **导出配置** 对话框，全部选项保留：
    - 图片尺寸处理：`调整为两者中较小的宽高值` / `转为 1:1 正方形（裁剪，横图居中，竖图可选上 / 中 / 下）` / `转为 1:1 正方形（白色背景填充）` / `统一调整为指定分辨率（直接缩放）`
    - 输出分辨率：自定义 宽 × 高（留空沿用处理后的原始尺寸；只填一半或非正整数会提示并阻止提交）
    - 文件命名方式：start/end 模式两两命名 `N_start / N_end`，可填 **TXT 内容** 写入 `N.txt`（留空则复制源文件夹的 `N.txt`）；control/target 模式可选 保留原始文件名（统一 `.png`）或 按序号重命名 `pair_001.png…`
    - 裁剪区域：勾选「使用手动裁剪区域」后点「设置区域」在左侧当前图上框选——拖拽移动、拉四角缩放、比例预设 `1:1 / 4:3 / 16:9 / 3:2 / 9:16` 或自定义「宽:高」，按相同比例应用到两张图
    - 数据增强：每个图片对导出 4 个旋转版本（0° / 90° / 180° / 270°，文件名加 `_r90 / _r180 / _r270` 后缀）
    - 对话框底部实时显示「将导出 N 对图片」
- **一键自动配对**：扫描两侧文件夹（同名 stem 或 `N_start↔N_end` 数字配对，start/end 优先），弹出同一套导出配置，额外提供「仅导出已手动标记的配对」与「随机打乱顺序」（同时重排已有 `pair_` / `_rNNN` 文件及配套 TXT）；导出在后台线程池执行，页面显示进度条、进度弹窗（当前步骤 / 成功失败计数），完成后弹出结果摘要（成功 / 失败数量与输出目录）
- **配对预览拼接图**：开关「生成配对预览图」后，导出时把左右图横向拼接保存到 `配对预览/` 子目录（随旋转版本一起生成）
- **快捷键**：`Tab` 全屏 · `↑ / ↓` 同步切换（焦点在列表时只移动该侧并自动对齐另一侧）· `← / →` 标记 / 取消 · `Shift+←/→` 对比中线微调 · `Backspace` 同步删除（再按一次确认）· `Esc` 关闭对话框 / 退出全屏；右上角键盘图标可随时查看快捷键表
- **偏好与退出**：开关偏好（start/end 命名、导出时询问、生成配对预览）与主题保存在浏览器 `localStorage`；右上角 ⏻ 二次确认后停止本地服务

#### 相似度配对工具

`tools/pairing/similarity_pairing/main.py` · Tkinter + tkinterdnd2

在海量图片中为每张左图找出内容相近的右图（典型场景：动漫原图 → 真人写实图），支持一对多。

- **匹配算法**：粗筛用 2D dHash + DCT pHash 汉明距离 + HSV 直方图卡方距离（全向量化）；精排用灰度梯度幅值 NCC，只对 Top 候选计算
- **性能**：右图集合索引一次后逐张查询（毫秒级），特征缓存到 `.cache/`，重复运行秒出
- **去重**：左侧多文件夹可先按 dHash 严格去重并另存，避免硬线条图重复参与
- **导出**：一对多复制（左图按匹配数量复制、右图逐张复制）并写出 `pairs.csv` 清单

### 格式转换

#### 全能媒体转换器

`tools/media_conversion/media_converter/transform.py` · Tkinter

批量转换图片 / 视频 / 音频，或把视频转成 GIF：图片走 Pillow + OpenCV 双路径；视频 ffmpeg 优先、OpenCV 兜底，GIF 可设帧率与宽高；音频支持 mp3 / wav / flac / aac / ogg；`ThreadPoolExecutor(4)` 并行帧处理，带进度与日志面板。

#### 改音频文件后缀

`tools/media_conversion/music_kmg/music_kmg.py` · Web 工具（`/t/audio_ext`）

选目录后扫描当前层级下所有 `.kgm.flac` 文件，批量重命名为 `.kgm`；页面实时列出每个文件的重命名日志与成功 / 失败统计。

### 文件处理

#### 文件夹批处理工具

`tools/file_operations/folder_batch/folder_batch.py` · PyQt5 · 3 个 Tab

| Tab | 功能 |
|-----|------|
| 拆分 | 按每文件夹文件数拆分为多个子文件夹，`image_001.jpg ↔ image_001.txt` 始终同组 |
| 展平 | 递归把子目录文件移到根目录 |
| 打乱 | 三阶段重命名（原名 → 临时 → 最终）随机改名，防冲突 |

后台 `ProcessingWorker(QThread)` 执行，进度信号驱动界面。

#### 批量改文件名

`tools/file_operations/batch_rename/batch_rename.py` · Web 工具（`/t/batch_rename`）

删除文件名中的特定后缀（默认 `_real` / `_fake` / `_hd` / `_sd`，可在页面用逗号或空格自定义列表），只处理当前层级文件，目标文件名已存在时自动跳过并记入日志。

#### TXT 逗号分隔转换

`tools/file_operations/txt_formatter/txt_formatter.py` · Web 工具（`/t/txt_formatter`）

把目录内所有 `.txt` 的中文逗号 `，` 换成英文 `,`，并删除全部空格，用于统一标签分隔符；以 UTF-8 原地写回，只处理当前层级。

#### 硬链接去重瘦身

`tools/file_operations/hardlink_dedup/hardlink_dedup.py`

同一份图片数据只保留一个真实副本，其余路径变成硬链接，**不复制、不删除内容**。

```bash
python hardlink_dedup.py "J:\save\test"                    # 预览报告
python hardlink_dedup.py "J:\save\test" --apply             # 真正执行
python hardlink_dedup.py --restore "...\_hardlink_dedup\manifest-20261207-190000.json"
```

- 默认只预览，加 `--apply` 或交互确认才动文件
- 只合并**完整 SHA-256 校验相同**的文件；每个替换都是"建临时硬链接 → 原子替换"
- 每次执行在扫描根目录写 `_hardlink_dedup/manifest-*.json`，可用 `--restore` 还原为独立文件
- 已在同一 inode 上的路径按一份物理数据统计；参数：`--jobs`、`--min-size`（默认 1 MiB）、`-y`
- 硬链接要求源与目标在**同一卷**，跨盘会退回复制或跳过

#### 原图统一库迁移

`tools/file_operations/control_pool/control_pool_migrate.py`

把已有输出任务里的 `control` 原图收进统一原图库，原位置替换为指向库的硬链接：同一张原图在磁盘上只存一份，多个任务共享。

```bash
python control_pool_migrate.py "J:\save\test"            # 预览
python control_pool_migrate.py "J:\save\test" --apply    # 执行
python control_pool_migrate.py --pool "D:\img_pool" "J:\save"
```

- 库内路径：`<库>/<哈希前2位>/<哈希>__<原文件名>`
- 库本身就是"是否已收录"的索引；默认库位置 `J:\save\control_pool`，可用 `--pool` 或环境变量 `ANIME2REAL_CONTROL_POOL` 覆盖
- 与硬链接去重相同的安全策略：预览优先、原子替换、只处理普通图片、每次写迁移报告

### 文档处理

#### PDF 转图片工具

`tools/document_processing/pdf_to_image/pdf_to_image.py` · Tkinter + PyMuPDF

单个 PDF 或整个文件夹批量处理，每页导出 PNG / JPG / WEBP / BMP，DPI（72–600）与 JPG 质量可调；加密 PDF 自动弹窗输入密码；多线程转换 + 进度显示。

### 音频工具

#### 多段音频拼接

`tools/audio/audio_merger/audio_merger_gui.py` · Tkinter

选择文件夹内多段音频合并为一条：按名称或修改时间排序，`ffprobe` 取时长、`ffmpeg concat` 合并，输出 mp3 / wav / flac / aac / m4a / ogg。

### ComfyUI AI 工具

所有工具通过 HTTP API 与本地 ComfyUI 服务通信（默认 `127.0.0.1:8188`），工作流 JSON 放在 `tools/comfyui/工作流/`。

#### 批量动漫转写实（网页控制台）

`tools/comfyui/batch_anime2real_viewer.py` · FastAPI + 原生 JS · 处理核心 `anime2real_core.py` · 默认 `http://127.0.0.1:8765`（接口文档 `/docs`）

局域网网页版批处理台：参数设置、任务控制、对比组浏览全部在浏览器完成，平板 / 手机连同一 Wi-Fi 即可访问。

| 能力 | 说明 |
|------|------|
| 批处理参数 | 输入 / 输出目录、提示词与预设、工作流、LoRA、步数、Checkpoint、缩放、分辨率、起始索引 |
| 附加文件夹队列 | 可附加多组「输入 + 输出」；前一组跑完自动接续下一组；空闲且当前任务已完成时，加入后自动开始 |
| 任务说明 | 每组输出目录自动生成 `task_info.json`，记录启动时间、参数、总数、ComfyUI 地址，改参数实时同步 |
| 运行控制 | 开始 / 暂停 / 继续 / 停止、进度条、实时日志、断点自动保存；ComfyUI 未连接时拒绝启动 |
| 进度预测 | 按同分辨率历史均值预测当前图完成时间，对比图上沿显示剩余秒数 |
| 对比浏览 | 实时双图、上一对 / 下一对、对比组抽屉（缩略图 + 搜索）；列表始终按生成顺序（旧 → 新） |
| 浏览目标 | 面板右上角在「预览自定义文件夹 ⇄ 回到输出」间切换，可直接拖入任意目录 |
| 即时预览 | 可选开关：新图出现即覆盖当前画面并插在当前预览图之后；关闭或切换目录恢复生成顺序 |
| 自动播放 | 填秒数（1–600，默认 5）自动按列表切下一张，`Esc` 停止；播放时暂停即时预览与删除 |
| 断点续跑 | 起始索引旁「自动定位」按已生成的最后一张之后继续，并报出缺口数量与索引 |
| 重生成 / 删除 | `空格` 重生成当前组（居中确认，插队到当前图片之后）；`Backspace` 删除当前对比组（只删该组 control / target，不动输入） |
| 全屏看图 | 双击任意预览图进入全屏，滚轮缩放、放大后拖动平移 |
| 文件夹选择 | 路径框、浏览面板、画面都能接住拖入的文件夹；找不到时提示「资源管理器 Ctrl+C → 页面 Ctrl+V」 |
| 远程省流 | 非本机访问自动关闭历史浏览与缩略图，仅保留控制台、日志与实时预览 |
| 界面与键盘 | 暖纸色 / 炭黑双主题、`↑/↓` 切图、`Tab` 沉浸模式、`Ctrl+B` 收放控制面板、`Esc` 退出 |

**目录约定**

```
<输出文件夹>/control/<原名>             原图（指向统一原图库的硬链接）
<输出文件夹>/target/<主文件名>.<扩展名>  ComfyUI 生成结果（原样字节写入）
```

- 写入采用 `.part` 临时文件 + 原子替换；预览图加载失败自动退避重试
- 图片 URL 带 `mtime` 与 7 天 `private, immutable` 缓存

**启动参数**

```bash
python batch_anime2real_viewer.py --port 8765 --comfy 127.0.0.1:8188
# --host 127.0.0.1   仅本机访问
# --no-browser       不自动打开浏览器
# --http-log         输出每个 HTTP 请求（默认关闭）
```

**状态文件**：`batch_anime2real_state.json`（全部参数 + 断点）、`prompt_presets.json`（提示词预设）、`viewer_state.json`（上次浏览目录），均已从版本库排除。

#### 批量图片放大（SeedVR2）

`tools/comfyui/batch_image_upscale.py` · Tkinter GUI

调用 SeedVR2 工作流（`工作流/seedvr2uoscale.json`）批量放大图片，可配置 seed、`max_resolution`、`min_resolution`、`longer_edge`、DiT / VAE 模型，支持暂停 / 继续 / 停止与起始索引续跑。

#### 插帧工具

`tools/comfyui/插帧.py`

选择输入 / 输出文件夹后，用 `工作流/视频插帧.json` 逐条排队处理视频，输出到 ComfyUI 默认目录或指定目录。

#### 提示词提取

`tools/comfyui/提示词提取.py` · Web 工具（`/t/prompt_extract`）

从 ComfyUI 产物中反查提示词：PNG 读取 `Image.info["prompt"]`（节点 113 `CLIPTextEncode`），视频经 ffprobe 读 metadata comment 里的 workflow；工具页可填输入 / 输出文件夹并选择「全部 / 仅图片 / 仅视频」，递归扫描后将提示词写入输出目录的同名 `.txt` 并复制原文件，实时显示进度、日志与提取数量。

---

## 配置与数据

| 文件 | 位置 | 作用 |
|------|------|------|
| 图片打标器配置 | `tools/tagging/image_tagger/code/config.ini` | 模型 API、提示词模板、过滤词、长度上限；命名配置存于同一文件 |
| 图片打标器预设组 / 会话 | `tools/tagging/image_tagger/code/presets.json` · `workspace_state.json` | 预设标签组、上次打开的文件夹与最近记录（运行期自动生成） |
| 图片配对工具界面偏好 | 浏览器 `localStorage`（`ip.prefs` · `ip.theme`） | 导出开关、命名 / 预览偏好与主题，只存在本机浏览器（清除站点数据即重置） |
| 视频打标器配置 | `tools/tagging/video_tagger/code/config.ini` | 模型、帧率、采样帧数、窗口尺寸、过滤词 |
| 视频 AI 提示词 | `tools/tagging/video_tagger/code/video_prompt.txt` | 独立外部提示词，可在配置窗口编辑 |
| 图片筛选配置 | `tools/image_processing/image_filter/config.ini` | 视觉模型与筛选参数 |
| 漫转写实状态 | `tools/comfyui/batch_anime2real_state.json` | 界面参数 + 断点（原子写入） |
| 提示词预设 | `tools/comfyui/prompt_presets.json` | 保存的提示词方案 |
| 浏览状态 | `tools/comfyui/viewer_state.json` | 上次浏览的对比图目录与形态 |
| 启动次数 | `launcher_usage.json` | 启动器卡片排序依据（可删） |
| 相似度特征缓存 | `tools/pairing/similarity_pairing/.cache/` | 图像特征索引，加速重复比对 |
| 派生缓存 | `.cache/` | 缩略图等运行期缓存 |

**数据约定**

- **标签与媒体同名**：`xxx.jpg` ↔ `xxx.txt`。打标器、预览器、过滤器、拆分 / 展平、去重都依赖这一约定，移动文件时必须成对处理。
- **只追加不重排**：漫转写实对比组按固定哈希顺序浏览，重生成不会改变列表位置。
- **可还原**：硬链接去重和原图库迁移都会留 manifest / 迁移报告，操作可回退。
- **不入库**：媒体文件、运行时状态、`.cache/`、`.workbuddy/` 已在 `.gitignore` 中排除。

---

## 项目结构

```
Ai_visual_processing_tools/
├── toolkit_launcher.py                 # 统一启动器 WebUI 入口（9 分类 / 28 工具）
├── launcher/                           # 统一启动器（FastAPI + uvicorn + 原生 JS）
│   ├── server.py  config.py            # FastAPI 服务与启动 / Web 工具 / 任务 / 对话框 API · 工具清单与路径
│   ├── jobs.py  output.py              # 后台任务（进度 / 日志 / 取消）· stdout/stderr 与 logging 按线程分流捕获
│   ├── webtools/                       # 9 个无状态工具的 Web 适配（base.py + 每工具一个适配模块，复用原脚本）
│   └── webui/                          # 启动器 index.html / style.css / app.js / theme.js + 工具页 tool.html / tool.css / tool.js
├── 启动工具集.bat                       # Windows 一键启动
├── pyproject.toml / uv.lock            # uv 依赖定义
├── requirements.txt                    # pip 依赖清单（与 pyproject 保持一致）
├── README.html                         # README 的 HTML 导出
└── tools/
    ├── tagging/                        # 打标与标签
    │   ├── image_tagger/               # 图片打标器（WebUI：Flask + 原生 JS）
    │   │   ├── main.py  server.py       # 入口 / Flask 服务与 REST API
    │   │   ├── core/                   # 工作区文件操作、AI 提示词、配置读写
    │   │   ├── webui/                  # 单页前端 index.html / style.css / app.js
    │   │   ├── code/                   # config.ini（+ 运行期 presets.json / workspace_state.json）
    │   │   └── 启动打标器.bat
    │   ├── video_tagger/               # 视频打标器（Tkinter）
    │   ├── label_manager/              # 标签预览管理器（PyQt5 Mixin）
    │   ├── word_frequency/             # 词频统计
    │   ├── label_filter/               # 图片视频手动过滤
    │   └── label_extractor/            # 数据集标签提取
    ├── image_processing/
    │   ├── image_resizer/              # 压缩到目标体积
    │   ├── image_filter/               # AI 条件筛选
    │   └── image_crop/                 # 批量裁剪（单文件网页版）
    ├── video_processing/
    │   ├── video_to_image/             # 视频转图片
    │   ├── video_splitter/             # 按秒拆分
    │   ├── video_extender/             # 时长扩充
    │   └── frame_rate_changer/         # 批量改帧率
    ├── pairing/
    │   ├── image_pairing/              # 图片配对工具（WebUI：FastAPI + 原生 JS）
    │   │   ├── main.py  server.py       # 入口 / FastAPI 服务与 REST API
    │   │   ├── core/                   # session（会话状态）/ exporter（导出与自动配对）/ thumbs（缩略图缓存）/ resolver（拖入文件夹按名定位）
    │   │   ├── webui/                  # 单页前端 index.html / style.css / app.js / favicon.svg
    │   │   ├── config.py  utils.py      # 配置常量 · 纯 PIL 图像处理工具
    │   │   └── 启动图片配对工具.bat
    │   └── similarity_pairing/         # 双哈希 + NCC 自动配对
    ├── media_conversion/
    │   ├── media_converter/            # 图片/视频/音频/GIF 互转
    │   └── music_kmg/                  # .kgm.flac 后缀修正
    ├── file_operations/
    │   ├── folder_batch/               # 拆分 / 展平 / 打乱
    │   ├── batch_rename/               # 删除文件名后缀
    │   ├── txt_formatter/              # 逗号与空格清理
    │   ├── hardlink_dedup/             # 硬链接去重 + 还原
    │   └── control_pool/               # 原图统一库迁移
    ├── document_processing/
    │   └── pdf_to_image/               # PDF 转图片
    ├── audio/
    │   └── audio_merger/               # 多段音频拼接
    └── comfyui/
        ├── anime2real_core.py          # 漫转写实处理核心
        ├── batch_anime2real_viewer.py  # 网页控制台 + 对比查看器
        ├── webui/                      # 前端 HTML/CSS/JS
        ├── 工作流/                     # ComfyUI 工作流 JSON
        ├── batch_image_upscale.py      # SeedVR2 批量放大
        ├── 插帧.py                     # 视频插帧
        └── 提示词提取.py                # PNG/视频元数据反查提示词
```

---

## 技术栈

| 类别 | 技术 |
|------|------|
| **界面** | PyQt5（标签预览、手动过滤、缩放、文件夹批处理）、Tkinter（视频打标、相似度配对、AI 筛选、媒体转换、音频拼接、PDF、ComfyUI 放大）、Web（图片打标器 Flask + 原生 JS、图片配对工具 + 统一启动器 + ComfyUI 控制台 FastAPI + uvicorn + 原生 JS、批量裁剪网页版） |
| **AI** | OpenAI Python SDK（兼容 LM Studio / Ollama / vLLM / DeepSeek / SiliconCloud），视觉语言模型，base64 图片输入 |
| **图像** | Pillow（格式转换、缩放、裁剪、动画 WebP、dHash / pHash）、OpenCV（帧读写、BGR↔RGB、视频封面）、QImage / QPixmap 渲染 |
| **视频 / 音频** | OpenCV 帧处理 + ffmpeg / ffprobe（切割、改帧率、concat、音视频转换） |
| **并发** | `ThreadPoolExecutor`（批量 I/O、哈希、缩略图）、`threading.Thread`（Tk 不阻塞、启动器 Web 工具后台任务）、`QThread` + `pyqtSignal`（Qt 进度） |
| **配置** | configparser INI、JSON 预设与断点、外部 txt 提示词、浏览器 localStorage（界面偏好） |
| **环境** | uv（`pyproject.toml` + `uv.lock`），`pyqt5-qt5==5.15.2` 约束保证 Windows 有可用 wheel |

---

## 常见问题

**Q：视频类工具报 `ffmpeg 不是内部或外部命令`？**
把 ffmpeg 加入系统 `PATH`，或确认 `ffmpeg -version` 在终端可用。视频拆分、改帧率、音频拼接、媒体转换都依赖它；启动器里的视频 Web 工具（拆分 / 批量改帧率）在 PATH 找不到时会自动回退到 `imageio-ffmpeg` 自带的 ffmpeg 二进制。

**Q：启动器里 `WEB` 卡片和 `GUI` / `CLI` 卡片有什么区别？**
`WEB` 卡片分两种：**独立 WebUI**（图片打标器、图片配对工具）点击 **打开** 后拉起自己的本地服务并自动打开浏览器（独立控制台窗口，默认端口 8766 / 8767），关闭启动器页面不影响它们；**无状态 Web 工具**（跑一次就完事的纯脚本）点击 **打开** 在**同一标签页**进入 `/t/<id>` 工具页，任务在启动器后台线程执行，可看进度 / 日志、可取消、可复制结果，点左上角「工具箱」返回。`GUI` / `CLI` 是有状态桌面 / 命令行工具，仍在独立窗口或控制台运行。运行中的内嵌 Web 任务在退出启动器时会被取消，离开工具页前浏览器也会提示确认。

**Q：AI 打标 / 筛选一直失败或返回空？**
依次检查：`api_base_url` 是否带 `/v1`、服务是否已启动并加载视觉模型、`model_name` 与服务端一致、`api_key` 是否需要（本地服务常填 `ollama` / `EMPTY`）。配置页有"测试连接"可先验证。

**Q：中文路径读图失败？**
OpenCV 的 `imread` 在 Windows 下不支持非 ASCII 路径；现有工具已用 `np.fromfile` + `cv2.imdecode` 规避，自行写脚本时注意同样处理。

**Q：硬链接去重没有省出空间？**
硬链接只能在同一磁盘卷内生效，跨盘会退回复制或跳过；此外只合并 SHA-256 完全相同的文件，`--min-size` 默认过滤了 1 MiB 以下的小文件。

**Q：ComfyUI 控制台提示未连接？**
先启动 ComfyUI，确认端口（默认 8188）后用 `--comfy host:port` 指定；未连接时控制台会拒绝开始批处理。

**Q：启动器卡片顺序老在变？**
卡片按启动次数排序。删除 `launcher_usage.json` 即可恢复配置中的原始顺序。

**Q：拖拽文件夹没反应，只能用按钮选？**
缺 `tkinterdnd2`。该库缺失时工具不会报错，而是静默关闭拖拽；`uv sync` / `pip install -r requirements.txt` 装上后重启工具即可。

**Q：`uv sync` 之后环境里原来的 vllm / torch 不见了？**
`uv sync` 默认清理不在锁定清单里的包。已有环境（比如同时跑着本地模型服务）请用 `uv sync --inexact`，只补装、不删除。

**Q：网页版裁剪点"打包下载"没反应？**
ZIP 功能依赖 CDN 上的 JSZip，首次离线打开会加载失败。联网打开一次，或改用逐张下载。

---

## 旧路径对照

目录已从 `其他/` 平铺结构重构为 `tools/` 按用途分类，旧书签 / 脚本里的路径请按下表替换：

| 旧路径 | 新路径 |
|--------|--------|
| `pictures_mark_tool/` | `tools/tagging/image_tagger/` |
| `video_mark_tool/视频打标器/` | `tools/tagging/video_tagger/` |
| `其他/图像视频标签预览/` | `tools/tagging/label_manager/` |
| `其他/文件处理/图片视频标签过滤ui.py` | `tools/tagging/label_filter/label_filter_ui.py` |
| `其他/文件处理/数据集标签提取.py` | `tools/tagging/label_extractor/label_extractor.py` |
| `pictures_mark_tool/tool/词频统计/` | `tools/tagging/word_frequency/` |
| `其他/图片缩放/image_cropper.py` | `tools/image_processing/image_crop/batch_image_crop_offline.html`（改为网页版） |
| `其他/图片缩放/image_resizer.py` | `tools/image_processing/image_resizer/` |
| `其他/文件处理/配对工具/` | `tools/pairing/image_pairing/` |
| `其他/文件处理/文件夹通用处理_GUI.py` | `tools/file_operations/folder_batch/folder_batch.py` |
| `其他/文件处理/批量改文件名.py` | `tools/file_operations/batch_rename/batch_rename.py` |
| `其他/文件处理/txt改逗号.py` | `tools/file_operations/txt_formatter/txt_formatter.py` |
| `其他/文件处理/多段音频拼接/` | `tools/audio/audio_merger/` |
| `其他/格式转换/` | `tools/media_conversion/` + `tools/video_processing/video_to_image/` |
| `其他/comfyui/` | `tools/comfyui/` |
| `其他/tts/`、`其他/视频扩充/` | 已移除 / 并入 `tools/video_processing/video_extender/` |

---

<p align="center"><sub>最后更新：2026/12/25</sub></p>