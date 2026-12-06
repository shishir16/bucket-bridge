"""Remote Linux SSH/SFTP backend powered by Paramiko."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import posixpath
import stat
from typing import Optional

import paramiko

from bucket_bridge.backends.base import FileBackend
from bucket_bridge.models import FileEntry, LinuxCredential


def _format_mode(st_mode: Optional[int]) -> str:
    if st_mode is None:
        return ""
    return stat.filemode(st_mode)


class SftpBackend(FileBackend):
    """Browse and transfer files on a remote Linux machine over SSH/SFTP."""

    def __init__(self) -> None:
        self._ssh: Optional[paramiko.SSHClient] = None
        self._sftp: Optional[paramiko.SFTPClient] = None
        self.profile: Optional[LinuxCredential] = None
        self._home_dir: str = "/"

    def connect(self, credential: LinuxCredential, timeout: float = 15.0) -> None:
        """Establish an SSH and SFTP connection using a saved LinuxCredential."""
        self.close()
        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())

        connect_kwargs: dict = {
            "hostname": credential.host.strip(),
            "port": int(credential.port or 22),
            "username": credential.username.strip(),
            "timeout": timeout,
            "look_for_keys": False,
            "allow_agent": False,
        }
        if credential.auth_method == "key":
            key_path = Path(credential.key_path.strip())
            if not key_path.is_file():
                raise FileNotFoundError(f"SSH private key not found: {key_path}")
            connect_kwargs["key_filename"] = str(key_path)
            if credential.passphrase:
                connect_kwargs["passphrase"] = credential.passphrase
        else:
            connect_kwargs["password"] = credential.password

        ssh.connect(**connect_kwargs)
        sftp = ssh.open_sftp()
        try:
            resolved_home = sftp.normalize(".")
        except Exception:
            resolved_home = "/"

        self._ssh = ssh
        self._sftp = sftp
        self.profile = credential
        self._home_dir = credential.default_path.strip() or resolved_home or "/"

    def is_connected(self) -> bool:
        if self._ssh is None or self._sftp is None:
            return False
        transport = self._ssh.get_transport()
        return transport is not None and transport.is_active()

    @property
    def sftp(self) -> paramiko.SFTPClient:
        if self._sftp is None:
            raise RuntimeError("Linux SFTP session is not connected.")
        return self._sftp

    def current_root(self) -> str:
        return self._home_dir or "/"

    def parent_path(self, path: str) -> Optional[str]:
        norm = posixpath.normpath(path or "/")
        if norm == "/":
            return None
        parent = posixpath.dirname(norm)
        return parent or "/"

    def join_path(self, base: str, name: str) -> str:
        return posixpath.join(base or "/", name)

    def _is_dir_attr(self, full_path: str, attr: paramiko.SFTPAttributes) -> bool:
        if attr.st_mode is not None:
            if stat.S_ISDIR(attr.st_mode):
                return True
            if stat.S_ISLNK(attr.st_mode):
                try:
                    target_stat = self.sftp.stat(full_path)
                    return target_stat.st_mode is not None and stat.S_ISDIR(target_stat.st_mode)
                except OSError:
                    return False
        return False

    def list_dir(self, path: str) -> list[FileEntry]:
        target = posixpath.normpath(path or self.current_root())
        entries: list[FileEntry] = []

        parent = self.parent_path(target)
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
        for attr in self.sftp.listdir_attr(target):
            full_path = posixpath.join(target, attr.filename)
            is_dir = self._is_dir_attr(full_path, attr)
            modified = (
                datetime.fromtimestamp(attr.st_mtime) if attr.st_mtime is not None else None
            )
            size = 0 if is_dir else int(attr.st_size or 0)
            entry = FileEntry(
                name=attr.filename,
                full_path=full_path,
                is_dir=is_dir,
                size=size,
                modified=modified,
                item_type="Directory" if is_dir else "File",
                extra=_format_mode(attr.st_mode),
            )
            if is_dir:
                dirs.append(entry)
            else:
                files.append(entry)

        dirs.sort(key=lambda e: e.name.lower())
        files.sort(key=lambda e: e.name.lower())
        return entries + dirs + files

    def mkdir(self, parent_path: str, name: str) -> str:
        clean = name.strip().strip("/")
        if not clean:
            raise ValueError("Directory name cannot be empty.")
        target = posixpath.join(parent_path or "/", clean)
        self.sftp.mkdir(target)
        return target

    def mkdir_p(self, remote_dir: str) -> None:
        """Recursively create remote directories if they do not exist."""
        norm = posixpath.normpath(remote_dir)
        if norm in ("", "/"):
            return
        parts = [p for p in norm.split("/") if p]
        current = "/" if norm.startswith("/") else ""
        for part in parts:
            current = posixpath.join(current, part) if current else part
            try:
                self.sftp.stat(current)
            except OSError:
                try:
                    self.sftp.mkdir(current)
                except OSError:
                    # Handle race or already-existing directory
                    self.sftp.stat(current)

    def rename(self, path: str, new_name: str) -> str:
        clean = new_name.strip().strip("/")
        if not clean:
            raise ValueError("New name cannot be empty.")
        parent = posixpath.dirname(posixpath.normpath(path))
        dst = posixpath.join(parent, clean)
        self.sftp.rename(path, dst)
        return dst

    def delete(self, path: str, is_dir: bool = False) -> None:
        if is_dir:
            self._rmtree(path)
        else:
            self.sftp.remove(path)

    def _rmtree(self, dir_path: str) -> None:
        for attr in self.sftp.listdir_attr(dir_path):
            child = posixpath.join(dir_path, attr.filename)
            if attr.st_mode is not None and stat.S_ISDIR(attr.st_mode):
                self._rmtree(child)
            else:
                self.sftp.remove(child)
        self.sftp.rmdir(dir_path)

    def walk_files(self, root_dir: str) -> list[tuple[str, int]]:
        """Recursively collect (remote_file_path, file_size) under root_dir."""
        results: list[tuple[str, int]] = []
        stack = [posixpath.normpath(root_dir)]
        while stack:
            current = stack.pop()
            for attr in self.sftp.listdir_attr(current):
                child = posixpath.join(current, attr.filename)
                if self._is_dir_attr(child, attr):
                    stack.append(child)
                else:
                    results.append((child, int(attr.st_size or 0)))
        results.sort(key=lambda pair: pair[0])
        return results

    def exists(self, path: str) -> bool:
        try:
            self.sftp.stat(path)
            return True
        except OSError:
            return False

    def stat_size(self, path: str) -> int:
        return int(self.sftp.stat(path).st_size or 0)

    def open_file(self, path: str, mode: str = "rb"):
        return self.sftp.open(path, mode)

    def close(self) -> None:
        if self._sftp is not None:
            try:
                self._sftp.close()
            except Exception:
                pass
            self._sftp = None
        if self._ssh is not None:
            try:
                self._ssh.close()
            except Exception:
                pass
            self._ssh = None
        self.profile = None
