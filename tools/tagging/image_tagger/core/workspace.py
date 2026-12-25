"""图片工作区：目录扫描、标签读写、批量标签操作、导出 / 打乱 / 删除。

约定与旧版工具保持一致：标签保存在与图片同目录、同主文件名的 ``.txt`` 中，
多个标签用英文逗号 + 空格分隔。WebUI 版不再把 jpg / bmp / gif 强制转成 png，
所有图片原样读取，避免改动原目录。
"""

from __future__ import annotations

import base64
import random
import re
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import config_store

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp")
IMAGE_EXT_SET = set(IMAGE_EXTS)
TAG_SPLIT_RE = re.compile(r"[,，\n\r]+")
_TAG_TRIM = "\"'“”‘’「」 \t\u3000"


def natural_key(text: str):
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", text)]


def parse_tags(content: str) -> list[str]:
    """把标签文件文本拆成标签列表（支持中英文逗号 / 换行，去重保序）。"""
    out: list[str] = []
    seen = set()
    for raw in TAG_SPLIT_RE.split(content or ""):
        tag = raw.strip().strip(_TAG_TRIM).strip()
        if tag and tag not in seen:
            seen.add(tag)
            out.append(tag)
    return out


def normalize_tags(tags) -> list[str]:
    """接受字符串或字符串列表，拆逗号、去空白、去重保序。"""
    out: list[str] = []
    seen = set()
    if isinstance(tags, str):
        return parse_tags(tags)
    for item in tags or []:
        for tag in parse_tags(str(item)):
            if tag not in seen:
                seen.add(tag)
                out.append(tag)
    return out


@dataclass
class Entry:
    id: int
    name: str
    stem: str
    filename: str
    folder: str
    ext: str
    tags: list[str] = field(default_factory=list)
    mtime: float = 0.0
    size: int = 0
    tag_mtime: float | None = None

    @property
    def image_path(self) -> str:
        return str(Path(self.folder) / self.filename)

    @property
    def tag_path(self) -> str:
        return str(Path(self.folder) / f"{self.stem}.txt")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "filename": self.filename,
            "folder": self.folder,
            "folderName": Path(self.folder).name or self.folder,
            "ext": self.ext,
            "tags": list(self.tags),
            "tagged": bool(self.tags),
            "mtime": self.mtime,
            "size": self.size,
            "version": f"{int(self.mtime * 1000)}",
        }


class WorkspaceError(Exception):
    pass


def _read_tags_file(tag_path: str) -> tuple[list[str], float | None]:
    p = Path(tag_path)
    try:
        st = p.stat()
    except OSError:
        return [], None
    try:
        content = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return [], st.st_mtime
    return parse_tags(content), st.st_mtime


def _write_tags_file(tag_path: str, tags: list[str]) -> float | None:
    p = Path(tag_path)
    if not tags:
        try:
            if p.exists():
                p.unlink()
        except OSError:
            pass
        return None
    text = ", ".join(tags)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="")
    import os

    os.replace(tmp, p)
    try:
        return p.stat().st_mtime
    except OSError:
        return None


class Workspace:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.entries: list[Entry] = []
        self.folders: list[str] = []
        self.recents: list[str] = []
        self._next_id = 1
        self._loaded = False

    # ------------------------------------------------------------------ #
    # 启动 / 状态持久化
    # ------------------------------------------------------------------ #
    def load_last_session(self) -> None:
        """启动时自动恢复上次打开的文件夹（不存在则跳过）。"""
        with self.lock:
            if self._loaded:
                return
            self._loaded = True
            state = config_store.load_workspace_state()
            self.recents = [p for p in state.get("recents", []) if Path(p).is_dir()]
            restored: list[str] = []
            for folder in state.get("folders", []):
                if Path(folder).is_dir():
                    try:
                        self._add_folder_locked(folder)
                        restored.append(folder)
                    except Exception:
                        continue
            self.folders = restored

    def _remember_folder(self, folder: str) -> None:
        self.recents = [folder] + [p for p in self.recents if p != folder]
        self.recents = self.recents[:10]
        config_store.save_workspace_state(self.folders, self.recents)

    def _touch_recents_only(self, folder: str) -> None:
        self.recents = [folder] + [p for p in self.recents if p != folder]
        self.recents = self.recents[:10]

    # ------------------------------------------------------------------ #
    # 目录扫描
    # ------------------------------------------------------------------ #
    def open_folder(self, path: str, append: bool = False) -> dict:
        raw = (path or "").strip().strip('"').strip("'")
        if not raw:
            raise WorkspaceError("请输入文件夹路径")
        p = Path(raw).expanduser()
        try:
            p = p.resolve()
        except OSError:
            pass
        if not p.exists():
            raise WorkspaceError(f"文件夹不存在：{p}")
        if not p.is_dir():
            raise WorkspaceError(f"不是文件夹：{p}")
        folder = str(p)
        with self.lock:
            if not append:
                self.entries = []
                self.folders = []
                self._next_id = 1
            if append and folder in self.folders:
                self._touch_recents_only(folder)
                self._remember_folder(folder)
                return self.snapshot()
            added = self._add_folder_locked(folder)
            self._remember_folder(folder)
            snap = self.snapshot()
            snap["added"] = added
            return snap

    def _add_folder_locked(self, folder: str) -> int:
        existing_paths = {e.image_path.lower() for e in self.entries}
        names = {e.name for e in self.entries}
        try:
            children = list(Path(folder).iterdir())
        except OSError as exc:
            raise WorkspaceError(f"无法读取文件夹：{exc}") from exc
        files = [
            f
            for f in children
            if f.is_file() and f.suffix.lower() in IMAGE_EXT_SET
        ]
        files.sort(key=lambda f: natural_key(f.name))
        added = 0
        for f in files:
            if str(f).lower() in existing_paths:
                continue
            stem = f.stem
            display = stem
            counter = 2
            while display in names:
                display = f"{stem} ({counter})"
                counter += 1
            names.add(display)
            ext = f.suffix.lower()
            try:
                st = f.stat()
                mtime, size = st.st_mtime, st.st_size
            except OSError:
                mtime, size = 0.0, 0
            tags, tag_mtime = _read_tags_file(str(f.with_suffix(".txt")))
            self.entries.append(
                Entry(
                    id=self._next_id,
                    name=display,
                    stem=stem,
                    filename=f.name,
                    folder=folder,
                    ext=ext,
                    tags=tags,
                    mtime=mtime,
                    size=size,
                    tag_mtime=tag_mtime,
                )
            )
            self._next_id += 1
            added += 1
        if folder not in self.folders:
            self.folders.append(folder)
        return added

    def sync(self) -> dict:
        """重新扫描所有已打开文件夹：识别外部新增 / 删除 / 标签改动。"""
        with self.lock:
            alive_folders = [f for f in self.folders if Path(f).is_dir()]
            self.folders = alive_folders
            existing_by_path = {e.image_path.lower(): e for e in self.entries}
            seen_paths: set[str] = set()
            new_entries: list[Entry] = []
            names = {e.name for e in self.entries}
            for folder in alive_folders:
                try:
                    children = [f for f in Path(folder).iterdir() if f.is_file()]
                except OSError:
                    continue
                images = sorted(
                    [f for f in children if f.suffix.lower() in IMAGE_EXT_SET],
                    key=lambda f: natural_key(f.name),
                )
                present_paths = {str(f).lower() for f in images}
                for f in images:
                    key = str(f).lower()
                    seen_paths.add(key)
                    entry = existing_by_path.get(key)
                    if entry is not None:
                        self._refresh_entry(entry, f)
                    else:
                        stem = f.stem
                        display = stem
                        counter = 2
                        while display in names:
                            display = f"{stem} ({counter})"
                            counter += 1
                        names.add(display)
                        try:
                            st = f.stat()
                            mtime, size = st.st_mtime, st.st_size
                        except OSError:
                            mtime, size = 0.0, 0
                        tags, tag_mtime = _read_tags_file(str(f.with_suffix(".txt")))
                        new_entries.append(
                            Entry(
                                id=self._next_id,
                                name=display,
                                stem=stem,
                                filename=f.name,
                                folder=folder,
                                ext=f.suffix.lower(),
                                tags=tags,
                                mtime=mtime,
                                size=size,
                                tag_mtime=tag_mtime,
                            )
                        )
                        self._next_id += 1
                # 同一文件夹里被删掉的文件由后面的过滤统一移除
                _ = present_paths
            self.entries = [e for e in self.entries if e.image_path.lower() in seen_paths]
            self.entries.extend(new_entries)
            return self.snapshot()

    def _refresh_entry(self, entry: Entry, file_path: Path) -> None:
        try:
            st = file_path.stat()
            changed = st.st_mtime != entry.mtime or st.st_size != entry.size
            entry.mtime = st.st_mtime
            entry.size = st.st_size
        except OSError:
            changed = False
        tag_path = str(file_path.with_suffix(".txt"))
        try:
            tag_stat = Path(tag_path).stat().st_mtime
        except OSError:
            tag_stat = None
        if changed or tag_stat != entry.tag_mtime:
            entry.tags, entry.tag_mtime = _read_tags_file(tag_path)
        entry.ext = file_path.suffix.lower()
        entry.filename = file_path.name

    # ------------------------------------------------------------------ #
    # 查询 / 快照
    # ------------------------------------------------------------------ #
    def snapshot(self) -> dict:
        with self.lock:
            counts: dict[str, int] = {}
            for e in self.entries:
                counts[e.folder] = counts.get(e.folder, 0) + 1
            total = len(self.entries)
            tagged = sum(1 for e in self.entries if e.tags)
            return {
                "images": [e.to_dict() for e in self.entries],
                "folders": [
                    {"path": f, "name": Path(f).name or f, "count": counts.get(f, 0)}
                    for f in self.folders
                ],
                "primaryFolder": self.folders[0] if self.folders else None,
                "recents": list(self.recents),
                "summary": {"total": total, "tagged": tagged, "untagged": total - tagged},
            }

    def _find(self, image_id: int) -> Entry:
        for e in self.entries:
            if e.id == image_id:
                return e
        raise WorkspaceError(f"图片不存在（编号 {image_id}），可能已被移除")

    def _find_many(self, ids) -> list[Entry]:
        wanted = []
        for i in ids or []:
            try:
                wanted.append(int(i))
            except (TypeError, ValueError):
                continue
        wanted_set = set(wanted)
        found = [e for e in self.entries if e.id in wanted_set]
        if not found:
            raise WorkspaceError("没有选择任何图片")
        return found

    def get_entry(self, image_id: int) -> Entry | None:
        with self.lock:
            for e in self.entries:
                if e.id == image_id:
                    return e
        return None

    # ------------------------------------------------------------------ #
    # 标签读写
    # ------------------------------------------------------------------ #
    def _apply_tags_locked(self, entry: Entry, tags: list[str]) -> bool:
        tags = normalize_tags(tags)
        if tags == entry.tags:
            return False
        entry.tag_mtime = _write_tags_file(entry.tag_path, tags)
        entry.tags = tags
        return True

    def save_tags(self, image_id: int, tags) -> dict:
        with self.lock:
            entry = self._find(image_id)
            self._apply_tags_locked(entry, tags)
            return entry.to_dict()

    def batch_add(self, ids, tags, position: str = "end") -> list[dict]:
        new_tags = normalize_tags(tags)
        if not new_tags:
            raise WorkspaceError("请输入要添加的标签")
        updated = []
        with self.lock:
            for entry in self._find_many(ids):
                missing = [t for t in new_tags if t not in entry.tags]
                if not missing:
                    continue
                merged = (missing + entry.tags) if position == "front" else (entry.tags + missing)
                if self._apply_tags_locked(entry, merged):
                    updated.append(entry.to_dict())
        return updated

    def batch_remove(self, ids, tag: str) -> list[dict]:
        tag = (tag or "").strip()
        if not tag:
            raise WorkspaceError("缺少要删除的标签")
        updated = []
        with self.lock:
            for entry in self._find_many(ids):
                if tag in entry.tags:
                    if self._apply_tags_locked(entry, [t for t in entry.tags if t != tag]):
                        updated.append(entry.to_dict())
        return updated

    def batch_replace(self, ids, old: str, new: str) -> list[dict]:
        old = (old or "").strip()
        new = (new or "").strip()
        if not old:
            raise WorkspaceError("缺少原标签")
        if not new:
            raise WorkspaceError("新标签不能为空")
        if old == new:
            return []
        updated = []
        with self.lock:
            for entry in self._find_many(ids):
                if old in entry.tags:
                    replaced = [new if t == old else t for t in entry.tags]
                    if self._apply_tags_locked(entry, replaced):
                        updated.append(entry.to_dict())
        return updated

    def batch_move_front(self, ids, tag: str) -> list[dict]:
        tag = (tag or "").strip()
        if not tag:
            raise WorkspaceError("缺少要移动的标签")
        updated = []
        with self.lock:
            for entry in self._find_many(ids):
                if tag in entry.tags and entry.tags[0] != tag:
                    merged = [tag] + [t for t in entry.tags if t != tag]
                    if self._apply_tags_locked(entry, merged):
                        updated.append(entry.to_dict())
        return updated

    def batch_set(self, items) -> list[dict]:
        """整组覆盖（保留给撤销 / 外部调用）。items: [{id, tags}]"""
        updated = []
        with self.lock:
            for item in items or []:
                try:
                    entry = self._find(int(item.get("id")))
                except (WorkspaceError, TypeError, ValueError):
                    continue
                if self._apply_tags_locked(entry, item.get("tags") or []):
                    updated.append(entry.to_dict())
        return updated

    # ------------------------------------------------------------------ #
    # 删除
    # ------------------------------------------------------------------ #
    def delete(self, ids) -> dict:
        deleted_ids: list[int] = []
        errors: list[str] = []
        with self.lock:
            targets = self._find_many(ids)
            target_ids = {e.id for e in targets}
            for entry in targets:
                try:
                    img = Path(entry.image_path)
                    if img.exists():
                        img.unlink()
                except OSError as exc:
                    errors.append(f"{entry.filename}: {exc}")
                    continue
                try:
                    tag = Path(entry.tag_path)
                    if tag.exists():
                        tag.unlink()
                except OSError as exc:
                    errors.append(f"{entry.stem}.txt: {exc}")
                deleted_ids.append(entry.id)
            self.entries = [e for e in self.entries if e.id not in set(deleted_ids)]
            _ = target_ids
        return {"deleted_ids": deleted_ids, "errors": errors}

    # ------------------------------------------------------------------ #
    # 导出重命名（复制，不改原文件）
    # ------------------------------------------------------------------ #
    def export_renamed(
        self,
        ids,
        target_dir: str,
        prefix: str = "image",
        start: int = 1,
        shuffle: bool = False,
        only_tagged: bool = False,
    ) -> dict:
        raw_target = (target_dir or "").strip().strip('"')
        if not raw_target:
            raise WorkspaceError("请选择导出目录")
        target = Path(raw_target).expanduser()
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise WorkspaceError(f"无法创建导出目录：{exc}") from exc
        if not target.is_dir():
            raise WorkspaceError(f"导出目录不可用：{target}")

        safe_prefix = re.sub(r'[\\/:*?"<>|\r\n]+', "_", (prefix or "image").strip()) or "image"
        try:
            start_num = int(start)
        except (TypeError, ValueError):
            start_num = 1
        start_num = max(0, start_num)

        with self.lock:
            if ids:
                targets = self._find_many(ids)
            else:
                targets = list(self.entries)
            if only_tagged:
                targets = [e for e in targets if e.tags]
            if not targets:
                raise WorkspaceError("没有符合条件的图片可导出")
            if shuffle:
                targets = list(targets)
                random.shuffle(targets)
            count = 0
            errors: list[str] = []
            for offset, entry in enumerate(targets):
                number = start_num + offset
                base = f"{safe_prefix}_{number:04d}"
                src_img = Path(entry.image_path)
                try:
                    shutil.copy2(src_img, target / f"{base}{entry.ext}")
                except OSError as exc:
                    errors.append(f"{entry.filename}: {exc}")
                    continue
                src_txt = Path(entry.tag_path)
                if src_txt.exists():
                    try:
                        shutil.copy2(src_txt, target / f"{base}.txt")
                    except OSError as exc:
                        errors.append(f"{entry.stem}.txt: {exc}")
                count += 1
            return {"count": count, "folder": str(target), "errors": errors, "skipped": len(targets) - count}

    # ------------------------------------------------------------------ #
    # 打乱文件名（三阶段安全重命名，图片与 txt 成对）
    # ------------------------------------------------------------------ #
    def shuffle_filenames(self) -> dict:
        with self.lock:
            if not self.entries:
                raise WorkspaceError("当前没有图片可以打乱")
            folders = {e.folder for e in self.entries}
            if len(folders) > 1:
                raise WorkspaceError("检测到图片分布在多个文件夹中，打乱功能要求所有图片位于同一文件夹内")
            folder = Path(next(iter(folders)))
            total = len(self.entries)
            if total == 1:
                raise WorkspaceError("只有 1 张图片，无需打乱")
            token = base64.urlsafe_b64encode(random.randbytes(6)).decode("ascii").strip("=")
            # 参与改名的所有文件名，用于避让
            participant = set()
            for e in self.entries:
                participant.add(e.filename.lower())
                if Path(e.tag_path).exists():
                    participant.add(f"{e.stem}.txt".lower())
            # 生成随机打乱的新主文件名
            bases = [f"shuffle_{i:04d}" for i in range(1, total + 1)]
            random.shuffle(bases)
            for i, base in enumerate(bases):
                candidate = base
                bump = 1
                while any(
                    (candidate + ext).lower() in participant
                    for ext in IMAGE_EXTS + (".txt",)
                ):
                    bump += 1
                    candidate = f"{base}_{bump}"
                bases[i] = candidate

            # 阶段一：所有参与文件改成唯一临时名
            mapping = []  # (entry, temp_img_path, temp_txt_path, had_txt, new_base)
            done_temp: list[tuple[Path, Path]] = []
            try:
                for idx, entry in enumerate(self.entries):
                    img = Path(entry.image_path)
                    txt = Path(entry.tag_path)
                    had_txt = txt.exists()
                    temp_img = folder / f".__shuffle_{token}_{idx}{entry.ext}"
                    temp_txt = folder / f".__shuffle_{token}_{idx}.txt"
                    img.rename(temp_img)
                    done_temp.append((img, temp_img))
                    if had_txt:
                        txt.rename(temp_txt)
                        done_temp.append((txt, temp_txt))
                    mapping.append([entry, temp_img, temp_txt, had_txt, bases[idx]])
            except OSError as exc:
                self._rollback_temp(done_temp)
                raise WorkspaceError(f"打乱失败，已回滚：{exc}") from exc

            # 阶段二：临时名改成最终 shuffle_xxxx
            finalized: list[tuple[Path, Path]] = []
            try:
                for entry, temp_img, temp_txt, had_txt, base in mapping:
                    final_img = folder / f"{base}{entry.ext}"
                    final_txt = folder / f"{base}.txt"
                    temp_img.rename(final_img)
                    finalized.append((temp_img, final_img))
                    if had_txt:
                        temp_txt.rename(final_txt)
                        finalized.append((temp_txt, final_txt))
            except OSError as exc:
                # 尽量把已完成的改名退回临时名，再回滚到原文件名
                for temp_path, final_path in reversed(finalized):
                    try:
                        if final_path.exists():
                            final_path.rename(temp_path)
                    except OSError:
                        pass
                self._rollback_temp(done_temp)
                raise WorkspaceError(f"打乱失败，已回滚：{exc}") from exc

            # 阶段三：同步内存数据
            for entry, _ti, _tt, _had, base in mapping:
                entry.stem = base
                entry.name = base
                entry.filename = f"{base}{entry.ext}"
                try:
                    st = Path(entry.image_path).stat()
                    entry.mtime = st.st_mtime
                    entry.size = st.st_size
                except OSError:
                    pass
                try:
                    entry.tag_mtime = Path(entry.tag_path).stat().st_mtime
                except OSError:
                    entry.tag_mtime = None
            return self.snapshot()

    @staticmethod
    def _rollback_temp(pairs: list[tuple[Path, Path]]) -> None:
        for original, temp in reversed(pairs):
            try:
                if temp.exists() and not original.exists():
                    temp.rename(original)
            except OSError:
                pass
