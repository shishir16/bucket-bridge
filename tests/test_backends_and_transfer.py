"""Unit tests for LocalBackend and TransferEngine (Local <-> GCP and Linux SFTP <-> GCP)."""

from __future__ import annotations

import io
from pathlib import Path
import threading

from bucket_bridge.backends.local_backend import LocalBackend
from bucket_bridge.models import LeftPaneMode, TransferDirection, TransferJob
from bucket_bridge.transfer import TransferEngine


class _FakeBlob:
    """In-memory mock mimicking google.cloud.storage.Blob for transfer tests."""

    def __init__(self, store: dict[str, bytes], name: str) -> None:
        self._store = store
        self.name = name

    @property
    def size(self) -> int:
        return len(self._store.get(self.name, b""))

    def reload(self) -> None:
        if self.name not in self._store:
            raise FileNotFoundError(self.name)

    def upload_from_string(self, data: bytes, content_type: str = "") -> None:
        self._store[self.name] = bytes(data)

    def open(self, mode: str = "r", chunk_size=None, **kwargs):
        if "w" in mode:
            buf = io.BytesIO()
            store = self._store
            name = self.name

            class _Writer:
                def __enter__(self):
                    return buf

                def __exit__(self, exc_type, exc, tb):
                    if exc_type is None:
                        store[name] = buf.getvalue()

            return _Writer()
        return io.BytesIO(self._store[self.name])


class _FakeBucket:
    def __init__(self, store: dict[str, bytes]) -> None:
        self._store = store

    def blob(self, name: str) -> _FakeBlob:
        return _FakeBlob(self._store, name)


class _FakeGcpBackend:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}
        self.bucket = _FakeBucket(self.blobs)

    def get_blob(self, key: str) -> _FakeBlob:
        return _FakeBlob(self.blobs, key)

    def list_objects_recursive(self, prefix: str) -> list[tuple[str, int]]:
        return [
            (k, len(v))
            for k, v in sorted(self.blobs.items())
            if k.startswith(prefix) and not k.endswith("/")
        ]


class _FakeSftpBackend:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.dirs: set[str] = {"/"}

    def is_connected(self) -> bool:
        return True

    def stat_size(self, path: str) -> int:
        return len(self.files[path])

    def walk_files(self, root_dir: str) -> list[tuple[str, int]]:
        prefix = root_dir.rstrip("/") + "/"
        return [
            (k, len(v))
            for k, v in sorted(self.files.items())
            if k.startswith(prefix) or k == root_dir
        ]

    def mkdir_p(self, remote_dir: str) -> None:
        self.dirs.add(remote_dir)

    def open_file(self, path: str, mode: str = "rb"):
        if "w" in mode:
            buf = io.BytesIO()
            files = self.files

            class _Writer:
                def __enter__(self):
                    return buf

                def __exit__(self, exc_type, exc, tb):
                    if exc_type is None:
                        files[path] = buf.getvalue()

            return _Writer()
        return io.BytesIO(self.files[path])


def test_local_backend_crud(tmp_path: Path) -> None:
    backend = LocalBackend()
    created = backend.mkdir(str(tmp_path), "docs")
    assert Path(created).is_dir()

    file_a = Path(created) / "hello.txt"
    file_a.write_text("world", encoding="utf-8")

    entries = backend.list_dir(created)
    names = [e.name for e in entries]
    assert ".." in names
    assert "hello.txt" in names

    renamed = backend.rename(str(file_a), "renamed.txt")
    assert Path(renamed).is_file()

    backend.delete(created, is_dir=True)
    assert not Path(created).exists()


def test_transfer_local_to_gcp_and_back(tmp_path: Path) -> None:
    gcp = _FakeGcpBackend()
    engine = TransferEngine(gcp=gcp)  # type: ignore[arg-type]

    src_dir = tmp_path / "src_folder"
    (src_dir / "nested").mkdir(parents=True)
    (src_dir / "a.bin").write_bytes(b"alpha-12345")
    (src_dir / "nested" / "b.bin").write_bytes(b"beta-67890")

    up_job = TransferJob(
        source_path=str(src_dir),
        dest_path="backups/src_folder/",
        is_dir=True,
        direction=TransferDirection.TO_GCP,
        left_mode=LeftPaneMode.LOCAL,
    )
    engine.execute_job(up_job, threading.Event())
    assert gcp.blobs["backups/src_folder/a.bin"] == b"alpha-12345"
    assert gcp.blobs["backups/src_folder/nested/b.bin"] == b"beta-67890"

    dl_dir = tmp_path / "downloaded"
    down_job = TransferJob(
        source_path="backups/src_folder/",
        dest_path=str(dl_dir),
        is_dir=True,
        direction=TransferDirection.FROM_GCP,
        left_mode=LeftPaneMode.LOCAL,
    )
    engine.execute_job(down_job, threading.Event())
    assert (dl_dir / "a.bin").read_bytes() == b"alpha-12345"
    assert (dl_dir / "nested" / "b.bin").read_bytes() == b"beta-67890"


def test_transfer_remote_linux_sftp_to_gcp_and_back() -> None:
    gcp = _FakeGcpBackend()
    sftp = _FakeSftpBackend()
    sftp.files["/var/log/app/run.log"] = b"log-line-1\nlog-line-2\n"
    sftp.files["/var/log/app/sub/err.log"] = b"no-errors\n"

    engine = TransferEngine(gcp=gcp, sftp=sftp)  # type: ignore[arg-type]

    to_gcp = TransferJob(
        source_path="/var/log/app",
        dest_path="linux_logs/app/",
        is_dir=True,
        direction=TransferDirection.TO_GCP,
        left_mode=LeftPaneMode.LINUX_SFTP,
    )
    engine.execute_job(to_gcp, threading.Event())
    assert gcp.blobs["linux_logs/app/run.log"] == b"log-line-1\nlog-line-2\n"
    assert gcp.blobs["linux_logs/app/sub/err.log"] == b"no-errors\n"

    to_linux = TransferJob(
        source_path="linux_logs/app/",
        dest_path="/restore/app",
        is_dir=True,
        direction=TransferDirection.FROM_GCP,
        left_mode=LeftPaneMode.LINUX_SFTP,
    )
    engine.execute_job(to_linux, threading.Event())
    assert sftp.files["/restore/app/run.log"] == b"log-line-1\nlog-line-2\n"
    assert sftp.files["/restore/app/sub/err.log"] == b"no-errors\n"
