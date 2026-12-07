#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ComfyUI 批量动漫转写实 · 共享处理核心

从原 Tkinter 桌面版中抽出的纯处理层，不依赖 tkinter / PIL。
网页版（batch_anime2real_viewer.py）直接复用这里的处理器、工作流节点映射、
状态/预设默认路径和输入图片扫描逻辑。

工作流输出约定：
    output/control/<原名>             原图（指向统一原图库的链接；库在 J: 上，
                                      同盘硬链接，预览读 J:，删除任务不影响库）
    output/target/<主文件名>.<扩展名>   ComfyUI 生成的图片（原样写入字节）

ComfyUI 输入约定：
    处理时把输入图以临时硬链接（同盘）或临时副本（跨盘，ComfyUI 不允许
    指向 input 外的符号链接）放进 ComfyUI 的 input 目录，跑完一张立即删除，
    不再让 input 目录累积上传副本。旧版 /upload/image 仅作为兜底保留。
"""

import hashlib
import json
import os
import random
import shutil
import tempfile
import time
import uuid
from pathlib import Path

import requests


SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
WORKFLOWS_DIR = os.path.join(SCRIPT_DIR, "工作流")
STATE_FILE = os.path.join(SCRIPT_DIR, "batch_anime2real_state.json")
PRESETS_FILE = os.path.join(SCRIPT_DIR, "prompt_presets.json")
INPUT_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp")

# 临时放进 ComfyUI input 的文件统一用这个前缀，跑完即删；
# 启动批次时也会清掉上次崩溃残留的同前缀文件。
STAGING_PREFIX = "a2r_"
LINK_TMP_SUFFIX = ".__a2r_link_tmp"

DEFAULT_PRESETS = [
    "transform the image to realistic photograph",
    "动漫转真人",
    "动漫转写实",
    "写实转二次元动漫风格",
]


def list_input_images(folder, shuffle=False):
    """按稳定顺序列出输入图片。

    默认与旧版桌面工具一致（直接 sorted），保证历史断点索引仍然
    指向同一张图。shuffle=True 时按文件名哈希做固定乱序：同一批
    文件无论何时运行都是完全相同的一串顺序，与随机种子/系统无关。
    """
    if not folder:
        return []
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    out = []
    for name in names:
        if Path(name).suffix.lower() not in INPUT_EXTENSIONS:
            continue
        if (Path(folder) / name).is_file():
            out.append(name)
    if shuffle:
        return sorted(out, key=lambda name: (
            hashlib.sha256(name.lower().encode("utf-8")).hexdigest(),
            name.lower(),
        ))
    return sorted(out)


# ---------------------------------------------------------------- 链接与暂存

def _same_volume(a, b) -> bool:
    """两个路径是否在同一个卷上（硬链接的前提）。"""
    if os.name == "nt":
        da = os.path.splitdrive(os.path.abspath(str(a)))[0].lower()
        db = os.path.splitdrive(os.path.abspath(str(b)))[0].lower()
        return da == db
    try:
        return os.stat(str(a)).st_dev == os.stat(str(b)).st_dev
    except OSError:
        return False


def _make_writable(path) -> None:
    try:
        # 符号链接本身不需要（也不应该）去改目标文件的属性
        if os.path.islink(str(path)):
            return
        mode = os.stat(str(path)).st_mode
        os.chmod(str(path), mode | 0o200)
    except OSError:
        pass


def _unlink_quiet(path, retries: int = 5) -> bool:
    """删除文件，失败（如 ComfyUI 短暂占用）时重试；返回是否已不存在。"""
    for attempt in range(max(1, retries)):
        try:
            os.remove(str(path))
            return True
        except FileNotFoundError:
            return True
        except OSError:
            _make_writable(path)
            time.sleep(0.1)
    try:
        return not os.path.lexists(str(path))
    except OSError:
        return False


def _safe_stem(name: str, maxlen: int = 80) -> str:
    bad = '<>:"/\\|?*'
    s = "".join("_" if (c in bad or ord(c) < 32) else c for c in name)
    s = s.strip(" .")
    return s[:maxlen] or "image"


def link_or_copy(src, dst, prefer_hardlink: bool = True,
                 allow_symlink: bool = True) -> str:
    """把 src 变成 dst（原子替换），优先硬链接，其次符号链接，最后复制。

    - 同卷才尝试硬链接：不占额外空间，删除任一路径都不影响数据。
    - 跨卷可退化为符号链接（Windows 需要管理员权限或开发者模式）。
    - allow_symlink=False 时跳过符号链接，直接复制。ComfyUI 的 input 目录
      会用 realpath 做防目录穿越校验，指向外部盘的符号链接会被拒绝，
      所以暂存到 input 时必须用硬链接或副本。
    返回实际使用的方式："already" / "hardlink" / "symlink" / "copy"。
    失败时抛 OSError，且 dst 原内容保持原样。
    """
    src = os.path.abspath(str(src))
    dst = os.path.abspath(str(dst))
    if not os.path.isfile(src):
        raise OSError(f"源文件不存在: {src}")
    try:
        if os.path.exists(dst) and os.path.samefile(src, dst):
            return "already"      # 已经链接好了（硬链接或指向它的符号链接）
    except OSError:
        pass

    tmp = dst + LINK_TMP_SUFFIX
    _unlink_quiet(tmp)
    used = None
    errors = []

    if prefer_hardlink and _same_volume(src, dst):
        try:
            os.link(src, tmp)
            used = "hardlink"
        except OSError as e:
            errors.append(f"hardlink: {e}")
    if used is None and allow_symlink:
        try:
            os.symlink(src, tmp)
            used = "symlink"
        except OSError as e:
            errors.append(f"symlink: {e}")
    if used is None:
        try:
            shutil.copy2(src, tmp)
            used = "copy"
        except OSError as e:
            errors.append(f"copy: {e}")
            _unlink_quiet(tmp)

    if used is None:
        raise OSError("; ".join(errors) or "无法创建链接或副本")

    try:
        if os.path.lexists(dst):
            _make_writable(dst)
        os.replace(tmp, dst)
    except OSError:
        _unlink_quiet(tmp)
        raise
    return used


def stage_input_for_comfy(src, comfy_input_dir):
    """在 ComfyUI input 目录里为 src 建一个唯一的临时硬链接/副本。

    ComfyUI 会对 input 里的路径做 realpath 目录校验，指向外部盘的符号链接
    会被当成目录穿越拒绝，所以这里只允许硬链接（同盘）或复制（跨盘）。
    返回 (给 LoadImage 用的文件名, 临时文件路径, 实际方式)。调用方处理完后
    必须删除临时路径；正是靠这一步，input 目录不会像旧版上传那样越积越多。
    """
    if not comfy_input_dir or not os.path.isdir(comfy_input_dir):
        raise OSError("ComfyUI input 目录不可用")
    base = os.path.basename(str(src))
    stem, ext = os.path.splitext(base)
    ext = ext.lower() or ".png"
    name = f"{STAGING_PREFIX}{uuid.uuid4().hex[:10]}__{_safe_stem(stem)}{ext}"
    dst = os.path.join(comfy_input_dir, name)
    method = link_or_copy(src, dst, prefer_hardlink=True, allow_symlink=False)
    return name, dst, method


def sha256_file(path, chunk: int = 4 * 1024 * 1024) -> str:
    """流式计算 SHA-256，用于原图库的内容寻址。"""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


class ControlPool:
    """内容寻址的统一原图库。

    目录结构：<pool>/<sha256[:2]>/<sha256>__<原文件名>
    - 每张原图只存一份真实数据，是否已收录 = 内存索引里有没有这个哈希；
    - 内存索引在启动时扫描库目录重建（文件名前缀就是哈希），无需额外清单；
    - 输出任务的 control/ 只放指向库文件的链接（同盘硬链接、跨盘符号链接），
      因此删除任务目录不会删掉原图，预览也始终从 J: 读取。
    """

    def __init__(self, path, enabled: bool = True):
        self.path = Path(path) if path else None
        self.enabled = bool(enabled and self.path)
        self.entries: dict[str, Path] = {}
        if self.enabled:
            self._scan()

    def _scan(self) -> None:
        if not self.path.is_dir():
            return
        try:
            buckets = list(os.scandir(self.path))
        except OSError:
            return
        for bucket in buckets:
            try:
                if not bucket.is_dir(follow_symlinks=False):
                    continue
                with os.scandir(bucket.path) as it:
                    for e in it:
                        try:
                            if e.is_symlink() or not e.is_file(
                                    follow_symlinks=False):
                                continue
                        except OSError:
                            continue
                        digest = e.name.split("__", 1)[0]
                        if len(digest) != 64:
                            continue
                        try:
                            int(digest, 16)
                        except ValueError:
                            continue
                        self.entries.setdefault(digest, Path(e.path))
            except OSError:
                continue

    def ensure(self, src, digest, original_name, link_source: bool = False):
        """确保库里有 digest 对应的数据，返回库文件路径。

        link_source=True 表示 src 是本工具自己创建的临时副本，可以直接
        硬链接进库（零复制）；否则复制一份，避免和用户源文件共享 inode。
        """
        if not self.enabled:
            return None
        existing = self.entries.get(digest)
        if existing is not None:
            try:
                if os.path.isfile(existing) and \
                        os.path.getsize(existing) == os.path.getsize(src):
                    return existing
            except OSError:
                pass
            self.entries.pop(digest, None)

        src = os.path.abspath(str(src))
        self.path.mkdir(parents=True, exist_ok=True)
        bucket = self.path / digest[:2]
        bucket.mkdir(parents=True, exist_ok=True)
        dest = bucket / f"{digest}__{_safe_stem(original_name)}"
        tmp = bucket / (dest.name + LINK_TMP_SUFFIX)

        _unlink_quiet(tmp)
        try:
            src_size = os.path.getsize(src)
            if link_source and _same_volume(src, dest):
                os.link(src, tmp)
            else:
                shutil.copy2(src, tmp)
                if sha256_file(tmp) != digest:
                    raise OSError("写入原图库后哈希不一致")
            if os.path.getsize(tmp) != src_size:
                raise OSError("写入原图库后大小不一致")
            if os.path.lexists(dest):
                _make_writable(dest)
            os.replace(tmp, dest)
        except OSError:
            _unlink_quiet(tmp)
            raise
        self.entries[digest] = dest
        return dest

    def link_into(self, pool_file, dst) -> str:
        """把库文件链接为任务里的 control 图（硬链接优先，跨盘退化符号链接）。"""
        return link_or_copy(pool_file, dst, prefer_hardlink=True,
                            allow_symlink=True)


def cleanup_staged_inputs(comfy_input_dir) -> int:
    """清掉 input 目录里本工具残留的 a2r_* 临时文件，返回删除数量。

    只动带本工具前缀的文件，不会碰用户自己放进 input 的图片或子文件夹。
    """
    if not comfy_input_dir or not os.path.isdir(comfy_input_dir):
        return 0
    try:
        names = os.listdir(comfy_input_dir)
    except OSError:
        return 0
    count = 0
    for name in names:
        if not name.startswith(STAGING_PREFIX):
            continue
        p = os.path.join(comfy_input_dir, name)
        try:
            if os.path.isfile(p) or os.path.islink(p):
                os.remove(p)
                count += 1
        except OSError:
            continue
    return count


class ComfyUIBatchProcessor:
    """ComfyUI 批量处理器"""

    # 工作流配置：定义每个工作流的节点 ID 映射
    WORKFLOW_CONFIGS = {
        "Qwen2.1_无LoRA": {
            # Qwen Image 2.1 无 LoRA 编辑工作流，直接用底模
            # 采用 SamplerCustom + ManualSigmas 自定义采样：没有 steps 输入
            # （步数由 sigmas 决定），种子字段为 noise_seed
            "file": "qwen image2.1无lora编辑.json",
            "load_image_node": "489",
            "prompt_node": "471",
            "resolution_node": "471",
            "resize_node": "499",
            "seed_node": "497",
            "seed_input": "noise_seed",
            "has_lora": False,
            "has_checkpoint": False,
        },
        "Qwen2.1_Turbo自定义采样": {
            # Qwen Image 2.1 Turbo 图生图，SamplerCustom + ManualSigmas
            # 自定义采样：没有 steps 输入（步数由 sigmas 决定），
            # 种子字段为 noise_seed
            "file": "Qwen+image+2.1+turbo图生图+自定义采样.json",
            "load_image_node": "489",
            "prompt_node": "471",
            "resolution_node": "471",
            "resize_node": "499",
            "seed_node": "497",
            "seed_input": "noise_seed",
            "has_lora": True,
            "lora_node": "498",
            "lora_search_subdir": r"qwenimage2.1",
            "lora_default": (
                r"qwenimage2.1\好看人脸\大头\a2r6\a2r6_c1-st5000.safetensors"),
        },
    }

    @classmethod
    def available_workflow_names(cls):
        """只返回工作流 JSON 实际存在的配置名。

        删掉某个不用的工作流文件后，对应选项自动从界面隐藏，
        也不会被选作默认工作流。
        """
        return [
            name for name, cfg in cls.WORKFLOW_CONFIGS.items()
            if os.path.isfile(os.path.join(WORKFLOWS_DIR, cfg.get("file", "")))
        ]

    def __init__(self, server_address="127.0.0.1:8188", workflow_name=None):
        self.server_address = server_address
        # 名字对不上（改名/删掉旧工作流）时退回第一个可用工作流，
        # 避免整个界面启动就崩
        if workflow_name not in self.WORKFLOW_CONFIGS:
            available = self.available_workflow_names()
            workflow_name = (available[0] if available
                             else next(iter(self.WORKFLOW_CONFIGS)))
        self.workflow_name = workflow_name
        self.config = self.WORKFLOW_CONFIGS[workflow_name]
        self.workflow_path = os.path.join(
            WORKFLOWS_DIR, self.config["file"])

    @property
    def workflow_file_exists(self):
        """当前配置对应的工作流 JSON 是否还在磁盘上"""
        return os.path.isfile(self.workflow_path)

    @property
    def has_lora_node(self):
        """当前工作流是否包含自定义 LoRA 节点"""
        return self.config.get("has_lora", False)

    @property
    def has_checkpoint(self):
        """当前工作流是否需要选择 Checkpoint 模型"""
        return self.config.get("has_checkpoint", False)

    def load_workflow(self):
        """加载工作流配置"""
        with open(self.workflow_path, 'r', encoding='utf-8') as f:
            return json.load(f)

    def queue_prompt(self, prompt):
        """提交任务到 ComfyUI"""
        url = f"http://{self.server_address}/prompt"
        data = {"prompt": prompt}
        response = requests.post(url, json=data, timeout=10)
        return response.json()

    def get_history(self, prompt_id):
        """获取任务历史"""
        url = f"http://{self.server_address}/history/{prompt_id}"
        response = requests.get(url, timeout=10)
        return response.json()

    def get_image(self, filename, subfolder, folder_type):
        """获取生成的图片"""
        params = {"filename": filename, "subfolder": subfolder,
                  "type": folder_type}
        url = f"http://{self.server_address}/view"
        response = requests.get(url, params=params, timeout=30)
        return response.content

    @staticmethod
    def _atomic_write_bytes(path, data):
        """先写临时 .part 文件再原子替换。

        查看器会定时扫描 target/ 并立即请求新文件；如果直接写入正式
        文件名，浏览器可能读到写了一半的图片并触发一次失败重试。
        原子替换后，扫描到文件时内容已经是完整的。
        Windows 上目标文件可能正被查看器短暂读取，替换失败时重试。
        """
        directory = os.path.dirname(path) or "."
        fd, tmp = tempfile.mkstemp(
            prefix=".a2r-", suffix=".part", dir=directory)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            last_error = None
            for _ in range(20):
                try:
                    os.replace(tmp, path)
                    return
                except PermissionError as e:
                    last_error = e
                    time.sleep(0.15)
            raise last_error
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    @staticmethod
    def _copy_file_atomic(src, dst):
        """先复制到临时文件再原子替换；保留源文件的修改时间。"""
        tmp = str(dst) + LINK_TMP_SUFFIX
        _unlink_quiet(tmp)
        try:
            shutil.copy2(str(src), tmp)
            if os.path.lexists(dst):
                _make_writable(dst)
            os.replace(tmp, dst)
        except OSError:
            _unlink_quiet(tmp)
            raise

    @staticmethod
    def _remove_stale_outputs(folder, stem, keep_name):
        """删除同一张图之前生成的、扩展名不对的旧输出。

        旧版本会用输入图的扩展名命名（例如输入 .jpg 时把 ComfyUI 的 PNG
        存成了 .jpg），重新生成后会在 target 里留下同名的旧文件。
        只删除确实是图片格式（PNG/JPEG/WEBP）的文件，避免误删其他文件。
        """
        try:
            names = os.listdir(folder)
        except OSError:
            return
        for name in names:
            if name == keep_name:
                continue
            p = Path(name)
            if p.stem != stem or p.suffix.lower() not in (
                    ".png", ".jpg", ".jpeg", ".webp"):
                continue
            path = os.path.join(folder, name)
            try:
                with open(path, "rb") as fh:
                    head = fh.read(12)
                is_image = (
                    head.startswith(b"\x89PNG\r\n\x1a\n")
                    or head.startswith(b"\xff\xd8\xff")
                    or (head[:4] == b"RIFF" and head[8:12] == b"WEBP")
                )
                if is_image:
                    os.remove(path)
            except OSError:
                continue

    def upload_image(self, image_path):
        """上传图片到 ComfyUI input 目录，返回文件名"""
        url = f"http://{self.server_address}/upload/image"
        with open(image_path, 'rb') as f:
            files = {'image': (os.path.basename(image_path), f, 'image/png')}
            response = requests.post(url, files=files, timeout=30)
        data = response.json()
        name = data["name"]
        subfolder = data.get("subfolder", "")
        if subfolder:
            return os.path.join(subfolder, name)
        return name

    def process_image(self, workflow, input_image_path, output_folder,
                      original_folder, output_image_folder, prompt,
                      lora_name=None,
                      checkpoint_name=None, resize_longest_edge=2048,
                      resolution_value=1536,
                      steps_value=9, stop_check=None,
                      comfy_input_folder=None, control_pool=None):
        """处理单张图片。stop_check 是可选的 callable，返回 True 时应中止处理。

        输入图放进 ComfyUI input 时：同盘用硬链接，跨盘用临时副本（ComfyUI
        拒绝指向 input 外的符号链接）。处理结束后（无论成功失败）立刻删除
        临时文件，input 目录不再像旧版上传那样累积副本。comfy_input_folder
        为空或不可用时退回旧版 /upload/image 上传。

        control_pool 启用时：原图按 SHA-256 收进统一库，output/control 里
        只放指向库文件的链接；库在 J: 上，预览快，删除任务目录也不影响原图。
        """
        staged_path = None
        staged_method = None
        image_filename = None
        try:
            if comfy_input_folder:
                try:
                    image_filename, staged_path, staged_method = \
                        stage_input_for_comfy(
                            input_image_path, comfy_input_folder)
                except OSError:
                    image_filename = None
            if not image_filename:
                # 兜底：旧版 HTTP 上传（此路径无法自动清理 input 副本）
                try:
                    image_filename = self.upload_image(input_image_path)
                except requests.exceptions.RequestException:
                    return False, "ComfyUI 连接失败（上传图片时无法连接到服务器）"
                except Exception:
                    return False, "上传图片失败"

            # 原图内容哈希（优先用 J: 上的暂存副本，避开 I: 机械盘）
            control_digest = None
            if control_pool is not None and getattr(control_pool, "enabled", False):
                hash_src = staged_path or input_image_path
                try:
                    control_digest = sha256_file(hash_src)
                except OSError:
                    control_digest = None

            return self._process_image_inner(
                workflow, input_image_path, output_folder, original_folder,
                output_image_folder, prompt, image_filename,
                lora_name=lora_name, checkpoint_name=checkpoint_name,
                resize_longest_edge=resize_longest_edge,
                resolution_value=resolution_value, steps_value=steps_value,
                stop_check=stop_check,
                control_pool=control_pool,
                control_digest=control_digest,
                control_src=staged_path or input_image_path,
                # 只有“跨盘复制出来的临时文件”可以零复制硬链接进库；
                # 同盘暂存是输入文件的硬链接，直接入库会让库和源文件共享 inode。
                control_src_owned=(staged_method == "copy"))
        finally:
            if staged_path:
                _unlink_quiet(staged_path)

    def _process_image_inner(self, workflow, input_image_path, output_folder,
                             original_folder, output_image_folder, prompt,
                             image_filename,
                             lora_name=None,
                             checkpoint_name=None, resize_longest_edge=2048,
                             resolution_value=1536,
                             steps_value=9, stop_check=None,
                             control_pool=None, control_digest=None,
                             control_src=None, control_src_owned=False):
        """已确定 ComfyUI 端文件名后的实际处理流程。"""
        cfg = self.config

        # 修改 LoadImage 节点的输入图片
        workflow[cfg["load_image_node"]]["inputs"]["image"] = image_filename

        # 修改提示词（仅当工作流配置了提示词节点）
        prompt_node = cfg.get("prompt_node")
        if prompt_node and prompt_node in workflow:
            workflow[prompt_node]["inputs"]["prompt"] = prompt

        # 修改 LoRA（仅限有 LoRA 的工作流）。模型强度固定沿用工作流
        # 文件里的值，不再由界面设置。
        if cfg.get("has_lora"):
            lora_node = cfg["lora_node"]
            if lora_node in workflow:
                # 普通 LoraLoader 节点用 lora_name，
                # rgthree LoRA堆加载器用 lora_01，可通过配置指定
                name_key = cfg.get("lora_name_input", "lora_name")
                workflow[lora_node]["inputs"][name_key] = lora_name

        # 修改 Checkpoint（仅限有 checkpoint 的工作流）
        if cfg.get("has_checkpoint") and checkpoint_name:
            ckpt_node = cfg["checkpoint_node"]
            if ckpt_node in workflow:
                workflow[ckpt_node]["inputs"]["ckpt_name"] = checkpoint_name

        # 修改缩放最长边长度（仅当工作流配置了缩放节点）
        resize_node = cfg.get("resize_node")
        if resize_node and resize_node in workflow:
            workflow[resize_node]["inputs"]["scale_to_length"] = resize_longest_edge

        # 修改参考图编码分辨率（Qwen TextEncode 节点的 resolution，
        # 参考图按约 resolution x resolution 像素重采样；0 = 保持原始尺寸）
        resolution_node = cfg.get("resolution_node")
        if (resolution_node and resolution_node in workflow
                and resolution_value is not None):
            node_inputs = workflow[resolution_node].get("inputs")
            if node_inputs is not None and "resolution" in node_inputs:
                try:
                    node_inputs["resolution"] = min(
                        4096, max(0, int(resolution_value)))
                except (TypeError, ValueError):
                    pass

        # 随机化采样种子（仅当工作流配置了种子节点；不同节点的字段名可配置）
        seed_node = cfg.get("seed_node")
        seed_key = cfg.get("seed_input", "seed")
        if seed_node and seed_node in workflow:
            node_inputs = workflow[seed_node].get("inputs")
            if node_inputs is not None and seed_key in node_inputs:
                max_seed = 1125899906842624  # 约 2^50，足够随机
                node_inputs[seed_key] = random.randint(0, max_seed)

        # 修改步数（节点 ID 与字段由工作流配置决定）。
        # CFG 固定沿用工作流文件里的值，不再由界面设置。
        steps_node = cfg.get("steps_node")
        if steps_node and steps_node in workflow:
            node_inputs = workflow[steps_node].get("inputs")
            if node_inputs is not None and "steps" in node_inputs:
                try:
                    node_inputs["steps"] = max(1, int(steps_value))
                except (TypeError, ValueError):
                    pass

        # 提交任务
        try:
            result = self.queue_prompt(workflow)
        except requests.exceptions.RequestException:
            return False, "ComfyUI 连接失败（提交任务时无法连接到服务器）"

        if "prompt_id" not in result:
            return False, "任务提交失败"

        prompt_id = result["prompt_id"]

        # 等待任务完成
        max_wait = 300  # 最大等待 5 分钟
        start_time = time.time()
        while time.time() - start_time < max_wait:
            if stop_check and stop_check():
                return False, "用户停止"

            # 使用较短的超时，让停止检查能及时生效
            try:
                history = self.get_history(prompt_id)
            except requests.exceptions.RequestException:
                time.sleep(2)
                continue

            if prompt_id in history:
                outputs = history[prompt_id]["outputs"]
                for node_id, node_output in outputs.items():
                    if "images" in node_output:
                        for img in node_output["images"]:
                            try:
                                img_data = self.get_image(
                                    img["filename"],
                                    img.get("subfolder", ""),
                                    img.get("type", "output"),
                                )
                            except requests.exceptions.RequestException:
                                return False, "ComfyUI 连接失败（获取图片时无法连接到服务器）"
                            # 输出文件必须和 ComfyUI 生成的文件完全一致（原样写入字节），
                            # 否则 PNG 里的 prompt/workflow 元数据会丢失。
                            # 扩展名要跟随 ComfyUI 返回的文件名，而不是输入图的扩展名：
                            # 输入是 .jpg 时 ComfyUI 输出仍然是 PNG，若命名为 .jpg，
                            # 拖回 ComfyUI 时前端按 image/jpeg 处理，读不到 PNG 元数据。
                            comfy_ext = Path(img.get("filename", "")).suffix.lower()
                            if comfy_ext not in (".png", ".jpg", ".jpeg", ".webp"):
                                comfy_ext = ".png"
                            output_name = f"{Path(input_image_path).stem}{comfy_ext}"
                            output_path = os.path.join(
                                output_image_folder, output_name)
                            self._remove_stale_outputs(
                                output_image_folder,
                                Path(input_image_path).stem,
                                output_name,
                            )
                            self._atomic_write_bytes(output_path, img_data)
                            # 原图入统一库，control 里只放指向库文件的链接。
                            # 库在 J: 上 → 同盘硬链接，预览读 J: 很快；
                            # 库未启用或写入失败时退回复制，保证流程不中断。
                            original_path = os.path.join(
                                original_folder,
                                Path(input_image_path).name,
                            )
                            if (control_pool is not None
                                    and getattr(control_pool, "enabled", False)
                                    and control_digest):
                                try:
                                    pool_file = control_pool.ensure(
                                        control_src or input_image_path,
                                        control_digest,
                                        Path(input_image_path).name,
                                        link_source=bool(control_src_owned))
                                    control_pool.link_into(
                                        pool_file, original_path)
                                except OSError:
                                    self._copy_file_atomic(
                                        input_image_path, original_path)
                            else:
                                self._copy_file_atomic(
                                    input_image_path, original_path)
                            return True, output_path
            time.sleep(1)

        return False, "任务超时"
