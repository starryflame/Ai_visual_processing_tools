# AI 视觉处理工具集

面向 AI 训练数据生产的一站式工具箱：**打标 → 筛选 → 配对 → 转换 → 清洗 → ComfyUI 批处理**。
图片/视频的标注与 AI 提示词生成、相似图配对、批量格式处理、硬链接去重瘦身，全部集中在 `tools/` 下按用途分类，并可通过统一启动器一键打开。

[![Python](https://img.shields.io/badge/Python-3.11+-blue.svg)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/Platform-Windows-lightgrey.svg)](https://www.microsoft.com/windows)
[![Tools](https://img.shields.io/badge/Tools-28-brightgreen.svg)](#工具总览)
[![GUI](https://img.shields.io/badge/GUI-PyQt5%20%7C%20Tkinter%20%7C%20Web-orange.svg)](#技术栈)

---

## 目录

- [快速开始](#快速开始)
- [统一启动器](#统一启动器)
- [工具总览](#工具总览)
- [打标与标签](#打标与标签)
- [图片处理](#图片处理)
- [视频处理](#视频处理)
- [配对工具](#配对工具)
- [格式转换](#格式转换)
- [文件处理](#文件处理)
- [文档处理](#文档处理)
- [音频工具](#音频工具)
- [ComfyUI AI 工具](#comfyui-ai-工具)
- [配置与数据文件](#配置与数据文件)
- [项目结构](#项目结构)
- [技术栈](#技术栈)
- [常见问题](#常见问题)
- [旧路径对照](#旧路径对照)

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
# 以下任选其一
uv sync                            # 新建环境：按 pyproject.toml + uv.lock 装齐
uv sync --inexact                  # 已有环境：只补装，不清理手工装过的包
pip install -r requirements.txt    # 不使用 uv 时
```

> 依赖已按 `tools/` 下实际 import 收敛：OpenCV 用 `headless` 版，避免其自带 Qt 与 PyQt5 插件冲突（预览都在 Qt/Tk/浏览器里完成，不需要 cv2 窗口）；`tkinterdnd2` 提供拖拽导入，缺失时相关工具会静默降级为按钮选择。

### 启动

```bash
# 方式一：双击（Windows）
启动工具集.bat

# 方式二：命令行
python toolkit_launcher.py
```

批处理会先检查 `.venv\Scripts\python.exe` 是否存在，缺失时提示先执行 `uv sync`。

启动器本身也是网页应用：启动后在默认浏览器打开 `http://127.0.0.1:8770/`（可用 `--port` 指定端口，`--no-browser` 不自动开浏览器）。

### AI 功能依赖

打标、AI 图片筛选通过 **OpenAI 兼容接口** 调用视觉语言模型，支持 LM Studio / Ollama / vLLM / DeepSeek / SiliconCloud 等。需在对应工具的 `config.ini` 中填写 `api_base_url`、`api_key`、`model_name`，例如：

```ini
api_base_url = http://127.0.0.1:1234/v1   # 注意多数服务需要 /v1 后缀
api_key = ollama                           # 本地服务通常为 ollama 或 EMPTY
model_name = qwen/qwen3.5-27b
```

未配置 AI 服务时，标注、筛选、配对等工具的**手动功能仍可正常使用**。

---

## 统一启动器

`toolkit_launcher.py` — 浏览器 WebUI 启动器（Flask + 原生 JS，与图片打标器、漫转写实控制台同款暖纸色界面），把全部工具按用途分成 9 个分类，以卡片形式展示。启动后在默认浏览器打开 `http://127.0.0.1:8770/`，按 `Ctrl+C` 或网页右上角 ⏻ 退出。

| 特性 | 说明 |
|------|------|
| 界面 | 暖纸色 / 深色双主题（右上角切换），左侧分类导航 + 卡片网格，窄屏自适应 |
| 卡片布局 | 彩色图标 + 名称 + 描述 + 类型徽章 + 启动按钮，悬停上浮高亮，文件缺失的卡片自动置灰 |
| 搜索 | 顶部搜索框（按 `/` 聚焦）按工具名、描述、分类实时过滤 |
| 使用频次排序 | 记录每个工具的启动次数（`launcher_usage.json`），常用的分类与卡片自动靠前 |
| 类型徽章 | `WEB` / `GUI` / `CLI` 标识，一眼区分网页应用、图形界面与命令行工具 |
| 独立进程启动 | `subprocess.Popen` 拉起，GUI 工具用 `CREATE_NO_WINDOW`、CLI / 网页应用用 `CREATE_NEW_CONSOLE`，**关闭启动器页面不会连带结束已启动的工具** |
| 路径自适应 | 所有路径基于项目根目录解析，换盘符/换机器无需改代码 |
| 网页类工具 | 路径以 `.html` 结尾时直接用默认浏览器打开 |
| 退出 | 网页右上角 ⏻ 二次确认后停止本地服务；或在控制台窗口按 `Ctrl+C` / 关闭窗口 |

状态栏实时显示工具总数、GUI / 网页应用 / 命令行数量，搜索时追加当前可见数量。`launcher/` 目录下是 Flask 服务（`server.py`）、工具清单（`config.py`）与前端（`webui/`）。

---

## 工具总览

**共 28 个工具：13 个桌面 GUI + 2 个网页应用 + 13 个命令行脚本。**

| 分类 | 工具 | 类型 | 入口 |
|------|------|:----:|------|
| 打标 / 标签 | 图片打标器（WebUI） | 网页 | `tools/tagging/image_tagger/main.py` |
| | 视频打标器 | GUI | `tools/tagging/video_tagger/code/video_tagger.py` |
| | 标签预览管理器 | GUI | `tools/tagging/label_manager/pic_video_label_manager.py` |
| | 词频统计工具 | GUI | `tools/tagging/word_frequency/词频统计.py` |
| | 图片视频手动过滤 | GUI | `tools/tagging/label_filter/label_filter_ui.py` |
| | 数据集标签提取 | 脚本 | `tools/tagging/label_extractor/label_extractor.py` |
| 图片处理 | 图片缩放工具 | GUI | `tools/image_processing/image_resizer/image_resizer.py` |
| | 图片 AI 筛选 | GUI | `tools/image_processing/image_filter/main.py` |
| | 批量图片裁剪（网页版） | 网页 | `tools/image_processing/image_crop/batch_image_crop_offline.html` |
| 视频处理 | 视频转图片 | 脚本 | `tools/video_processing/video_to_image/视频转图片.py` |
| | 视频拆分工具 | 脚本 | `tools/video_processing/video_splitter/通用拆分视频.py` |
| | 视频时长扩充 | 脚本 | `tools/video_processing/video_extender/扩充视频时长.py` |
| | 批量修改帧率 | 脚本 | `tools/video_processing/frame_rate_changer/frame_rate_changer.py` |
| 配对工具 | 图片配对工具 | GUI | `tools/pairing/image_pairing/main.py` |
| | 相似度配对工具 | GUI | `tools/pairing/similarity_pairing/main.py` |
| 格式转换 | 全能媒体转换器 | GUI | `tools/media_conversion/media_converter/transform.py` |
| | 改音频文件后缀 | 脚本 | `tools/media_conversion/music_kmg/music_kmg.py` |
| 文件处理 | 文件夹批处理工具 | GUI | `tools/file_operations/folder_batch/folder_batch.py` |
| | 批量改文件名 | 脚本 | `tools/file_operations/batch_rename/batch_rename.py` |
| | TXT 逗号分隔转换 | 脚本 | `tools/file_operations/txt_formatter/txt_formatter.py` |
| | 硬链接去重瘦身 | 脚本 | `tools/file_operations/hardlink_dedup/hardlink_dedup.py` |
| | 原图统一库迁移 | 脚本 | `tools/file_operations/control_pool/control_pool_migrate.py` |
| 文档处理 | PDF 转图片工具 | GUI | `tools/document_processing/pdf_to_image/pdf_to_image.py` |
| 音频工具 | 多段音频拼接 | GUI | `tools/audio/audio_merger/audio_merger_gui.py` |
| ComfyUI | 批量动漫转写实（网页控制台） | 脚本 | `tools/comfyui/batch_anime2real_viewer.py` |
| | 批量图片放大（SeedVR2） | GUI | `tools/comfyui/batch_image_upscale.py` |
| | 插帧工具 | 脚本 | `tools/comfyui/插帧.py` |
| | 提示词提取 | 脚本 | `tools/comfyui/提示词提取.py` |

---

## 打标与标签

数据生产的核心链路：**打标 → 预览核对 → 词频/批量修改 → 过滤筛除 → 汇总**。所有工具共用一套约定：标签写在图片/视频**同名的 `.txt`** 文件中。

### 图片打标器

`tools/tagging/image_tagger/main.py` · 网页版（Flask + 原生 JS，浏览器内操作）

启动后在本机起一个轻量服务并自动打开浏览器（默认 `http://127.0.0.1:8766/`，端口被占用自动顺延；`--port / --host / --no-browser` 可调）。图片与同名 `.txt` 始终留在原目录，不做格式转换，标签只写同名 `.txt`。

| 模块 | 职责 |
|------|------|
| `main.py` | 入口：参数解析、自动选端口、启动 Flask 并打开浏览器 |
| `server.py` | Flask 服务与 REST API：工作区状态、文件夹浏览/定位、原图与 WebP 缩略图、标签保存与批量操作、预设组、导出/删除/打乱、配置与命名配置、AI 任务 |
| `core/workspace.py` | 工作区与文件约定：自然排序、标签解析归一化、标签保存与批量增删改、导出重命名（前缀+起始编号+可选打乱）、三阶段安全重命名、外部改动增量 `sync()` |
| `core/captioner.py` | AI 提示词：OpenAI 兼容接口（长边 ≤1024 的 base64 输入）、`think` 清理、过滤词/过短/过长自动重试最多 10 次、后台线程 `CaptionJob` 与取消 |
| `core/config_store.py` | 兼容读写 `config.ini`（`[OLLAMA] [PROMPTS] [FILTER_WORDS] [MAX_CAPTION_LENGTH]`）、命名配置、预设组 `presets.json`、会话状态 `workspace_state.json` |
| `webui/` | 单页前端（无构建）：`index.html` + `style.css`（浅/深主题，图库 / 舞台+标签 dock / 统计与预设三栏）+ `app.js` |
| `启动打标器.bat` | 优先用项目 `.venv` 启动，找不到时回退到 PATH 里的 `python` |

**交互要点**

- **图库**：自然排序卡片（两列 / 紧凑三列）、搜索与已打标筛选、悬停看标签；`Ctrl+单击` 逐个多选、`Shift+单击` 连续范围、`Ctrl+A` 选中当前筛选结果。
- **舞台**：深色预览区，`←/→` 或两侧箭头切换，点击图片或 `/`（灯箱内 `+ / - / 0`、双击缩放）放大查看。
- **标签 dock**：chips 点击就地编辑、拖拽重排、× 移除；输入框回车提交，支持一次粘贴多个（逗号/换行分隔），输入时提示图库已有标签（`↑/↓/Enter` 选择）；修改即时更新界面并按序串行保存。
- **多选批量条**：选中 ≥ 2 张时 dock 切换为批量操作条——统一添加标签、套用预设组、批量 AI 生成、批量删除，`Esc` 取消多选。
- **统计与预设**：右栏标签统计随范围（当前图片 / 已选 / 全库只读）变化，悬停行可一键补充、置顶、重命名、删除；预设组卡片点击即可整组套用（按「插入到开头 / 末尾」设置决定顺序）。
- **AI 提示词**：当前图片或已选图片批量反推，显示进度、当前文件、日志与停止；兼容任意 OpenAI 格式的 `/v1` 服务。
- **整理**：导出为「复制 + 改名」（不改原目录）；打乱文件名采用三阶段临时名重命名，失败自动回滚；删除为二次确认后的磁盘删除。
- **退出**：顶栏最右侧 ⏻ 按钮二次确认后停止本地服务，网页切换为「已退出」提示页；从启动器 / bat 启动时也会弹出带访问地址的控制台窗口，按 `Ctrl+C` 或直接关闭窗口同样可退出。

**配置与运行期数据**：`code/config.ini` 沿用 `[PROCESSING]`、`[OLLAMA]`（`api_base_url / api_key / model_name / max_tokens / temperature / top_p`）、`[PROMPTS]`、`[FILTER_WORDS]`、`[MAX_CAPTION_LENGTH]`，命名配置以 `named-*` section 存回同一文件；`code/presets.json`（预设组）、`code/workspace_state.json`（上次打开的文件夹与最近记录）、`.cache/image_tagger/thumbs/`（WebP 缩略图缓存，可随时删除）。

### 视频打标器

`tools/tagging/video_tagger/code/video_tagger.py` · Tkinter（详见该目录下 `README.md`）

帧级视频标注：空格播放/暂停、`A` / `D` 设起止帧、输入标签后添加标记；支持手动与 AI 生成两类预设标签、自动分段识别、批量重新生成。

| 模块 | 职责 |
|------|------|
| `video_processing.py` | 视频管理窗口、画布自适应缩放、`after()` 循环播放、多线程帧预处理、分辨率归一 |
| `ai_features.py` | `LLMClient` 封装，均匀采样最多 `max_sample_frames` 帧，多图输入，`think` 标签清理、过滤词与长度校验、最多 10 次重试 |
| `tag_management.py` | 标签增删改查、排除片段、导出 mp4 + txt、JSON 标记记录保存/加载 |
| `presets.py` · `ui_events.py` · `utils.py` | 预设标签（带缩略图）、快捷键与事件、进度条彩色片段标记绘制 |
| `config_window.py` | 可滚动配置编辑器，同时可编辑外部 `video_prompt.txt` |

**配置** `code/config.ini`：`[MODEL]`、`[VIDEO]`（默认导出帧率）、`[UI]`（窗口尺寸）、`[PROCESSING]`（`target_max_edge=720`、`max_sample_frames=30`、`target_frame_rate=16`、`segment_duration=5`、`image_max_size=720`）、`[FILTER_WORDS]`。AI 提示词独立存放在 `code/video_prompt.txt`。

### 标签预览管理器

`tools/tagging/label_manager/pic_video_label_manager.py` · PyQt5（Mixin 多继承）

图片与视频混合浏览、标签查看与编辑的轻量核对工具。

```python
VideoLabelManager(QMainWindow, UIComponentsMixin, MediaHandlerMixin,
                  VideoControllerMixin, LabelManagerMixin)
```

| Mixin | 职责 |
|-------|------|
| `UIComponentsMixin` | 布局（默认两列，`aspect_ratio < 0.8` 自动切竖屏三列）、拖拽提示 |
| `MediaHandlerMixin` | 递归加载图片+视频、上下切换自动保存、双击确认删除（同时删关联标签） |
| `VideoControllerMixin` | QTimer 播放、进度条拖拽、暂停切换、**动画 WebP 完整播放** |
| `LabelManagerMixin` | 查找 `.txt/.xml/.json/.csv` 标签，自动创建/保存，`● 未保存` / `✓ 已保存` 状态提示 |

### 词频统计工具

`tools/tagging/word_frequency/词频统计.py` · Tkinter

加载数据集的全部标签做 `Counter` 词频排序，定位高频/异常标签；支持搜索、批量替换、删除，并可调用视觉模型对选中图片**重新生成标签**（关键词与短标签过滤）。

### 图片视频手动过滤

`tools/tagging/label_filter/label_filter_ui.py` · PyQt5

源文件夹 ↔ 目标文件夹双面板手动筛图：缩略图异步生成（视频取首帧封面）、逐张预览、复制到目标（自动带上同名 `.txt`）、删除当前媒体（双击确认）、内嵌视频播放与进度拖拽。

### 数据集标签提取

`tools/tagging/label_extractor/label_extractor.py` · Tkinter 目录选择

递归收集源目录下所有 `.txt` 标签内容，合并写入 `extracted_content_<时间戳>.txt`，用于汇总标签集合。

---

## 图片处理

### 图片缩放工具（压缩到目标体积）

`tools/image_processing/image_resizer/image_resizer.py` · PyQt5

拖拽文件夹导入，把图片批量压到指定文件大小以下（不达标时自动降级）。

| 格式 | 策略 |
|------|------|
| JPEG | 二分搜索 `quality`（10–100）；`quality ≤ 15` 仍超标则继续缩小尺寸 |
| PNG | 二分搜索 `compress_level`（1–9） |
| WebP | `quality` 二分 + `method=2` |

支持覆盖原图或输出到指定目录，逐文件结果列表（✓ / ⏭ / ✗）与进度反馈，重名自动加序号。

### 图片 AI 筛选

`tools/image_processing/image_filter/main.py` · Tkinter + tkinterdnd2

用一句话描述条件（如"画面中有水印""人物是正面"），由视觉模型逐张判断 **是 / 不是**，列表中按结果着色，确认后批量导出。

- 预设条件下拉 + 自定义条件，`max_attempts` 次重试
- 异步批量判定，进度与实时日志
- 结果着色：YES / NO / 待判定 / 已手动确认 / 已复制
- "全部导出确认项"批量复制到导出目录，也可"手动确认复制"覆盖单张判断
- 配置 `config.ini`：`[MODEL]`（`api_base_url`、`model_name`、`max_new_tokens`、`temperature`、`top_p`）、`[FILTER]`（`image_max_size=1024`、`max_attempts=2`）

### 批量图片裁剪（网页版）

`tools/image_processing/image_crop/batch_image_crop_offline.html` · 单文件 HTML，浏览器内运行

双击或从启动器打开即可，无需安装依赖，图片只在本机浏览器内处理。

| 能力 | 说明 |
|------|------|
| 导入 | 拖拽多张图片或点击选择 |
| 比例 | 自由 / 1:1 / 4:3 / 3:4 / 16:9 / 9:16 / 3:2 / 2:3 / 4:5 / 1.91:1（社交媒体预设） |
| 形状 | 矩形 / 圆形 / 圆角（圆角半径可调） |
| 模式 | 统一裁剪（同一区域套用到全部图片）或逐张手动裁剪，支持宽度/高度保留比例 |
| 输出 | JPEG / PNG / WebP，文件名模板支持原名、序号、宽、高、日期 |
| 导出 | 浏览器内打包 ZIP 下载 |
| 界面 | 明暗主题切换，实时输出预览 |

> ZIP 打包使用 CDN 上的 JSZip：完全离线首次打开时裁剪仍可用，但"打包下载"会提示库未加载。

---

## 视频处理

均为交互式脚本，从启动器打开会带独立控制台窗口。

| 工具 | 交互方式 | 功能 |
|------|----------|------|
| 视频转图片 | 依次输入路径 / 每秒帧数 / 输出目录 / 线程数 | OpenCV 逐帧导出图片序列，支持单文件与文件夹批量，tqdm 进度，中文路径编码处理 |
| 视频拆分工具 | 输入视频路径 + 间隔秒数 | 按秒切分为 `<原名>_segments/` 下的多个片段，保留音频，ffmpeg 快速切割 |
| 视频时长扩充 | 输入文件夹路径 | 通过帧重复把短视频拉伸到 5 秒（16fps），帧数不足时补最后一帧 |
| 批量修改帧率 | 输入文件夹（或命令行传参）+ 目标帧率 | ffmpeg `fps` 滤镜批量改帧率（默认 30），音频流直接复制；**成功后原地替换原文件**，执行前有确认提示 |

---

## 配对工具

两个工具面向不同任务：**图片配对**解决"左边这张对应右边哪张"的人工/浏览配对；**相似度配对**解决"海量图里自动找同源图"的批量检索。

### 图片配对工具

`tools/pairing/image_pairing/main.py` · Tkinter + tkinterdnd2

三列布局（左图 / 控制区 / 右图），拖拽导入两侧文件夹，逐张比对并标记配对。

| 能力 | 说明 |
|------|------|
| 浏览 | `↑`/`↓` 同步上一张/下一张，滚轮缩放 10%–500%，双线程池缩略图（紧急加载 + 后台预取），JPEG draft 降采样 |
| 标记 | `←` 标记 / `→` 取消（橙色高亮），`Backspace` 两次确认删除当前配对 |
| 对比模式 | `Tab` 全屏，中线跟随鼠标，`Shift+←`/`→` 微调中线 |
| 读图顺序 | "乱序读取"默认沿用漫转写实最近一次的乱序设置，保证两边顺序一致 |
| 导出尺寸 | 较小编号 / 1:1 裁剪（竖图上/下、横图居中等方向可选）/ 白色背景填充为正方形 / 指定分辨率 |
| 其他导出 | 随机打乱、每对导出 0°/90°/180°/270° 四个旋转版本、重命名为 `pair_001` 格式、同步复制同名 TXT、仅导出已标记配对 |
| 兼容格式 | 可直接导出 `start/end` 目录结构，供训练脚本按目录配对读取 |

### 相似度配对工具

`tools/pairing/similarity_pairing/main.py` · Tkinter + tkinterdnd2

在大批量图片中为每张左图找出内容相近的右图（典型场景：动漫原图 → 真人写实图），支持一图多匹配。

| 能力 | 说明 |
|------|------|
| 匹配算法 | 粗筛：2D dHash + DCT pHash 汉明距离 + HSV 直方图卡方距离（全向量化）；精排：灰度梯度幅值 NCC，只对 Top 候选计算 |
| 性能 | 右图集合索引一次后逐张查询（毫秒级），特征缓存到 `.cache/`，重复运行秒出 |
| 去重 | 左侧多文件夹可先按 dHash 严格去重并另存，避免硬线条图重复参与 |
| 阈值 | 界面可调匹配阈值，低于下限不展示 |
| 导出 | 一对多：左图按匹配数量复制、右图逐张复制，并写出 `pairs.csv` 清单 |

---

## 格式转换

### 全能媒体转换器

`tools/media_conversion/media_converter/transform.py` · Tkinter

批量转换图片 / 视频 / 音频，或把视频转成 GIF。

- 图片：Pillow + OpenCV 双路径，支持常见位图格式互转
- 视频：ffmpeg 优先，GIF 输出可设帧率与宽高，OpenCV 帧处理兜底
- 音频：mp3 / wav / flac / aac / ogg
- `ThreadPoolExecutor(4)` 并行帧处理，进度与日志面板

### 改音频文件后缀

`tools/media_conversion/music_kmg/music_kmg.py`

扫描目录下 `.kgm.flac` 文件，批量重命名为 `.kgm`（可命令行传目录，否则交互输入）。

---

## 文件处理

### 文件夹批处理工具

`tools/file_operations/folder_batch/folder_batch.py` · PyQt5 · 3 个 Tab

| Tab | 功能 |
|-----|------|
| 拆分 | 按每文件夹文件数拆分为多个子文件夹，`image_001.jpg ↔ image_001.txt` 始终同组 |
| 展平 | 递归把子目录文件移到根目录 |
| 打乱 | 三阶段重命名（原名→临时→最终）随机改名，防冲突 |

后台 `ProcessingWorker(QThread)` 执行，进度信号驱动界面，不卡死。

### 批量改文件名

`tools/file_operations/batch_rename/batch_rename.py`

删除文件名中的特定后缀（默认 `_real` / `_fake` / `_hd` / `_sd`，可扩展），只处理当前层级文件。

### TXT 逗号分隔转换

`tools/file_operations/txt_formatter/txt_formatter.py`

把目录内所有 `.txt` 的中文逗号 `，` 换成英文 `,`，并删除全部空格，用于统一标签分隔符。

### 硬链接去重瘦身

`tools/file_operations/hardlink_dedup/hardlink_dedup.py`

同一份图片数据只保留一个真实副本，其余路径变成硬链接，**不复制、不删除内容**。

```bash
python hardlink_dedup.py "J:\save\test"                    # 预览报告
python hardlink_dedup.py "J:\save\test" --apply             # 真正执行
python hardlink_dedup.py --restore "...\_hardlink_dedup\manifest-20261207-190000.json"
```

安全设计：

- 默认只预览，加 `--apply` 或交互确认才动文件
- 只合并**完整 SHA-256 校验相同**的文件；大小不同一律跳过
- 每个替换都是"建临时硬链接 → 原子替换"，失败时原文件保持原样
- 每次执行在扫描根目录写 `_hardlink_dedup/manifest-*.json`，可用 `--restore` 还原成独立文件
- 已在同一 inode 上的路径按一份物理数据统计，重复运行不会虚报节省量
- 参数：`--jobs`（并行哈希线程）、`--min-size`（默认 1 MiB）、`-y`

> 硬链接要求源与目标在**同一卷**；跨盘时工具会退回复制或跳过。

### 原图统一库迁移

`tools/file_operations/control_pool/control_pool_migrate.py`

把已有输出任务里的 `control` 原图收进统一原图库，原位置替换为指向库的硬链接：同一张原图在磁盘上只存一份，多个任务共享。

```bash
python control_pool_migrate.py "J:\save\test"            # 预览
python control_pool_migrate.py "J:\save\test" --apply    # 执行
python control_pool_migrate.py --pool "D:\img_pool" "J:\save"
```

- 库内路径：`<库>/<哈希前2位>/<哈希>__<原文件名>`
- 库本身就是"是否已收录"的索引，删掉索引文件也能从库目录重建
- 默认库位置 `J:\save\control_pool`，可用 `--pool` 或环境变量 `ANIME2REAL_CONTROL_POOL` 覆盖
- 与硬链接去重相同的安全策略：预览优先、原子替换、只处理普通图片、每次写迁移报告

---

## 文档处理

### PDF 转图片工具

`tools/document_processing/pdf_to_image/pdf_to_image.py` · Tkinter + PyMuPDF

单个 PDF 或整个文件夹批量处理，每页导出 PNG / JPG / WEBP / BMP，DPI（72–600）与 JPG 质量可调。

- 加密 PDF 自动弹窗输入密码
- 依赖检查：启动时检测 PyMuPDF、Pillow，缺失会给出安装提示
- 多线程转换 + 进度显示，沿用启动器同款天蓝配色

---

## 音频工具

### 多段音频拼接

`tools/audio/audio_merger/audio_merger_gui.py` · Tkinter

选择文件夹内多段音频合并为一条：按名称或修改时间排序，`ffprobe` 取时长、`ffmpeg concat` 合并，输出 mp3 / wav / flac / aac / m4a / ogg。

> 同目录的 `拼接音频.py` 是空文件，保留占位。

---

## ComfyUI AI 工具

所有工具通过 HTTP API 与本地 ComfyUI 服务通信（默认 `127.0.0.1:8188`），工作流 JSON 放在 `tools/comfyui/工作流/`。

### 批量动漫转写实（网页控制台）

`tools/comfyui/batch_anime2real_viewer.py` · FastAPI + 原生前端 · 处理核心 `anime2real_core.py` · 前端 `webui/`（接口文档 `http://127.0.0.1:8765/docs`）

局域网网页版批处理台：把参数设置、任务控制、对比组浏览全部搬进浏览器，平板/手机连同一 Wi-Fi 即可访问 `http://<本机IP>:8765`。

| 能力 | 说明 |
|------|------|
| 批处理参数 | 输入/输出目录、提示词与预设、工作流、LoRA、步数、Checkpoint、缩放、分辨率、起始索引；**输出文件夹留空**时默认写到 `J:\save\现实\test\<输入文件夹同名>` |
| 附加文件夹队列 | 输出文件夹下方可附加多组「输入 + 输出」文件夹（支持拖入/浏览/移除，运行中也能随时添加）；输出留空同样默认 `J:\save\现实\test\<输入文件夹同名>`；前一组正常跑完按添加顺序自动接续下一组并把界面当前文件夹同步过去，队列记在状态文件里；**空闲且当前主任务已跑完/无有效输入时，加入后自动开始，不用再手动点开始**；无效项（目录不存在/无图片）会记录并跳过 |
| 任务说明 | 每组输出目录内自动生成 `task_info.json`：记录本任务启动时间（`started_at`）、输入/输出目录、工作流、LoRA、Checkpoint、提示词、步数/缩放/分辨率、起始索引、图片总数、ComfyUI 地址等；界面里改参数（提示词、模型、步数等自动保存后）会实时同步更新该文件（`updated_at` 变化，`started_at` 不变）；插队重生成不写也不改这个文件 |
| 运行控制 | 开始 / 暂停 / 继续 / 停止、进度条、实时日志、断点自动保存；ComfyUI 未连接时拒绝启动，运行中断线会中止批次并保留断点 |
| 进度预测 | 按同分辨率历史均值预测当前图完成时间，对比图上沿显示进度线与剩余秒数 |
| 对比浏览 | 实时双图、上一对/下一对、对比组抽屉（缩略图+搜索）、列表始终按生成顺序（旧→新，重生成的排到末尾）、浏览位置在自动刷新时保持不动 |
| 浏览目标 | 面板右上角在「预览自定义文件夹 ⇄ 回到输出」之间切换：自定义形态填路径、拖入任意目录（也可以直接拖到画面或面板上），扫描其 `control/` 与 `target/`，切图、删除、重生成都作用于它，重生成的图也写回该目录 |
| 即时预览 | 可选开关：新图出现即覆盖显示在当前画面上，并把它插在当前预览图之后（`↑`/`↓` 从原位置切时下一张就是新图，`↻` 才真正跳最新）；关闭开关、切换目录或刷新页面后恢复纯生成顺序；删除对比组不会触发覆盖 |
| 自动播放 | 填一个秒数（1–600，默认 5）点「自动播放」即按列表顺序自动切下一张，再点或 `Esc` 停止；播放期间即时预览暂停、删除屏蔽，全屏与重生成照旧可用，播到最后一对自动停；秒数记在浏览器本地 |
| 断点续跑 | 起始索引旁「自动定位」按已生成的最后一张之后继续；中断期间删掉的对比组不会被当成没做完的活，缺口数量与索引在提示里报出 |
| 重生成 | `空格` 重生成当前组（居中确认框，防误触），插队到当前图片之后；同一组不会重复入队。空闲时点重生成只跑插队重生成，期间仍可照常调批量参数并点「开始处理」把整个批量任务排队，插队重生成（含待执行队列）结束后自动开始批量处理；点「停止」会连同取消排队中的批量任务 |
| 删除 | `Backspace` 删除当前对比组（同样二次确认），只删该组 control/target，不动输入文件夹；删完画面留在原位，不会被拉到最新；自动播放期间屏蔽，避免弹窗对象被切走 |
| 全屏看图 | 双击任意预览图进入全屏，滚轮缩放、放大后拖动平移 |
| 文件夹选择 | 路径框、浏览面板、画面都能接住拖入的文件夹；浏览器只给文件夹名（安全限制），由本机服务按名字定位，先在当前/输出/输入目录附近找，再按层展开扫盘；仍找不到就提示用「资源管理器里 Ctrl+C → 页面 Ctrl+V」取剪贴板里的真实路径 |
| 远程省流 | 非本机访问自动关闭历史浏览与缩略图，仅保留控制台、日志与实时预览 |
| 图像适配 | 左右分栏紧贴中缝；"适应 / 铺满"可切换，选择记在浏览器本地 |
| 界面风格 | 暖纸色工作台 + 炭黑暗房对比舞台（与图片打标器同一套设计语言）；右上角切换浅色 / 深色主题并记住选择 |
| 键盘 | `↑`/`↓` 切图、`空格` 重生成、`Backspace` 删除（播放中屏蔽）、`Tab` 沉浸模式、`Ctrl+B` 收放控制面板、`Esc` 退出（播放中先停播放） |

**目录约定**

```
<输出文件夹>/control/<原名>             原图（指向统一原图库的硬链接）
<输出文件夹>/target/<主文件名>.<扩展名>  ComfyUI 生成结果（原样字节写入）
```

- 写入采用 `.part` 临时文件 + 原子替换，查看器不会读到半张图
- 图片 URL 带 `mtime` 与 7 天 `private, immutable` 缓存，历史图重复浏览不耗流量
- 预览图加载失败自动按 0.8 / 1.8 / 4 / 8 秒退避重试，服务重连后自动恢复

**启动参数**

```bash
python batch_anime2real_viewer.py --port 8765 --comfy 127.0.0.1:8188
# --host 127.0.0.1   仅本机访问
# --no-browser       不自动打开浏览器
# --http-log         输出每个 HTTP 请求（默认关闭，避免轮询刷屏）
```

**状态文件**：`batch_anime2real_state.json`（全部参数 + 断点）、`prompt_presets.json`（提示词预设）、`viewer_state.json`（上次浏览目录），均已从版本库排除。

### 批量图片放大（SeedVR2）

`tools/comfyui/batch_image_upscale.py` · Tkinter GUI

调用 SeedVR2 工作流（`工作流/seedvr2uoscale.json`）批量放大图片，可配置 seed、`max_resolution`、`min_resolution`、`longer_edge`、DiT/VAE 模型，支持暂停/继续/停止与起始索引续跑。

### 插帧工具

`tools/comfyui/插帧.py`

选择输入/输出文件夹后，用 `工作流/视频插帧.json` 逐条排队处理视频，输出到 ComfyUI 默认目录或指定目录。

### 提示词提取

`tools/comfyui/提示词提取.py`

从 ComfyUI 产物中反查提示词：PNG 读取 `Image.info["prompt"]`（节点 113 `CLIPTextEncode`），视频经 ffprobe 读 metadata comment 里的 workflow。可选择仅图片 / 仅视频 / 全部，结果按文件写出。

---

## 配置与数据文件

| 文件 | 位置 | 作用 |
|------|------|------|
| 图片打标器配置 | `tools/tagging/image_tagger/code/config.ini` | 模型 API、提示词模板、过滤词、长度上限；命名配置存于同一文件 |
| 图片打标器预设组 / 会话 | `tools/tagging/image_tagger/code/presets.json` · `workspace_state.json` | 预设标签组、上次打开的文件夹与最近记录（运行期自动生成） |
| 视频打标器配置 | `tools/tagging/video_tagger/code/config.ini` | 模型、帧率、采样帧数、窗口尺寸、过滤词 |
| 视频 AI 提示词 | `tools/tagging/video_tagger/code/video_prompt.txt` | 独立外部提示词，可在配置窗口编辑 |
| 图片筛选配置 | `tools/image_processing/image_filter/config.ini` | 视觉模型与筛选参数 |
| 漫转写实状态 | `tools/comfyui/batch_anime2real_state.json` | 界面参数 + 断点（原子写入） |
| 提示词预设 | `tools/comfyui/prompt_presets.json` | 保存的提示词方案 |
| 浏览状态 | `tools/comfyui/viewer_state.json` | 上次浏览的对比图目录与形态 |
| 启动次数 | `launcher_usage.json` | 启动器卡片排序依据（可删） |
| 相似度特征缓存 | `tools/pairing/similarity_pairing/.cache/` | 图像特征索引，加速重复比对 |
| 派生缓存 | `.cache/` | 缩略图等运行期缓存 |

### 数据约定

- **标签与媒体同名**：`xxx.jpg` ↔ `xxx.txt`。打标器、预览器、过滤器、拆分/展平、去重都依赖这一约定，移动文件时必须成对处理。
- **只追加不重排**：漫转写实对比组按固定哈希顺序浏览，重生成不会改变列表位置。
- **可还原**：硬链接去重和原图库迁移都会留 manifest / 迁移报告，操作可回退。
- **不入库**：媒体文件、运行时状态、`.cache/`、`.workbuddy/` 已在 `.gitignore` 中排除。

---

## 项目结构

```
Ai_visual_processing_tools/
├── toolkit_launcher.py                 # 统一启动器 WebUI 入口（9 分类 / 28 工具）
├── launcher/                           # 统一启动器（WebUI：Flask + 原生 JS）
│   ├── server.py  config.py            # Flask 服务与启动 API / 工具清单与路径
│   └── webui/                          # 单页前端 index.html / style.css / app.js / theme.js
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
    │   │   ├── README.md
    │   │   ├── code/                   # 主程序、帧处理、AI、预设、导出、配置
    │   │   └── 标签样例/                # 标签格式示例
    │   ├── label_manager/              # 标签预览管理器（PyQt5 Mixin）
    │   ├── word_frequency/             # 词频统计
    │   ├── label_filter/               # 图片视频手动过滤
    │   └── label_extractor/            # 数据集标签提取
    ├── image_processing/
    │   ├── image_resizer/              # 压缩到目标体积
    │   ├── image_filter/               # AI 条件筛选（main/gui/panel/ai_filter）
    │   └── image_crop/                 # 批量裁剪（单文件网页版）
    ├── video_processing/
    │   ├── video_to_image/             # 视频转图片
    │   ├── video_splitter/             # 按秒拆分
    │   ├── video_extender/             # 时长扩充
    │   └── frame_rate_changer/         # 批量改帧率
    ├── pairing/
    │   ├── image_pairing/              # 双面板人工配对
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
| **GUI** | PyQt5（标签预览、手动过滤、缩放、文件夹批处理）、Tkinter（视频打标、配对、AI 筛选、媒体转换、音频拼接、PDF、ComfyUI 放大）、Web（图片打标器 Flask + 原生 JS、统一启动器 Flask + 原生 JS、批量裁剪网页版、ComfyUI 控制台 FastAPI + 原生 JS） |
| **AI** | OpenAI Python SDK（兼容 LM Studio / Ollama / vLLM / DeepSeek / SiliconCloud），视觉语言模型，base64 图片输入 |
| **图像** | Pillow（格式转换、缩放、裁剪、动画 WebP、dHash/pHash）、OpenCV（帧读写、BGR↔RGB、视频封面）、QImage/QPixmap 渲染 |
| **视频/音频** | OpenCV 帧处理 + ffmpeg / ffprobe（切割、改帧率、concat、音视频转换） |
| **并发** | `ThreadPoolExecutor`（批量 I/O、哈希、缩略图）、`threading.Thread` + `after()`/队列（Tk 不阻塞）、`QThread` + `pyqtSignal`（Qt 进度） |
| **配置** | configparser INI、JSON 预设与断点、外部 txt 提示词、浏览器 localStorage（界面偏好） |
| **打包/环境** | uv（`pyproject.toml` + `uv.lock`），`pyqt5-qt5==5.15.2` 约束保证 Windows 有可用 wheel |

---

## 常见问题

**Q：视频类工具报 `ffmpeg 不是内部或外部命令`？**
把 ffmpeg 加入系统 `PATH`，或确认 `ffmpeg -version` 在终端可用。视频拆分、改帧率、音频拼接、媒体转换都依赖它。

**Q：AI 打标/筛选一直失败或返回空？**
依次检查：`api_base_url` 是否带 `/v1`、服务是否已启动并加载视觉模型、`model_name` 与服务端一致、`api_key` 是否需要（本地服务常填 `ollama`/`EMPTY`）。配置页有"测试连接"可先验证。

**Q：中文路径读图失败？**
OpenCV 的 `imread` 在 Windows 下不支持非 ASCII 路径。现有工具已用 `np.fromfile` + `cv2.imdecode` 规避；自行写脚本时注意同样处理。

**Q：硬链接去重没有省出空间？**
硬链接只能在同一磁盘卷内生效，跨盘会退回复制或跳过；此外只合并 SHA-256 完全相同的文件，`--min-size` 默认过滤了 1 MiB 以下的小文件。

**Q：ComfyUI 控制台提示未连接？**
先启动 ComfyUI，确认端口（默认 8188）后用 `--comfy host:port` 指定；未连接时控制台会拒绝开始批处理，避免整批图片被误记为失败。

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

目录已从 `其他/` 平铺结构重构为 `tools/` 按用途分类，旧书签/脚本里的路径请按下表替换：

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

*最后更新：2026/12/11*
