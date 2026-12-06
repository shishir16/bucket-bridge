"""Local filesystem backend for Windows/POSIX browsing."""

from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
import shutil
import string
import sys
from typing import Optional

from bucket_bridge.backends.base import FileBackend
from bucket_bridge.models import FileEntry


class LocalBackend(FileBackend):
    """Browse and manage files on the local laptop/desktop."""

    def is_connected(self) -> bool:
        return True

    def current_root(self) -> str:
        return str(Path.home())

    def list_roots(self) -> list[str]:
        """Return available drive letters on Windows or ['/'] on POSIX."""
        if sys.platform != "win32":
            return ["/"]
        roots: list[str] = []
        for letter in string.ascii_uppercase:
            drive = f"{letter}:\\"
            if os.path.exists(drive):
                roots.append(drive)
        return roots or ["C:\\"]

    def parent_path(self, path: str) -> Optional[str]:
        p = Path(path).resolve()
        parent = p.parent
        if parent == p:
            return None
        return str(parent)

    def join_path(self, base: str, name: str) -> str:
        return str(Path(base) / name)

    def list_dir(self, path: str) -> list[FileEntry]:
        target = Path(path or self.current_root()).expanduser()
        if not target.exists():
            raise FileNotFoundError(f"Local path not found: {target}")
        if not target.is_dir():
            raise NotADirectoryError(f"Not a directory: {target}")

        entries: list[FileEntry] = []
        parent = self.parent_path(str(target))
        if parent is not None:
            entries.append(
                FileEntry(
                    name="..",
                    full_path=parent,
                    is_dir=True,
                    item_type="Parent Folder",
                    is_parent_link=True,
                )
            )

        dirs: list[FileEntry] = []
        files: list[FileEntry] = []
        with os.scandir(target) as it:
            for item in it:
                try:
                    stat_res = item.stat(follow_symlinks=False)
                    is_dir = item.is_dir(follow_symlinks=True)
                    modified = datetime.fromtimestamp(stat_res.st_mtime)
                    size = 0 if is_dir else int(stat_res.st_size)
                except OSError:
                    is_dir = False
                    modified = None
                    size = 0

                ext = Path(item.name).suffix.lstrip(".").upper()
                item_type = "Folder" if is_dir else (f"{ext} File" if ext else "File")
                entry = FileEntry(
                    name=item.name,
                    full_path=str(Path(item.path)),
                    is_dir=is_dir,
                    size=size,
                    modified=modified,
                    item_type=item_type,
                )
                if is_dir:
                    dirs.append(entry)
                else:
                    files.append(entry)

        dirs.sort(key=lambda e: e.name.lower())
        files.sort(key=lambda e: e.name.lower())
        return entries + dirs + files

    def mkdir(self, parent_path: str, name: str) -> str:
        cleaned = name.strip().strip("\\/")
        if not cleaned:
            raise ValueError("Folder name cannot be empty.")
        target = Path(parent_path) / cleaned
        target.mkdir(parents=True, exist_ok=False)
        return str(target)

    def rename(self, path: str, new_name: str) -> str:
        cleaned = new_name.strip().strip("\\/")
        if not cleaned:
            raise ValueError("New name cannot be empty.")
        src = Path(path)
        dst = src.parent / cleaned
        src.rename(dst)
        return str(dst)

    def delete(self, path: str, is_dir: bool = False) -> None:
        target = Path(path)
        if not target.exists():
            return
        if is_dir or target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
