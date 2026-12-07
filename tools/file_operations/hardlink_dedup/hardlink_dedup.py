#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
硬链接去重（瘦身）工具
======================

递归扫描一个文件夹，把「内容完全相同」的图片合并成硬链接：
同一份数据只保留一个真实副本，其余路径变成指向它的链接，不额外占空间。

安全设计
--------
* 默认是预览模式，只打印报告，不动任何文件；加 --apply 或交互确认才执行。
* 每个文件都是「在目标目录建临时硬链接 → 原子替换」，失败时原文件保持原样。
* 只合并经过完整 SHA-256 校验的内容；大小不同、内容不同的一律不碰。
* 每次执行在扫描根目录写 _hardlink_dedup/manifest-*.json，记录
  「保留文件 ↔ 被合并文件 ↔ 哈希」。用 --restore 可把链接恢复成独立文件。
* 已经在同一 inode 上的多个路径按一份物理数据计算，重复运行不会虚报节省量。

用法
----
    # 交互式（推荐）：不带参数运行，按提示输入路径
    python hardlink_dedup.py

    # 先看报告
    python hardlink_dedup.py "J:\\save\\现实\\test"

    # 真正执行
    python hardlink_dedup.py "J:\\save\\现实\\test" --apply

    # 还原
    python hardlink_dedup.py --restore "J:\\save\\现实\\test\\_hardlink_dedup\\manifest-20261207-190000.json"

参数
----
    --apply              真正执行（默认只预览）
    -y, --yes            跳过确认
    --jobs N             并行哈希线程数，默认 min(CPU, 16)
    --min-size BYTES     只处理不小于该大小的文件（默认 1 MiB，0 = 全部图片）
    --restore MANIFEST   按清单还原
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

IMAGE_EXTS = {
    ".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".bmp", ".gif", ".webp",
    ".tif", ".tiff", ".ico", ".heic", ".heif", ".avif", ".tga", ".ppm",
    ".pgm", ".pbm", ".dds", ".exr",
}

READ_CHUNK = 4 * 1024 * 1024
SAMPLE = 16 * 1024
TMP_SUFFIX = ".__hld_tmp"
MANIFEST_DIR = "_hardlink_dedup"
MAX_JOBS = 16
DEFAULT_MIN_SIZE = 1024 * 1024

if os.name == "nt":
    try:  # 让 Windows 终端支持颜色
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.SetConsoleMode(k32.GetStdHandle(-11), 7)
    except Exception:
        pass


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


def norm(path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def sha256_file(path, limit: int | None = None) -> str:
    h = hashlib.sha256()
    left = limit
    with open(path, "rb") as f:
        while True:
            n = READ_CHUNK if left is None else min(READ_CHUNK, left)
            if n <= 0:
                break
            buf = f.read(n)
            if not buf:
                break
            h.update(buf)
            if left is not None:
                left -= len(buf)
    return h.hexdigest()


def quick_sig(path, size: int):
    """抽样指纹：只读头/中/尾各 SAMPLE 字节；小文件直接整体算。"""
    if size <= SAMPLE * 3:
        return sha256_file(path), True
    h = hashlib.sha256()
    with open(path, "rb") as f:
        h.update(f.read(SAMPLE))
        f.seek(size // 2)
        h.update(f.read(SAMPLE))
        f.seek(size - SAMPLE)
        h.update(f.read(SAMPLE))
    return h.hexdigest(), False


def make_writable(p: Path) -> None:
    try:
        mode = os.stat(str(p)).st_mode
        os.chmod(str(p), mode | stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        pass


def remove_quietly(p: Path) -> None:
    try:
        if p.is_symlink() or p.exists():
            os.unlink(str(p))
    except OSError:
        try:
            os.chmod(str(p), stat.S_IWRITE)
            os.unlink(str(p))
        except OSError:
            pass


def is_samefile(a, b) -> bool:
    try:
        return os.path.samefile(str(a), str(b))
    except OSError:
        return False


def run_parallel(func, items, jobs: int, label: str):
    """多线程执行，结果顺序与输入一致。"""
    if not items:
        return []
    total = len(items)
    results: list = [None] * total
    show = total >= 200 and sys.stdout.isatty() and not os.environ.get("NO_PROGRESS")
    if jobs <= 1 or total < 8:
        for i, it in enumerate(items):
            results[i] = func(it)
            if show and i and i % 50 == 0:
                print(dim(f"  {label} {i}/{total} ..."), end="\r", flush=True)
        if show:
            print(" " * 46, end="\r")
        return results
    done = 0
    with ThreadPoolExecutor(max_workers=jobs) as ex:
        futs = [ex.submit(func, it) for it in items]
        for i, fut in enumerate(futs):
            results[i] = fut.result()
            done += 1
            if show and done % 50 == 0:
                print(dim(f"  {label} {done}/{total} ..."), end="\r", flush=True)
    if show:
        print(" " * 46, end="\r")
    return results


# ---------------------------------------------------------------- 扫描

class Ent:
    """一份物理数据；多个路径共享 inode 时合并为一个条目。"""
    __slots__ = ("paths", "size", "digest", "sig", "complete")

    def __init__(self, path: Path, size: int):
        self.paths = [path]
        self.size = size
        self.digest = ""
        self.sig = ""
        self.complete = False

    @property
    def path(self) -> Path:
        return self.paths[0]


def scan_entries(root: Path, min_size: int):
    info = {"files": 0, "physical": 0, "bytes": 0, "skipped": 0, "bad": 0,
            "symlink": 0}
    skip_prefix = norm(root / MANIFEST_DIR) + os.sep
    ents: list[Ent] = []
    by_inode: dict[tuple[int, int], Ent] = {}

    for dirpath, dirnames, filenames in os.walk(str(root)):
        dirnames[:] = [d for d in dirnames
                       if not norm(os.path.join(dirpath, d) + os.sep).startswith(skip_prefix)
                       and norm(os.path.join(dirpath, d)) != norm(root / MANIFEST_DIR)]
        for name in filenames:
            if os.path.splitext(name)[1].lower() not in IMAGE_EXTS:
                continue
            p = os.path.join(dirpath, name)
            try:
                # 符号链接可能指向外部（例如 control 图链接到输入文件夹），
                # 去重工具不处理，避免把外部数据卷进来或产生意外链接。
                if os.path.islink(p):
                    info["symlink"] += 1
                    continue
                st = os.stat(p)
            except OSError:
                info["bad"] += 1
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            if st.st_size <= 0 or st.st_size < min_size:
                info["skipped"] += 1
                continue
            info["files"] += 1
            info["bytes"] += st.st_size

            # 已经有多个硬链接的路径视为同一份数据，只算一次
            key = (st.st_dev, st.st_ino)
            if st.st_nlink > 1 and st.st_ino:
                prev = by_inode.get(key)
                if prev is not None:
                    prev.paths.append(Path(p))
                    continue
            ent = Ent(Path(p), st.st_size)
            if st.st_nlink > 1 and st.st_ino:
                by_inode[key] = ent
            ents.append(ent)

    info["physical"] = len(ents)
    return ents, info


# ---------------------------------------------------------------- 比对

def build_groups(ents: list[Ent], jobs: int, min_size: int):
    st = {"read_bytes": 0, "quick": 0, "full": 0}
    t0 = time.perf_counter()
    by_size: dict[int, list[Ent]] = defaultdict(list)
    for e in ents:
        by_size[e.size].append(e)
    multi = {sz: es for sz, es in by_size.items() if len(es) > 1}

    def _quick(e: Ent):
        try:
            sig, complete = quick_sig(e.path, e.size)
            return e, sig, complete, (e.size if complete else SAMPLE * 3), None
        except OSError as ex:
            return e, None, False, 0, str(ex)

    def _full(e: Ent):
        try:
            return e, sha256_file(e.path), e.size, None
        except OSError as ex:
            return e, None, 0, str(ex)

    cand = [e for es in multi.values() for e in es]
    if cand:
        print(dim(f"  抽样比对 {len(cand)} 个同尺寸候选（{jobs} 线程）..."))
        for e, sig, complete, nread, err in run_parallel(_quick, cand, jobs, "抽样"):
            st["read_bytes"] += nread
            st["quick"] += 1
            if err or sig is None:
                print(red(f"  读取失败 {e.path}: {err}"))
                continue
            e.sig, e.complete = sig, complete
            if complete:
                e.digest = sig

    need_full: list[Ent] = []
    for es in multi.values():
        buckets: dict[str, list[Ent]] = defaultdict(list)
        for e in es:
            key = e.digest or e.sig
            if key:
                buckets[key].append(e)
        for _k, es2 in buckets.items():
            if len(es2) > 1:
                need_full.extend([e for e in es2 if not e.complete])

    if need_full:
        print(dim(f"  整文件校验 {len(need_full)} 个（抽样未能区分）..."))
        for e, dg, nread, err in run_parallel(_full, need_full, jobs, "校验"):
            st["read_bytes"] += nread
            st["full"] += 1
            if err or dg is None:
                print(red(f"  读取失败 {e.path}: {err}"))
                continue
            e.digest = dg

    groups: dict[str, list[Ent]] = defaultdict(list)
    for e in ents:
        if e.digest:
            groups[e.digest].append(e)
    st["seconds"] = time.perf_counter() - t0
    return {dg: es for dg, es in groups.items() if len(es) > 1}, st


# ---------------------------------------------------------------- 执行

def place_hardlink(keeper: Path, target: Path) -> None:
    """把 target 原子替换为指向 keeper 的硬链接；失败时 target 原样保留。"""
    tmp = target.with_name(target.name + TMP_SUFFIX)
    remove_quietly(tmp)
    try:
        os.link(str(keeper), str(tmp))
        make_writable(target)
        os.replace(str(tmp), str(target))
    except OSError:
        remove_quietly(tmp)
        raise


def apply_groups(root: Path, groups: dict[str, list[Ent]], manifest_path: Path,
                 min_size: int) -> dict:
    stats = {"groups": 0, "linked": 0, "already": 0, "failed": 0,
             "reclaimed": 0, "failures": []}
    entries: list[dict] = []
    flushed = 0
    created_at = time.strftime("%Y-%m-%d %H:%M:%S")

    def flush():
        nonlocal flushed
        payload = {"root": str(root), "created": created_at,
                   "mode": "hardlink", "min_size": min_size,
                   "entries": entries}
        tmp = manifest_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), "utf-8")
        os.replace(str(tmp), str(manifest_path))
        flushed = len(entries)

    try:
        for digest, es in groups.items():
            keeper = min((e.path for e in es),
                         key=lambda p: (len(str(p)), str(p)))
            try:
                keeper_size = os.stat(str(keeper)).st_size
            except OSError:
                continue
            if keeper_size != es[0].size:
                continue
            linked_paths: list[str] = []
            for ent in es:
                for p in ent.paths:
                    if norm(p) == norm(keeper) or is_samefile(keeper, p):
                        stats["already"] += 1
                        continue
                    try:
                        if os.stat(str(p)).st_size != keeper_size:
                            raise OSError("大小在扫描后发生变化")
                        place_hardlink(keeper, p)
                        stats["linked"] += 1
                        stats["reclaimed"] += keeper_size
                        linked_paths.append(str(p))
                        print(green(f"  ✓ {p}"), dim("→ 已合并"))
                    except OSError as e:
                        stats["failed"] += 1
                        stats["failures"].append({"path": str(p), "reason": str(e)})
                        print(red(f"  ✗ {p}  ({e})"))
            if linked_paths:
                stats["groups"] += 1
                entries.append({"sha256": digest, "size": keeper_size,
                                "keeper": str(keeper), "links": linked_paths})
                if len(entries) - flushed >= 200:
                    try:
                        flush()
                    except OSError as e:
                        print(yellow(f"  ! 清单写入失败（继续处理）: {e}"))
    finally:
        if entries:
            try:
                flush()
            except OSError as e:
                print(red(f"  ✗ 清单写入失败: {manifest_path} -> {e}"))
    return stats


def restore_from(manifest: Path) -> int:
    data = json.loads(manifest.read_text("utf-8"))
    entries = data.get("entries", [])
    print(bold(f"还原清单: {manifest}"))
    print(f"扫描根目录: {data.get('root')}")
    print(f"条目数: {len(entries)}")
    ok = skip = fail = 0
    for entry in entries:
        keeper = Path(entry["keeper"])
        links = [Path(p) for p in entry.get("links", [])]
        source = keeper if keeper.exists() else next(
            (p for p in links if p.exists()), None)
        if source is None:
            print(red(f"  ✗ 组内已无可用数据: {keeper}"))
            fail += len(links)
            continue
        for p in links:
            if not p.exists():
                skip += 1
                continue
            try:
                tmp = p.with_name(p.name + TMP_SUFFIX)
                remove_quietly(tmp)
                # 复制成独立文件（保留修改时间），再原子替换链接
                shutil.copy2(str(source), str(tmp))
                make_writable(p)
                os.replace(str(tmp), str(p))
                ok += 1
                print(green(f"  ✓ {p}"))
            except OSError as ex:
                remove_quietly(p.with_name(p.name + TMP_SUFFIX))
                print(red(f"  ✗ {p}  ({ex})"))
                fail += 1
    print()
    print(f"还原完成：成功 {ok}，跳过 {skip}，失败 {fail}")
    if ok:
        print(yellow("提示：确认文件都正常后，可自行删除 _hardlink_dedup 清单目录。"))
    return 0 if fail == 0 else 1


# ---------------------------------------------------------------- 交互

def ask_folder() -> Path:
    print(bold("硬链接去重瘦身工具"))
    print(dim("  把内容完全相同的图片合并为硬链接，释放重复占用的空间。"))
    print()
    while True:
        s = input("请输入要扫描的根文件夹路径（回车 = 当前目录 "
                  + os.getcwd() + "）:\n> ").strip()
        s = s.strip('"').strip("'").strip()
        p = Path(os.path.expanduser(s)) if s else Path(os.getcwd())
        if p.is_dir():
            return p.resolve()
        print(red(f"  路径不存在或不是文件夹: {p}\n"))


def ask_yes(question: str, default_no: bool = True) -> bool:
    hint = "[y/N]" if default_no else "[Y/n]"
    try:
        ans = input(f"{question} {hint} ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return not default_no
    if not ans:
        return not default_no
    return ans in ("y", "yes", "是", "1")


# ---------------------------------------------------------------- 主流程

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="扫描文件夹并把完全相同的图片合并为硬链接（默认只预览）")
    ap.add_argument("folder", nargs="?", help="要扫描的根文件夹（不给则交互输入）")
    ap.add_argument("--apply", action="store_true", help="真正执行")
    ap.add_argument("-y", "--yes", action="store_true", help="跳过确认")
    ap.add_argument("--jobs", type=int, default=min(os.cpu_count() or 4, MAX_JOBS),
                    help=f"并行哈希线程数，默认 min(CPU,{MAX_JOBS})")
    ap.add_argument("--min-size", type=int, default=DEFAULT_MIN_SIZE,
                    help=f"只处理不小于该字节数的文件（默认 {DEFAULT_MIN_SIZE}）")
    ap.add_argument("--restore", metavar="MANIFEST", help="按清单还原")
    args = ap.parse_args(argv)

    if args.restore:
        return restore_from(Path(args.restore))

    root = (Path(os.path.expanduser(args.folder)).resolve()
            if args.folder else ask_folder())
    if not root.is_dir():
        print(red(f"不是文件夹: {root}"))
        return 2
    if root.parent == root:
        print(red("出于安全考虑，拒绝直接扫描盘符根目录，请指定具体文件夹。"))
        return 2

    print()
    print(bold("① 扫描"))
    t0 = time.perf_counter()
    ents, info = scan_entries(root, max(0, args.min_size))
    if not ents:
        print(yellow("  没有可处理的图片文件。"))
        return 1
    print(f"  图片 {bold(str(info['files']))} 个，共 {human_size(info['bytes'])}"
          f"（{info['physical']} 份独立数据）")
    if info["skipped"]:
        print(dim(f"  小于 {human_size(args.min_size)} 的 {info['skipped']} 个文件已跳过"))
    if info["bad"]:
        print(dim(f"  {info['bad']} 个无法访问"))
    if info["symlink"]:
        print(dim(f"  {info['symlink']} 个符号链接已跳过（不处理外部目标）"))
    print(dim(f"  用时 {time.perf_counter() - t0:.2f}s"))

    print()
    print(bold("② 按内容比对"))
    groups, hst = build_groups(ents, max(1, args.jobs), args.min_size)
    reclaim = sum(es[0].size * (len(es) - 1) for es in groups.values())
    dup_paths = sum(len(e.paths) for es in groups.values() for e in es[1:])
    print(f"  完全相同的组: {bold(str(len(groups)))} 组，涉及 {dup_paths} 个重复文件")
    print(f"  预计释放:  {bold(green(human_size(reclaim)))}")
    print(dim(f"  用时 {hst['seconds']:.2f}s，实际读取 {human_size(hst['read_bytes'])}"
              f"（抽样 {hst['quick']}，整文件 {hst['full']}）"))

    if groups:
        print()
        print(bold("③ 重复明细") + dim("（最多显示 15 组）"))
        shown = 0
        for digest, es in sorted(groups.items(), key=lambda kv: -kv[1][0].size * (len(kv[1]) - 1)):
            if shown >= 15:
                break
            shown += 1
            paths = [p for e in es for p in e.paths]
            print(f"  [{shown}] {len(es)} 份 × {human_size(es[0].size)}"
                  f" → 可省 {human_size(es[0].size * (len(es) - 1))}")
            for p in paths[:6]:
                print(dim(f"      {p}"))
            if len(paths) > 6:
                print(dim(f"      ... 还有 {len(paths) - 6} 个"))
        if len(groups) > 15:
            print(dim(f"  ... 还有 {len(groups) - 15} 组未显示"))

    if not groups:
        print(green("  没有需要合并的文件，一切已就绪。"))
        return 0

    if not args.apply:
        print()
        if not sys.stdin.isatty():
            print(yellow("当前非交互环境，未做任何修改。确认无误后加 --apply 执行。"))
            return 0
        if not ask_yes("是否现在执行合并？"):
            print("已取消，未做任何修改。")
            return 0
    elif not args.yes and sys.stdin.isatty():
        if not ask_yes("确认执行？重复文件将被替换为硬链接。"):
            print("已取消，未做任何修改。")
            return 0

    manifest_dir = root / MANIFEST_DIR
    manifest_dir.mkdir(parents=True, exist_ok=True)
    manifest = manifest_dir / f"manifest-{time.strftime('%Y%m%d-%H%M%S')}.json"
    print()
    print(bold("④ 执行"))
    stats = apply_groups(root, groups, manifest, max(0, args.min_size))

    print()
    print(bold("完成"))
    print(f"  合并组数:   {stats['groups']}")
    print(f"  链接成功:   {stats['linked']} 个（已是链接跳过 {stats['already']} 个）")
    if stats["failed"]:
        print(red(f"  失败:       {stats['failed']} 个"))
    print(f"  实际释放:   {bold(green(human_size(stats['reclaimed'])))}")
    print(f"  清单:       {manifest}")
    print(dim("  如需还原: python " + os.path.basename(__file__) +
              ' --restore "' + str(manifest) + '"'))
    return 0 if stats["failed"] == 0 else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n已中断（已完成的合并会保留在清单里，可用 --restore 还原）。")
        sys.exit(130)
