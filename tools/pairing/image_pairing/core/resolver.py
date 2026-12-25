#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
图片配对工具 · 按名称定位拖入的文件夹

浏览器出于安全限制，从资源管理器拖入文件夹时拿不到磁盘绝对路径，只能拿到名称。
这里在本地按名称查找候选目录，尽量避免让用户再手动输入 / 选择题：

    1. 已打开的面板目录、导出目录的 父目录 / 祖父目录 / 自身 下的同名文件夹或文件
       （最常见：拖入与当前数据同级的兄弟文件夹，例如左边开着 dataset\\se，拖入 dataset\\se2）
    2. 有界广度优先扫描本机固定磁盘（跳过 Windows / Program Files / AppData / 缓存等目录，
       限制深度与总耗时；环境变量 IMAGE_PAIRING_EXTRA_ROOTS 可追加优先扫描的根目录）

找到即返回绝对路径；找不到返回 resolved=None 与建议的初始目录 hintDir，由前端直接弹出
Windows 原生目录选择框（只需点选，无需输入路径）。
"""

from __future__ import annotations

import os
import string
import time
from collections import deque

from core.session import ToolError

# 扫描时跳过的目录名（小写比较）：系统目录、包管理器缓存、版本库等
_SKIP_DIRS = {
    "windows", "windows.old", "program files", "program files (x86)", "programdata",
    "perflogs", "recovery", "config.msi", "system volume information", "$recycle.bin",
    "msocache", "documents and settings", "intel", "amd", "nvidia", "windowsapps",
    "wpsystem", "onedrivetemp", "appdata", "application data", "local settings",
    "node_modules", "bower_components", ".git", ".svn", ".hg", ".venv", "venv",
    "__pycache__", ".cache", ".idea", ".vscode", ".vs", "site-packages",
    "dist-packages", "$windows.~bt", "$windows.~ws", "recoveryimage",
}

_SCAN_MAX_DEPTH = 6
_SCAN_BUDGET_SECONDS = 3.5


def _existing_dir(path: str) -> str:
    try:
        return os.path.isdir(path)
    except OSError:
        return False


def candidate_dirs(session) -> list[str]:
    """已用目录附近的候选父目录（按可能性排序：父目录 → 祖父目录 → 自身）。"""
    with session.lock:
        known = [session.left.folder, session.right.folder, session.export_folder]
    parents, selfs = [], []
    for raw in known:
        if not raw:
            continue
        p = os.path.normpath(raw)
        selfs.append(p)
        parent = os.path.dirname(p)
        if parent and parent != p:
            parents.append(parent)
            gp = os.path.dirname(parent)
            if gp and gp != parent:
                parents.append(gp)
    out, seen = [], set()
    for d in parents + selfs:
        k = os.path.normcase(d)
        if k in seen:
            continue
        seen.add(k)
        out.append(d)
    return out


def _env_extra_roots() -> list[str]:
    raw = os.environ.get("IMAGE_PAIRING_EXTRA_ROOTS", "")
    roots = []
    for part in raw.split(os.pathsep):
        part = part.strip().strip('"')
        if part and _existing_dir(part):
            roots.append(os.path.normpath(part))
    return roots


def _fixed_drives() -> list[str]:
    """本机固定磁盘根目录（Windows 盘符；非 Windows 返回 ['/']）。"""
    if os.name != "nt":
        return ["/"]
    out = []
    for letter in string.ascii_uppercase:
        root = f"{letter}:\\"
        try:
            if os.path.isdir(root):
                out.append(root)
        except OSError:
            pass
    return out


def _drive_roots_for_scan(known_dirs: list[str]) -> list[str]:
    """扫描顺序：环境变量追加根 → 已用目录所在盘 → 其它固定盘（C 盘放最后）。"""
    ordered: list[str] = []
    seen = set()

    def add(root: str):
        root = os.path.normpath(root)
        if not _existing_dir(root):
            return
        key = os.path.normcase(root)
        if key in seen:
            return
        seen.add(key)
        ordered.append(root)

    for r in _env_extra_roots():
        add(r)
    for d in known_dirs:
        drive, _rest = os.path.splitdrive(d)
        if drive:
            add(drive + os.sep)
    others = [r for r in _fixed_drives() if os.path.normcase(r) != os.path.normcase("c:\\")]
    c_drive = [r for r in _fixed_drives() if os.path.normcase(r) == os.path.normcase("c:\\")]
    for r in others + c_drive:
        add(r)
    return ordered


def _skip_dir_name(name: str, depth: int) -> bool:
    low = name.lower()
    if low in _SKIP_DIRS:
        return True
    if name.startswith(".") or name.startswith("$"):
        return True
    if depth == 0 and low == "system volume information":
        return True
    return False


def _scan_roots_for(name: str, kind: str, roots: list[str],
                    max_depth: int = _SCAN_MAX_DEPTH,
                    budget: float = _SCAN_BUDGET_SECONDS) -> str | None:
    """广度优先扫描 roots 下与 name 同名的文件夹（kind='dir'）或文件（kind='file'）。
    返回命中的绝对路径（文件返回所在目录之外的完整路径，由调用方取父目录）。"""
    deadline = time.monotonic() + budget
    target = name.lower() if os.name == "nt" else name
    for root in roots:
        queue: deque[tuple[str, int]] = deque([(root, 0)])
        while queue:
            if time.monotonic() > deadline:
                return None
            cur, depth = queue.popleft()
            if depth >= max_depth:
                continue
            subdirs = []
            try:
                with os.scandir(cur) as it:
                    for entry in it:
                        if time.monotonic() > deadline:
                            return None
                        try:
                            is_dir = entry.is_dir(follow_symlinks=False)
                        except OSError:
                            continue
                        nm = entry.name
                        key = nm.lower() if os.name == "nt" else nm
                        if is_dir:
                            if kind == "dir" and key == target:
                                return entry.path
                            if not _skip_dir_name(nm, depth):
                                subdirs.append(entry.path)
                        elif kind == "file" and key == target:
                            return entry.path
            except OSError:
                continue
            # 同一层内按名称排序，保证结果稳定可复现
            subdirs.sort(key=lambda p: os.path.basename(p).lower())
            for p in subdirs:
                queue.append((p, depth + 1))
    return None


def _valid_name(name: str) -> str:
    name = str(name or "").strip()
    if not name or name in (".", "..") or any(ch in name for ch in '/\\:*?"<>|'):
        raise ToolError("文件夹名称无效")
    return name


def resolve_by_name(session, name: str, kind: str = "dir") -> dict:
    """按名称定位拖入的文件夹（或文件所在目录）。

    返回 {"resolved": 绝对路径或 None, "via": "parent"|"scan"|None, "hintDir": 建议初始目录}
    """
    name = _valid_name(name)
    kind = "file" if str(kind).lower() == "file" else "dir"
    candidates = candidate_dirs(session)

    # 1) 已用目录附近
    for parent in candidates:
        hit = os.path.join(parent, name)
        try:
            if kind == "dir" and os.path.isdir(hit):
                return {"resolved": os.path.normpath(hit), "via": "parent", "hintDir": parent}
            if kind == "file" and os.path.isfile(hit):
                return {"resolved": os.path.normpath(parent), "via": "parent", "hintDir": parent}
        except OSError:
            continue

    # 2) 有界扫描磁盘
    roots = _drive_roots_for_scan(candidates)
    hit = _scan_roots_for(name, kind, roots)
    if hit:
        target = os.path.normpath(hit if kind == "dir" else os.path.dirname(hit))
        return {"resolved": target, "via": "scan", "hintDir": os.path.dirname(target)}

    # 3) 没找到：给出建议的初始目录，前端直接弹原生选择框
    hint = ""
    for d in candidates:
        if _existing_dir(d):
            hint = d
            break
    if not hint:
        extra = _env_extra_roots()
        if extra:
            hint = extra[0]
    return {"resolved": None, "via": None, "hintDir": hint}