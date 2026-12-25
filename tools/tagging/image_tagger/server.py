"""图片打标器 WebUI 的 Flask 服务与 REST API。"""

from __future__ import annotations

import hashlib
import io
import logging
import os
import string
import sys
import threading
import time
import traceback
from collections import deque
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_file
from PIL import Image, ImageOps

from core import config_store
from core.captioner import CaptionManager, request_caption as _request_caption  # noqa: F401
from core.workspace import IMAGE_EXT_SET, Workspace, WorkspaceError

BASE_DIR = Path(__file__).resolve().parent
WEBUI_DIR = BASE_DIR / "webui"

app = Flask(__name__, static_folder=str(WEBUI_DIR), static_url_path="/static")
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0
app.config["JSON_AS_ASCII"] = False
app.json.ensure_ascii = False

workspace = Workspace()
captions = CaptionManager(workspace)
log = logging.getLogger("image_tagger")

THUMB_SIZES = (200, 360, 520)

# 拖入文件夹定位：浏览器出于安全只暴露文件夹名与直接子项名，需要在本机反查真实路径。
# 先看已有打开目录附近 / 常见位置，再按层展开扫盘；扫盘设总时限与单根预算，避免卡死。
_FOLDER_SCAN_DEADLINE = 9.0
_FOLDER_NEAR_DEPTH = 4
_FOLDER_NEAR_BUDGET = 8000
_FOLDER_DRIVE_DEPTH = 5
_FOLDER_DRIVE_BUDGET = 20000
_FOLDER_SKIP_DIRS = {
    "windows", "$recycle.bin", "system volume information", "program files",
    "program files (x86)", "programdata", "appdata", "node_modules", ".git",
    ".venv", "venv", "__pycache__", "site-packages", "dist-packages",
    "$windows.~bt", "windows.old", "recovery", "perflogs", "msocache",
    "onedrivetemp", "config.msi", "temp", "tmp", ".cache", "system32", "winsxs",
}

# 文件夹浏览器里隐藏的系统目录（Windows 用户目录下的兼容性联接 / 缓存目录）
HIDDEN_DIR_NAMES = {
    "appdata", "application data", "cookies", "local settings", "my documents",
    "nethood", "printhood", "recent", "sendto", "start menu", "templates",
    "documents and settings", "$recycle.bin", "system volume information",
    "msocache", "perflogs", "config.msi", "onedrivetemp", "anaconda3",
    # 用户主目录下与图片无关的常见文件夹，避免文件夹选择器里刷屏
    "contacts", "favorites", "links", "searches", "saved games", "doubao",
    "ansel", "3d objects", "packages",
}


# --------------------------------------------------------------------------- #
# 统一响应 / 错误处理
# --------------------------------------------------------------------------- #
def ok(**payload):
    payload.setdefault("ok", True)
    return jsonify(payload)


def fail(message: str, status: int = 400):
    return jsonify({"ok": False, "error": message}), status


@app.errorhandler(WorkspaceError)
def _handle_workspace_error(exc: WorkspaceError):
    return fail(str(exc), 400)


@app.errorhandler(ValueError)
def _handle_value_error(exc: ValueError):
    return fail(str(exc), 400)


@app.errorhandler(404)
def _handle_404(_exc):
    if request.path.startswith("/api/"):
        return fail("接口不存在", 404)
    return fail("页面不存在", 404)


@app.errorhandler(500)
def _handle_500(_exc):
    return fail("服务内部错误，请查看启动控制台的日志", 500)


def body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


# --------------------------------------------------------------------------- #
# 页面入口
# --------------------------------------------------------------------------- #
@app.get("/")
def index():
    resp = send_file(WEBUI_DIR / "index.html")
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp


@app.get("/favicon.ico")
def favicon():
    path = WEBUI_DIR / "favicon.svg"
    if path.exists():
        return send_file(path, mimetype="image/svg+xml")
    abort(404)


# --------------------------------------------------------------------------- #
# 工作区 / 文件夹
# --------------------------------------------------------------------------- #
@app.get("/api/state")
def api_state():
    workspace.load_last_session()
    snap = workspace.snapshot()
    snap["presets"] = config_store.load_presets()
    snap["hasConfig"] = bool(config_store.load_config().get("model_name"))
    return ok(**snap)


@app.post("/api/shutdown")
def api_shutdown():
    """由网页右上角「退出程序」调用：结束本地服务（控制台窗口随之关闭）。"""
    try:
        captions.cancel()
    except Exception:
        pass

    def _exit_soon():
        time.sleep(0.45)  # 留出时间把响应发回浏览器
        os._exit(0)

    threading.Thread(target=_exit_soon, daemon=True).start()
    return ok(message="服务已停止")


@app.post("/api/folder/open")
def api_folder_open():
    data = body()
    append = bool(data.get("append"))
    snap = workspace.open_folder(str(data.get("path", "")), append=append)
    snap["presets"] = config_store.load_presets()
    return ok(**snap)


@app.post("/api/sync")
def api_sync():
    snap = workspace.sync()
    snap["presets"] = config_store.load_presets()
    return ok(**snap)


@app.get("/api/fs/list")
def api_fs_list():
    raw = (request.args.get("path") or "").strip().strip('"')
    p = Path(raw).expanduser() if raw else Path.home()
    try:
        p = p.resolve()
    except OSError:
        pass
    if not p.exists():
        return fail(f"路径不存在：{p}", 404)
    if not p.is_dir():
        return fail(f"不是文件夹：{p}", 400)

    dirs = []
    try:
        children = sorted(p.iterdir(), key=lambda c: c.name.lower())
    except OSError as exc:
        return fail(f"无法读取目录：{exc}", 403)
    for child in children:
        name = child.name
        if name.startswith(".") or name.startswith("$") or name.lower() in HIDDEN_DIR_NAMES:
            continue
        try:
            if not child.is_dir():
                continue
        except OSError:
            continue
        image_count = 0
        try:
            with os.scandir(child) as it:
                for de in it:
                    try:
                        if de.is_file() and Path(de.name).suffix.lower() in IMAGE_EXT_SET:
                            image_count += 1
                    except OSError:
                        continue
        except OSError:
            image_count = -1
        dirs.append({"name": name, "path": str(child), "imageCount": image_count})

    drives = []
    if os.name == "nt":
        for letter in string.ascii_uppercase:
            root = f"{letter}:\\"
            if os.path.exists(root):
                drives.append(root)

    quick = []
    home = Path.home()
    for label, path in (
        ("桌面", home / "Desktop"),
        ("下载", home / "Downloads"),
        ("文档", home / "Documents"),
        ("图片", home / "Pictures"),
        ("用户目录", home),
    ):
        try:
            if path.is_dir():
                quick.append({"name": label, "path": str(path)})
        except OSError:
            continue

    parent = str(p.parent) if p.parent != p else None
    return ok(
        path=str(p),
        parent=parent,
        isRoot=parent is None,
        dirs=dirs,
        drives=drives,
        quick=quick,
        dirCount=len(dirs),
    )


def _local_drive_roots() -> list[str]:
    """Windows 本地磁盘根（跳过光驱 / 网络盘，避免拖慢扫盘）。"""
    roots: list[str] = []
    if os.name != "nt":
        return roots
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        for letter in string.ascii_uppercase:
            root = f"{letter}:\\"
            try:
                if not os.path.exists(root):
                    continue
                # DRIVE_FIXED=3, DRIVE_REMOVABLE=2；网络/光驱/未知一律跳过
                if kernel32.GetDriveTypeW(ctypes.c_wchar_p(root)) not in (2, 3):
                    continue
            except OSError:
                continue
            roots.append(root)
    except Exception:  # noqa: BLE001
        return [f"{c}:\\" for c in string.ascii_uppercase if os.path.exists(f"{c}:\\")]
    return roots


def _folder_child_overlap(folder: str, wanted: set[str], limit: int = 500) -> int:
    """拖入目录时浏览器能读到直接子项名；统计候选目录命中了几个，用于验身。"""
    if not wanted:
        return 0
    hit = 0
    try:
        with os.scandir(folder) as it:
            for i, e in enumerate(it):
                if i >= limit:
                    break
                if e.name.lower() in wanted:
                    hit += 1
    except OSError:
        return 0
    return hit


def _search_folder_hits(
    name: str, shallow_roots: list[str], near_roots: list[str], drive_roots: list[str],
    wanted: set[str], deadline: float,
) -> list[tuple[str, int, float]]:
    """按名字找目录，返回 [(绝对路径, 子项命中数, mtime)]，子项命中多者排前。"""
    target = name.lower()
    results: list[tuple[str, int, float]] = []
    seen_paths: set[str] = set()

    def add(path: str) -> None:
        try:
            ap = os.path.abspath(path)
        except OSError:
            return
        key = os.path.normcase(ap)
        if key in seen_paths:
            return
        try:
            if not os.path.isdir(ap):
                return
            mt = os.stat(ap).st_mtime
        except OSError:
            return
        seen_paths.add(key)
        results.append((ap, _folder_child_overlap(ap, wanted), mt))

    # 一级命中：所有候选根目录的直接子目录
    for root in shallow_roots:
        try:
            add(os.path.join(root, name))
        except OSError:
            continue

    def scan(root: str, depth: int, budget: int) -> None:
        if not root or not os.path.isdir(root):
            return
        visited: set[str] = set()
        queue: deque[tuple[str, int]] = deque([(root, 0)])
        scanned = 0
        while queue:
            if time.time() > deadline:
                return
            cur, level = queue.popleft()
            if level >= depth:
                continue
            key = os.path.normcase(cur)
            if key in visited:
                continue
            visited.add(key)
            try:
                with os.scandir(cur) as it:
                    for e in it:
                        scanned += 1
                        if scanned > budget:
                            return
                        if scanned % 512 == 0 and time.time() > deadline:
                            return
                        try:
                            is_dir = e.is_dir()
                        except OSError:
                            continue
                        if not is_dir:
                            continue
                        low = e.name.lower()
                        if low == target:
                            add(e.path)
                            continue  # 命中目录不再往里钻
                        if low in _FOLDER_SKIP_DIRS or low.startswith((".", "$")):
                            continue
                        queue.append((e.path, level + 1))
            except OSError:
                continue

    # 先扫已有目录 / 主目录附近（通常就在这里），再逐盘兜底（每盘独立预算，互不挤占）
    for root in near_roots:
        if time.time() > deadline:
            break
        scan(root, _FOLDER_NEAR_DEPTH, _FOLDER_NEAR_BUDGET)
    for root in drive_roots:
        if time.time() > deadline:
            break
        scan(root, _FOLDER_DRIVE_DEPTH, _FOLDER_DRIVE_BUDGET)

    results.sort(key=lambda it: (it[1], it[2]), reverse=True)
    return results


@app.get("/api/fs/resolve")
def api_fs_resolve():
    """把浏览器拖入的文件夹名定位成真实路径。

    浏览器拖拽只给文件夹名（安全限制），这里结合拖入时读到的直接子项名做验身，
    优先在已打开目录附近与主目录找，找不到再逐盘按层扫描；仍没有就返回 404，
    由前端提示用资源管理器 Ctrl+C → 页面 Ctrl+V 读取真实路径。
    """
    name = (request.args.get("name") or "").strip().strip('"')
    hint = (request.args.get("hint") or "").strip().strip('"')
    child_names = [c for c in (request.args.get("children") or "").split("|") if c][:40]
    if not name or name in (".", "..") or any(ch in name for ch in "/\\:*?\"<>|\n\r"):
        return fail("无效的文件夹名称", 400)
    # 直接传完整路径时直接返回
    if os.path.isabs(name) and os.path.isdir(name):
        return ok(path=os.path.abspath(name), matches=1, multiple=False,
                  candidates=[os.path.abspath(name)], verified=True)
    wanted = {c.lower() for c in child_names if c}

    shallow_roots: list[str] = []
    near_roots: list[str] = []
    drive_roots: list[str] = []
    seen_shallow: set[str] = set()
    seen_near: set[str] = set()
    seen_drive: set[str] = set()

    def add_root(path: str, near: bool = False, drive: bool = False) -> None:
        if not isinstance(path, str) or not path.strip():
            return
        try:
            ap = os.path.abspath(os.path.expanduser(path.strip()))
        except OSError:
            return
        if not os.path.isdir(ap):
            return
        key = os.path.normcase(ap)
        if key not in seen_shallow:
            seen_shallow.add(key)
            shallow_roots.append(ap)
        if near and key not in seen_near:
            seen_near.add(key)
            near_roots.append(ap)
        if drive and key not in seen_drive:
            seen_drive.add(key)
            drive_roots.append(ap)

    # 提示路径（当前文件夹 / 文件夹弹窗所在目录）及其往上一两层
    if hint:
        try:
            hp = Path(hint).expanduser()
            hp = hp.resolve()
            cur = hp if hp.is_dir() else hp.parent
            for _ in range(3):
                add_root(str(cur), near=True)
                if cur.parent == cur:
                    break
                cur = cur.parent
        except OSError:
            pass

    # 已打开 / 最近访问文件夹及其上级
    try:
        with workspace.lock:
            folders = list(workspace.folders)
            recents = list(workspace.recents)
    except Exception:  # noqa: BLE001
        folders, recents = [], []
    for folder in folders + recents:
        add_root(folder, near=True)
        try:
            add_root(str(Path(folder).parent), near=True)
            add_root(str(Path(folder).parent.parent), near=True)
        except OSError:
            continue

    home = str(Path.home())
    add_root(home, near=True)
    for sub in ("Desktop", "Downloads", "Documents", "Pictures", "桌面", "下载", "文档", "图片"):
        add_root(os.path.join(home, sub), near=True)

    for root in _local_drive_roots():
        add_root(root, drive=True)
    # 整盘根只做直接子目录检查和专门扫盘，不占近邻扫描预算
    drive_keys = {os.path.normcase(d) for d in drive_roots}
    near_roots = [r for r in near_roots if os.path.normcase(r) not in drive_keys]

    deadline = time.time() + _FOLDER_SCAN_DEADLINE
    hits = _search_folder_hits(name, shallow_roots, near_roots, drive_roots, wanted, deadline)
    if not hits:
        return fail(f"没有在本机找到名为「{name}」的文件夹", 404)
    if wanted:
        matched = [h for h in hits if h[1] > 0]
        if not matched:
            # 同名文件夹的内容和刚拖入的完全对不上，宁可不选也不乱猜
            return fail(f"找到同名文件夹但与拖入内容不一致，无法确认「{name}」的位置", 404)
        hits = matched
    best = hits[0]
    return ok(
        path=best[0],
        matches=len(hits),
        multiple=len(hits) > 1,
        candidates=[h[0] for h in hits[:6]],
        verified=bool(wanted and best[1] > 0),
    )


def _clipboard_paths(limit: int = 16) -> list[str]:
    """读 Windows 剪贴板里的文件/文件夹路径（CF_HDROP）。"""
    if os.name != "nt":
        return []
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        shell32 = ctypes.windll.shell32
        user32.OpenClipboard.argtypes = [wintypes.HWND]
        user32.OpenClipboard.restype = wintypes.BOOL
        user32.GetClipboardData.argtypes = [wintypes.UINT]
        user32.GetClipboardData.restype = ctypes.c_void_p
        user32.CloseClipboard.restype = wintypes.BOOL
    except Exception:  # noqa: BLE001
        return []
    opened = False
    for _ in range(5):
        if user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.05)
    if not opened:
        return []
    paths: list[str] = []
    try:
        handle = user32.GetClipboardData(15)  # CF_HDROP
        if not handle:
            return []
        count = shell32.DragQueryFileW(ctypes.c_void_p(handle), 0xFFFFFFFF, None, 0)
        for i in range(min(int(count or 0), limit)):
            buf = ctypes.create_unicode_buffer(32768)
            if shell32.DragQueryFileW(ctypes.c_void_p(handle), i, buf, 32768) and buf.value:
                paths.append(buf.value)
    except Exception:  # noqa: BLE001
        return []
    finally:
        try:
            user32.CloseClipboard()
        except Exception:  # noqa: BLE001
            pass
    return paths


@app.get("/api/fs/clipboard-folder")
def api_fs_clipboard_folder():
    """读取资源管理器 Ctrl+C 复制到剪贴板的文件夹真实路径。"""
    name = (request.args.get("name") or "").strip().strip('"')
    dirs: list[str] = []
    for p in _clipboard_paths():
        try:
            if Path(p).is_dir():
                dirs.append(os.path.abspath(p))
        except OSError:
            continue
    if name:
        low = name.lower()
        dirs = [p for p in dirs if os.path.basename(p.rstrip("\\/")).lower() == low]
    if not dirs:
        return fail("剪贴板里没有文件夹路径，请先在资源管理器里复制文件夹（Ctrl+C）", 404)
    return ok(path=dirs[0], matches=len(dirs), multiple=len(dirs) > 1, candidates=dirs[:6])


@app.post("/api/fs/mkdir")
def api_fs_mkdir():
    data = body()
    parent = (data.get("parent") or "").strip().strip('"')
    name = (data.get("name") or "").strip()
    if not parent or not name:
        return fail("请填写上级目录与文件夹名称")
    if any(ch in name for ch in '/\\:*?"<>|\n\r') or name in (".", ".."):
        return fail("文件夹名称包含非法字符")
    parent_path = Path(parent).expanduser()
    if not parent_path.is_dir():
        return fail("上级目录不存在")
    target = parent_path / name
    if target.exists():
        return fail("同名文件夹已存在")
    try:
        target.mkdir()
    except OSError as exc:
        return fail(f"创建失败：{exc}")
    return ok(path=str(target.resolve()))


# --------------------------------------------------------------------------- #
# 图片与缩略图
# --------------------------------------------------------------------------- #
@app.get("/api/image/<int:image_id>")
def api_image(image_id: int):
    entry = workspace.get_entry(image_id)
    if entry is None:
        abort(404)
    if not Path(entry.image_path).is_file():
        return fail("图片文件已不存在", 404)
    resp = send_file(entry.image_path, conditional=True, max_age=86400)
    resp.headers["Cache-Control"] = "private, max-age=86400"
    return resp


def _thumb_cache_path(entry, size: int) -> Path:
    raw = f"v3|{entry.image_path}|{int(entry.mtime * 1000)}|{size}"
    digest = hashlib.sha1(raw.encode("utf-8", "surrogatepass")).hexdigest()
    return config_store.THUMB_CACHE_DIR / digest[:2] / f"{digest}.webp"


def _render_thumb(entry, size: int) -> bytes:
    with Image.open(entry.image_path) as img:
        try:
            img.seek(0)
        except Exception:
            pass
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA", "P"):
            rgba = img.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (233, 229, 221))
            bg.paste(rgba, mask=rgba.split()[-1])
            img = bg
        else:
            img = img.convert("RGB")
        img.thumbnail((size, size), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="WEBP", quality=82, method=4)
        return buf.getvalue()


@app.get("/api/thumb/<int:image_id>")
def api_thumb(image_id: int):
    entry = workspace.get_entry(image_id)
    if entry is None or not Path(entry.image_path).is_file():
        abort(404)
    try:
        size = int(request.args.get("s", 360))
    except ValueError:
        size = 360
    size = min(THUMB_SIZES, key=lambda s: abs(s - size))

    cache_path = _thumb_cache_path(entry, size)
    try:
        if cache_path.is_file():
            resp = send_file(cache_path, mimetype="image/webp", max_age=604800)
            resp.headers["Cache-Control"] = "private, max-age=604800, immutable"
            return resp
    except OSError:
        pass

    try:
        data = _render_thumb(entry, size)
    except Exception as exc:  # noqa: BLE001 - 坏图 / 不支持格式不应让整个网格崩掉
        log.warning("缩略图生成失败 %s: %s", entry.image_path, exc)
        return fail("缩略图生成失败", 422)

    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_path.with_name(cache_path.name + f".{os.getpid()}.tmp")
        tmp.write_bytes(data)
        os.replace(tmp, cache_path)
    except OSError:
        pass
    resp = send_file(io.BytesIO(data), mimetype="image/webp", max_age=604800)
    resp.headers["Cache-Control"] = "private, max-age=604800, immutable"
    return resp


# --------------------------------------------------------------------------- #
# 标签
# --------------------------------------------------------------------------- #
@app.put("/api/images/<int:image_id>/tags")
def api_save_tags(image_id: int):
    data = body()
    tags = data.get("tags")
    if not isinstance(tags, list) and not isinstance(tags, str):
        return fail("tags 必须是数组")
    entry = workspace.save_tags(image_id, tags)
    return ok(image=entry)


@app.post("/api/tags/batch/add")
def api_batch_add():
    data = body()
    updated = workspace.batch_add(data.get("ids") or [], data.get("tags"), data.get("position", "end"))
    return ok(images=updated, changed=len(updated))


@app.post("/api/tags/batch/remove")
def api_batch_remove():
    data = body()
    updated = workspace.batch_remove(data.get("ids") or [], data.get("tag", ""))
    return ok(images=updated, changed=len(updated))


@app.post("/api/tags/batch/replace")
def api_batch_replace():
    data = body()
    updated = workspace.batch_replace(data.get("ids") or [], data.get("old", ""), data.get("new", ""))
    return ok(images=updated, changed=len(updated))


@app.post("/api/tags/batch/move_front")
def api_batch_move_front():
    data = body()
    updated = workspace.batch_move_front(data.get("ids") or [], data.get("tag", ""))
    return ok(images=updated, changed=len(updated))


@app.post("/api/tags/batch/set")
def api_batch_set():
    data = body()
    updated = workspace.batch_set(data.get("items") or [])
    return ok(images=updated, changed=len(updated))


# --------------------------------------------------------------------------- #
# 预设标签
# --------------------------------------------------------------------------- #
@app.get("/api/presets")
def api_get_presets():
    return ok(presets=config_store.load_presets())


@app.put("/api/presets")
def api_put_presets():
    data = body()
    groups = config_store.save_presets(data.get("groups") or [])
    return ok(presets=groups)


# --------------------------------------------------------------------------- #
# 文件操作
# --------------------------------------------------------------------------- #
@app.post("/api/files/delete")
def api_delete():
    data = body()
    result = workspace.delete(data.get("ids") or [])
    snap = workspace.snapshot()
    result.update(total=snap["summary"]["total"])
    return ok(**result)


@app.post("/api/files/shuffle")
def api_shuffle():
    snap = workspace.shuffle_filenames()
    snap["presets"] = config_store.load_presets()
    return ok(**snap)


@app.post("/api/files/export")
def api_export():
    data = body()
    result = workspace.export_renamed(
        data.get("ids") or None,
        data.get("targetDir", ""),
        data.get("prefix", "image"),
        data.get("start", 1),
        bool(data.get("shuffle")),
        bool(data.get("onlyTagged")),
    )
    return ok(**result)


# --------------------------------------------------------------------------- #
# 配置 / 连接测试
# --------------------------------------------------------------------------- #
@app.get("/api/config")
def api_get_config():
    return ok(config=config_store.config_public())


@app.put("/api/config")
def api_put_config():
    data = body()
    saved = config_store.save_config(data)
    return ok(config=config_store.config_public(), saved=saved)


@app.post("/api/config/named")
def api_save_named():
    data = body()
    items = config_store.save_named_config(str(data.get("name", "")), data)
    return ok(named_configs=items)


@app.delete("/api/config/named/<name>")
def api_delete_named(name: str):
    items = config_store.delete_named_config(name)
    return ok(named_configs=items)


def _test_connection(base_url: str, api_key: str, model_name: str) -> dict:
    from openai import OpenAI

    if not base_url:
        raise ValueError("请先填写 API Base URL")
    if not base_url.lower().startswith(("http://", "https://")):
        raise ValueError("API Base URL 需以 http:// 或 https:// 开头")
    key = api_key or ("ollama" if "11434" in base_url else "empty")
    started = time.time()
    client = OpenAI(api_key=key, base_url=base_url, timeout=12, max_retries=0)
    models: list[str] = []
    mode = "models"
    try:
        resp = client.models.list()
        models = [str(m.id) for m in resp.data]
    except Exception as exc:  # noqa: BLE001
        if not model_name:
            raise RuntimeError(f"无法连接服务：{exc}") from exc
        # 部分网关不实现 /models，退化为一次 1 token 的最小对话验证
        mode = "chat"
        try:
            client2 = OpenAI(api_key=key, base_url=base_url, timeout=90, max_retries=0)
            client2.chat.completions.create(
                model=model_name,
                messages=[{"role": "user", "content": "ping"}],
                max_tokens=1,
                temperature=0,
            )
        except Exception as exc2:  # noqa: BLE001
            raise RuntimeError(f"连接失败：{exc2}") from exc2
    elapsed = int((time.time() - started) * 1000)
    model_found = (model_name in models) if (models and model_name) else None
    if mode == "models":
        message = f"连接成功，检测到 {len(models)} 个模型" + (
            f"（包含 {model_name}）" if model_found else (f"（未在列表中找到 {model_name}，请确认名称）" if model_name else "")
        )
    else:
        message = f"服务可达（/models 不可用，已通过对话验证模型 {model_name}）"
    return {
        "models": models,
        "mode": mode,
        "latencyMs": elapsed,
        "message": message,
        "modelFound": model_found,
    }


@app.post("/api/config/test")
def api_config_test():
    data = body()
    try:
        result = _test_connection(
            str(data.get("api_base_url", "")).strip(),
            str(data.get("api_key", "")).strip(),
            str(data.get("model_name", "")).strip(),
        )
    except ValueError as exc:
        return fail(str(exc), 400)
    except RuntimeError as exc:
        return fail(str(exc), 502)
    return ok(**result)


@app.post("/api/models/list")
def api_models_list():
    data = body()
    try:
        result = _test_connection(
            str(data.get("api_base_url", "")).strip(),
            str(data.get("api_key", "")).strip(),
            str(data.get("model_name", "")).strip(),
        )
    except ValueError as exc:
        return fail(str(exc), 400)
    except RuntimeError as exc:
        return fail(str(exc), 502)
    return ok(**result)


# --------------------------------------------------------------------------- #
# AI 生成
# --------------------------------------------------------------------------- #
@app.post("/api/ai/caption/start")
def api_caption_start():
    data = body()
    job = captions.start(data.get("ids") or [], data.get("prompt"))
    return ok(job=job.snapshot())


@app.get("/api/ai/status")
def api_caption_status():
    return ok(job=captions.status())


@app.post("/api/ai/caption/cancel")
def api_caption_cancel():
    return ok(job=captions.cancel())


# --------------------------------------------------------------------------- #
# 兜底异常：打印完整堆栈，返回 JSON
# --------------------------------------------------------------------------- #
@app.errorhandler(Exception)
def _handle_unexpected(exc: Exception):
    log.error("未处理的异常：%s\n%s", exc, traceback.format_exc())
    return fail(f"服务内部错误：{exc}", 500)
