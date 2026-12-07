#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
原图统一库迁移工具
==================

把已有输出任务里的 control 原图收进统一原图库，原位置换成指向库文件的
硬链接。库和输出目录在同一个盘时，全程只建立链接、不复制图片数据。

工作原理
--------
1. 递归找出根目录下所有 control 文件夹里的图片；
2. 按完整 SHA-256 归组：同一内容只应存在一份真实数据；
3. 每份内容在库里存一份（库路径 = <库>/<哈希前2位>/<哈希>__<原文件名>）；
   库里没有时，直接把第一个 control 文件硬链接进库（零复制）；
4. 同一内容的其它 control 路径全部替换成指向库文件的硬链接；
5. 原图库本身就是"是否已收录"的索引，下次扫描库目录即可重建。

安全设计
--------
* 默认只预览、不动任何文件；加 --apply 或交互确认才执行。
* 所有替换都是「临时硬链接 → 原子替换」，失败时原文件保持原样。
* 只处理普通图片文件；符号链接和 0 字节文件跳过。
* 库里写入后会核对大小（链接方式不重复读；复制方式会核对完整哈希）。
* 每次执行写一份迁移报告到库目录，记录处理明细。

用法
----
    python control_pool_migrate.py "J:\\save\\现实\\test"
    python control_pool_migrate.py "J:\\save\\现实\\test" --apply
    python control_pool_migrate.py --pool "D:\\img_pool" "J:\\save"
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(TOOLS_DIR / "comfyui"))
from anime2real_core import (  # noqa: E402
    ControlPool,
    link_or_copy,
    sha256_file,
)

IMAGE_EXTS = {
    ".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".bmp", ".gif", ".webp",
    ".tif", ".tiff", ".ico", ".heic", ".heif", ".avif", ".tga", ".ppm",
    ".pgm", ".pbm", ".dds", ".exr",
}
DEFAULT_POOL = os.environ.get("ANIME2REAL_CONTROL_POOL",
                              r"J:\save\control_pool")
MAX_JOBS = 16


def _c(code: str, s: str) -> str:
    if os.environ.get("NO_COLOR") or not sys.stdout.isatty():
        return s
    return f"\033[{code}m{s}\033[0m"


def green(s):  return _c("32", s)
def yellow(s): return _c("33", s)
def red(s):    return _c("31", s)
def dim(s):    return _c("2", s)
def bold(s):   return _c("1", s)


def human_size(n: float) -> str:
    n = float(n)
    units = ["B", "KB", "MB", "GB", "TB", "PB"]
    i = 0
    while n >= 1024 and i < len(units) - 1:
        n /= 1024.0
        i += 1
    return f"{int(n)} {units[i]}" if i == 0 else f"{n:.2f} {units[i]}"


def find_control_dirs(root: Path) -> list[Path]:
    found = []
    for dirpath, dirnames, _ in os.walk(str(root)):
        if "control" in dirnames:
            found.append(Path(dirpath) / "control")
        dirnames[:] = [d for d in dirnames
                       if d not in ("control", "target", "_hardlink_dedup")]
    return found


def collect_images(control_dirs: list[Path]):
    files = []
    skipped = {"symlink": 0, "empty": 0, "bad": 0}
    for cdir in control_dirs:
        try:
            with os.scandir(cdir) as it:
                for e in it:
                    try:
                        if e.is_symlink():
                            skipped["symlink"] += 1
                            continue
                        if not e.is_file(follow_symlinks=False):
                            continue
                        ext = os.path.splitext(e.name)[1].lower()
                        if ext not in IMAGE_EXTS:
                            continue
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        skipped["bad"] += 1
                        continue
                    if st.st_size <= 0:
                        skipped["empty"] += 1
                        continue
                    files.append(Path(e.path))
        except OSError:
            skipped["bad"] += 1
    return files, skipped


def ask_folder() -> Path:
    print(bold("原图统一库迁移"))
    while True:
        s = input("请输入要迁移的输出根文件夹路径:\n> ").strip()
        s = s.strip('"').strip("'").strip()
        p = Path(os.path.expanduser(s)) if s else Path()
        if p.is_dir():
            return p.resolve()
        print(red(f"  路径不存在: {p}\n"))


def ask_yes(question: str) -> bool:
    try:
        ans = input(f"{question} [y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return ans in ("y", "yes", "是", "1")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="把已有任务的 control 原图统一收进原图库（默认只预览）")
    ap.add_argument("folder", nargs="?", help="输出根文件夹")
    ap.add_argument("--pool", default=DEFAULT_POOL, help="统一原图库路径")
    ap.add_argument("--apply", action="store_true", help="真正执行")
    ap.add_argument("-y", "--yes", action="store_true", help="跳过确认")
    ap.add_argument("--jobs", type=int,
                    default=min(os.cpu_count() or 4, MAX_JOBS))
    args = ap.parse_args(argv)

    root = (Path(os.path.expanduser(args.folder)).resolve()
            if args.folder else ask_folder())
    if not root.is_dir():
        print(red(f"不是文件夹: {root}"))
        return 2
    if root.parent == root:
        print(red("出于安全考虑，请指定具体的输出根文件夹，而不是盘符根目录。"))
        return 2
    pool_path = Path(os.path.expanduser(args.pool)).resolve()

    print()
    print(bold("① 扫描 control"))
    t0 = time.perf_counter()
    control_dirs = find_control_dirs(root)
    files, skipped = collect_images(control_dirs)
    total_bytes = 0
    for p in files:
        try:
            total_bytes += p.stat().st_size
        except OSError:
            pass
    print(f"  control 目录 {len(control_dirs)} 个，图片 {bold(str(len(files)))} 个"
          f"（{human_size(total_bytes)}）")
    if skipped["symlink"]:
        print(dim(f"  已跳过 {skipped['symlink']} 个符号链接"))
    if skipped["empty"]:
        print(dim(f"  已跳过 {skipped['empty']} 个空文件"))
    if skipped["bad"]:
        print(dim(f"  {skipped['bad']} 个无法访问"))
    print(dim(f"  用时 {time.perf_counter() - t0:.2f}s"))
    if not files:
        print(yellow("  没有可迁移的图片。"))
        return 1

    print()
    print(bold("② 计算内容哈希（用于判断是否已收录）"))
    jobs = max(1, args.jobs)
    groups: dict[str, list[Path]] = defaultdict(list)
    failed = []
    done = 0
    show = len(files) >= 200 and sys.stdout.isatty()

    def _hash(p: Path):
        try:
            return p, sha256_file(p), p.stat().st_size, None
        except OSError as ex:
            return p, None, 0, str(ex)

    with ThreadPoolExecutor(max_workers=jobs) as ex:
        for p, dg, size, err in ex.map(_hash, files):
            done += 1
            if err or not dg:
                failed.append((str(p), err))
            else:
                groups[dg].append(p)
            if show and done % 100 == 0:
                print(dim(f"  哈希 {done}/{len(files)} ..."), end="\r", flush=True)
    if show:
        print(" " * 46, end="\r")

    dup_files = sum(len(v) - 1 for v in groups.values())
    print(f"  唯一内容 {bold(str(len(groups)))} 份，重复文件 {dup_files} 个")
    if failed:
        print(red(f"  哈希失败 {len(failed)} 个"))

    pool = ControlPool(pool_path)
    known = sum(1 for dg in groups if dg in pool.entries)
    print(f"  原图库: {pool_path}")
    print(f"  库中已收录 {known}/{len(groups)} 份内容，本次需要新入库 "
          f"{len(groups) - known} 份")

    if not args.apply:
        print()
        if not sys.stdin.isatty():
            print(yellow("当前非交互环境，未做任何修改。确认无误后加 --apply 执行。"))
            return 0
        if not ask_yes("是否现在执行迁移？"):
            print("已取消，未做任何修改。")
            return 0
    elif not args.yes and sys.stdin.isatty():
        if not ask_yes("确认执行？原控制图将被替换为指向原图库的链接。"):
            print("已取消，未做任何修改。")
            return 0

    print()
    print(bold("③ 建立原图库并链接"))
    stats = {"pooled": 0, "already": 0, "hardlink": 0, "symlink": 0,
             "copy": 0, "failed": 0}
    failures = []
    report_entries = []
    report_path = (pool_path / f"_migrate-report-{time.strftime('%Y%m%d-%H%M%S')}.json")

    def flush_report():
        payload = {"root": str(root), "pool": str(pool_path),
                   "created": time.strftime("%Y-%m-%d %H:%M:%S"),
                   "total_files": len(files), "unique_contents": len(groups),
                   "stats": stats, "entries": report_entries}
        tmp = report_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), "utf-8")
        os.replace(str(tmp), str(report_path))

    for i, (digest, paths) in enumerate(groups.items(), 1):
        src = paths[0]
        try:
            existed = digest in pool.entries
            pool_file = pool.ensure(src, digest, src.name, link_source=True)
            if not existed:
                stats["pooled"] += 1
            for p in paths:
                try:
                    if os.path.samefile(str(pool_file), str(p)):
                        stats["already"] += 1
                        method = "already"
                    else:
                        method = link_or_copy(pool_file, p,
                                              prefer_hardlink=True,
                                              allow_symlink=True)
                        if method in ("hardlink", "symlink", "copy"):
                            stats[method] += 1
                        else:
                            stats["already"] += 1
                    report_entries.append({
                        "path": str(p), "sha256": digest,
                        "pool": os.path.relpath(pool_file, pool_path),
                        "link": method})
                except OSError as ex:
                    stats["failed"] += 1
                    failures.append((str(p), str(ex)))
                    print(red(f"  ✗ {p}  ({ex})"))
        except OSError as ex:
            stats["failed"] += len(paths)
            failures.append((str(src), str(ex)))
            print(red(f"  ✗ 无法入库 {src}  -> {ex}"))
        if i % 200 == 0:
            print(dim(f"  处理 {i}/{len(groups)} 组 ..."), end="\r", flush=True)
            try:
                flush_report()
            except OSError:
                pass
    print(" " * 46, end="\r")

    try:
        flush_report()
    except OSError as e:
        print(red(f"  ✗ 迁移报告写入失败: {e}"))

    print()
    print(bold("完成"))
    print(f"  新入库内容: {stats['pooled']} 份")
    print(f"  已是链接:   {stats['already']} 条")
    print(f"  新建硬链接: {stats['hardlink']} 条")
    if stats["symlink"]:
        print(f"  跨盘符号链接: {stats['symlink']} 条")
    if stats["copy"]:
        print(f"  跨盘复制:   {stats['copy']} 条")
    if stats["failed"]:
        print(red(f"  失败:       {stats['failed']} 条"))
    print(f"  报告:       {report_path}")
    return 0 if stats["failed"] == 0 else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n已中断（已建立的链接不受影响）。")
        sys.exit(130)
