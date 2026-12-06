"""Abstract base class and shared utilities for file browsing backends."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional

from bucket_bridge.models import FileEntry


def format_size(num_bytes: Optional[int]) -> str:
    """Format a byte count into a human-readable string."""
    if num_bytes is None or num_bytes < 0:
        return ""
    units = ("B", "KB", "MB", "GB", "TB")
    size = float(num_bytes)
    for unit in units:
        if size < 1024.0 or unit == units[-1]:
            if unit == "B":
                return f"{int(size)} B"
            return f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{int(num_bytes)} B"


class FileBackend(ABC):
    """Common interface implemented by Local, Remote Linux SFTP, and GCP backends."""

    @abstractmethod
    def is_connected(self) -> bool:
        """Return True if the backend is ready for filesystem operations."""

    @abstractmethod
    def current_root(self) -> str:
        """Return the default/root path for this backend."""

    @abstractmethod
    def parent_path(self, path: str) -> Optional[str]:
        """Return the parent directory/prefix path, or None if already at root."""

    @abstractmethod
    def join_path(self, base: str, name: str) -> str:
        """Join a directory/prefix path and a child item name."""

    @abstractmethod
    def list_dir(self, path: str) -> list[FileEntry]:
        """List directory entries at the given path."""

    @abstractmethod
    def mkdir(self, parent_path: str, name: str) -> str:
        """Create a subdirectory/prefix and return its full path."""

    @abstractmethod
    def rename(self, path: str, new_name: str) -> str:
        """Rename an entry and return the new full path."""

    @abstractmethod
    def delete(self, path: str, is_dir: bool = False) -> None:
        """Delete a file or directory (recursively for directories)."""

    def close(self) -> None:
        """Release any open network or session resources."""
