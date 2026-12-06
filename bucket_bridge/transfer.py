"""Chunked streaming transfer engine and Qt worker queue for Local/Linux SFTP <-> GCP."""

from __future__ import annotations

from collections import deque
import os
from pathlib import Path
import posixpath
import threading
import time
from typing import Callable, Optional

from PyQt6.QtCore import QObject, QThread, pyqtSignal

from bucket_bridge.backends.gcp_backend import GcpBackend, normalize_prefix
from bucket_bridge.backends.sftp_backend import SftpBackend
from bucket_bridge.models import LeftPaneMode, TransferDirection, TransferJob, TransferStatus

STREAM_CHUNK_SIZE = 2 * 1024 * 1024  # 2 MB streaming buffer
GCS_UPLOAD_CHUNK_SIZE = 8 * 1024 * 1024  # 8 MB GCS resumable chunk (multiple of 256 KB)


class TransferCancelledError(Exception):
    """Raised internally when the user cancels active transfers."""


class TransferEngine:
    """Executes single-file and recursive-folder transfers across Local, SFTP, and GCP."""

    def __init__(
        self,
        gcp: GcpBackend,
        sftp: Optional[SftpBackend] = None,
    ) -> None:
        self.gcp = gcp
        self.sftp = sftp

    def execute_job(
        self,
        job: TransferJob,
        cancel_event: threading.Event,
        on_progress: Optional[Callable[[int, int, float], None]] = None,
    ) -> None:
        """Run a TransferJob synchronously, reporting progress and honoring cancel_event."""
        if job.left_mode == LeftPaneMode.LOCAL:
            if job.direction == TransferDirection.TO_GCP:
                self._local_to_gcp(job, cancel_event, on_progress)
            else:
                self._gcp_to_local(job, cancel_event, on_progress)
        elif job.left_mode == LeftPaneMode.LINUX_SFTP:
            if self.sftp is None or not self.sftp.is_connected():
                raise RuntimeError("Remote Linux SFTP session is not connected.")
            if job.direction == TransferDirection.TO_GCP:
                self._sftp_to_gcp(job, cancel_event, on_progress)
            else:
                self._gcp_to_sftp(job, cancel_event, on_progress)
        else:
            raise ValueError(f"Unsupported left pane mode: {job.left_mode}")

    def _copy_stream(
        self,
        src_stream,
        dst_stream,
        cancel_event: threading.Event,
        transferred_so_far: int,
        total_bytes: int,
        start_time: float,
        on_progress: Optional[Callable[[int, int, float], None]],
    ) -> int:
        """Stream data in chunks between any two binary file-like streams."""
        copied_this_file = 0
        last_emit = 0.0
        while True:
            if cancel_event.is_set():
                raise TransferCancelledError("Transfer cancelled by user.")
            chunk = src_stream.read(STREAM_CHUNK_SIZE)
            if not chunk:
                break
            dst_stream.write(chunk)
            copied_this_file += len(chunk)
            current_total = transferred_so_far + copied_this_file
            now = time.monotonic()
            if on_progress and (now - last_emit >= 0.1 or current_total >= total_bytes):
                elapsed = max(now - start_time, 1e-6)
                on_progress(current_total, total_bytes, current_total / elapsed)
                last_emit = now
        return copied_this_file

    def _local_to_gcp(
        self,
        job: TransferJob,
        cancel_event: threading.Event,
        on_progress: Optional[Callable[[int, int, float], None]],
    ) -> None:
        src = Path(job.source_path)
        if not src.exists():
            raise FileNotFoundError(f"Local source not found: {src}")

        pairs: list[tuple[Path, str, int]] = []
        if job.is_dir or src.is_dir():
            base_prefix = normalize_prefix(job.dest_path)
            has_files = False
            for root, _dirs, files in os.walk(src):
                for fname in files:
                    has_files = True
                    fpath = Path(root) / fname
                    rel = fpath.relative_to(src).as_posix()
                    pairs.append((fpath, f"{base_prefix}{rel}", fpath.stat().st_size))
            if not has_files:
                self.gcp.bucket.blob(base_prefix).upload_from_string(
                    b"", content_type="application/x-directory"
                )
                if on_progress:
                    on_progress(0, 0, 0.0)
                return
        else:
            pairs.append((src, job.dest_path.lstrip("/"), src.stat().st_size))

        total_bytes = sum(size for _, _, size in pairs)
        job.total_bytes = total_bytes
        transferred = 0
        start_time = time.monotonic()

        for local_file, blob_key, size in pairs:
            if cancel_event.is_set():
                raise TransferCancelledError("Transfer cancelled by user.")
            blob = self.gcp.get_blob(blob_key)
            if size == 0:
                blob.upload_from_string(b"")
            else:
                with local_file.open("rb") as src_f, blob.open(
                    "wb", chunk_size=GCS_UPLOAD_CHUNK_SIZE
                ) as dst_f:
                    transferred += self._copy_stream(
                        src_f,
                        dst_f,
                        cancel_event,
                        transferred,
                        total_bytes,
                        start_time,
                        on_progress,
                    )
        if on_progress:
            elapsed = max(time.monotonic() - start_time, 1e-6)
            on_progress(transferred, total_bytes, transferred / elapsed)

    def _gcp_to_local(
        self,
        job: TransferJob,
        cancel_event: threading.Event,
        on_progress: Optional[Callable[[int, int, float], None]],
    ) -> None:
        dst = Path(job.dest_path)
        pairs: list[tuple[str, Path, int]] = []
        if job.is_dir or job.source_path.endswith("/"):
            src_prefix = normalize_prefix(job.source_path)
            objects = self.gcp.list_objects_recursive(src_prefix)
            if not objects:
                dst.mkdir(parents=True, exist_ok=True)
                if on_progress:
                    on_progress(0, 0, 0.0)
                return
            for blob_key, size in objects:
                rel = blob_key[len(src_prefix) :]
                if not rel:
                    continue
                pairs.append((blob_key, dst / Path(rel), size))
        else:
            blob = self.gcp.get_blob(job.source_path)
            blob.reload()
            pairs.append((job.source_path, dst, int(blob.size or 0)))

        total_bytes = sum(size for _, _, size in pairs)
        job.total_bytes = total_bytes
        transferred = 0
        start_time = time.monotonic()

        for blob_key, local_file, size in pairs:
            if cancel_event.is_set():
                raise TransferCancelledError("Transfer cancelled by user.")
            local_file.parent.mkdir(parents=True, exist_ok=True)
            blob = self.gcp.get_blob(blob_key)
            if size == 0:
                local_file.write_bytes(b"")
            else:
                with blob.open("rb", chunk_size=GCS_UPLOAD_CHUNK_SIZE) as src_f, local_file.open(
                    "wb"
                ) as dst_f:
                    transferred += self._copy_stream(
                        src_f,
                        dst_f,
                        cancel_event,
                        transferred,
                        total_bytes,
                        start_time,
                        on_progress,
                    )
        if on_progress:
            elapsed = max(time.monotonic() - start_time, 1e-6)
            on_progress(transferred, total_bytes, transferred / elapsed)

    def _sftp_to_gcp(
        self,
        job: TransferJob,
        cancel_event: threading.Event,
        on_progress: Optional[Callable[[int, int, float], None]],
    ) -> None:
        assert self.sftp is not None
        pairs: list[tuple[str, str, int]] = []
        if job.is_dir:
            src_root = posixpath.normpath(job.source_path)
            base_prefix = normalize_prefix(job.dest_path)
            remote_files = self.sftp.walk_files(src_root)
            if not remote_files:
                self.gcp.bucket.blob(base_prefix).upload_from_string(
                    b"", content_type="application/x-directory"
                )
                if on_progress:
                    on_progress(0, 0, 0.0)
                return
            for remote_path, size in remote_files:
                rel = posixpath.relpath(remote_path, src_root)
                pairs.append((remote_path, f"{base_prefix}{rel}", size))
        else:
            size = self.sftp.stat_size(job.source_path)
            pairs.append((job.source_path, job.dest_path.lstrip("/"), size))

        total_bytes = sum(size for _, _, size in pairs)
        job.total_bytes = total_bytes
        transferred = 0
        start_time = time.monotonic()

        for remote_path, blob_key, size in pairs:
            if cancel_event.is_set():
                raise TransferCancelledError("Transfer cancelled by user.")
            blob = self.gcp.get_blob(blob_key)
            if size == 0:
                blob.upload_from_string(b"")
            else:
                with self.sftp.open_file(remote_path, "rb") as src_f, blob.open(
                    "wb", chunk_size=GCS_UPLOAD_CHUNK_SIZE
                ) as dst_f:
                    transferred += self._copy_stream(
                        src_f,
                        dst_f,
                        cancel_event,
                        transferred,
                        total_bytes,
                        start_time,
                        on_progress,
                    )
        if on_progress:
            elapsed = max(time.monotonic() - start_time, 1e-6)
            on_progress(transferred, total_bytes, transferred / elapsed)

    def _gcp_to_sftp(
        self,
        job: TransferJob,
        cancel_event: threading.Event,
        on_progress: Optional[Callable[[int, int, float], None]],
    ) -> None:
        assert self.sftp is not None
        pairs: list[tuple[str, str, int]] = []
        if job.is_dir or job.source_path.endswith("/"):
            src_prefix = normalize_prefix(job.source_path)
            objects = self.gcp.list_objects_recursive(src_prefix)
            if not objects:
                self.sftp.mkdir_p(job.dest_path)
                if on_progress:
                    on_progress(0, 0, 0.0)
                return
            for blob_key, size in objects:
                rel = blob_key[len(src_prefix) :]
                if not rel:
                    continue
                pairs.append((blob_key, posixpath.join(job.dest_path, rel), size))
        else:
            blob = self.gcp.get_blob(job.source_path)
            blob.reload()
            pairs.append((job.source_path, job.dest_path, int(blob.size or 0)))

        total_bytes = sum(size for _, _, size in pairs)
        job.total_bytes = total_bytes
        transferred = 0
        start_time = time.monotonic()

        for blob_key, remote_path, size in pairs:
            if cancel_event.is_set():
                raise TransferCancelledError("Transfer cancelled by user.")
            self.sftp.mkdir_p(posixpath.dirname(remote_path))
            blob = self.gcp.get_blob(blob_key)
            if size == 0:
                with self.sftp.open_file(remote_path, "wb"):
                    pass
            else:
                with blob.open("rb", chunk_size=GCS_UPLOAD_CHUNK_SIZE) as src_f, self.sftp.open_file(
                    remote_path, "wb"
                ) as dst_f:
                    transferred += self._copy_stream(
                        src_f,
                        dst_f,
                        cancel_event,
                        transferred,
                        total_bytes,
                        start_time,
                        on_progress,
                    )
        if on_progress:
            elapsed = max(time.monotonic() - start_time, 1e-6)
            on_progress(transferred, total_bytes, transferred / elapsed)


class _TransferThread(QThread):
    """Dedicated worker QThread running the sequential transfer loop."""

    def __init__(self, target_fn: Callable[[], None]) -> None:
        super().__init__()
        self._target_fn = target_fn

    def run(self) -> None:
        self._target_fn()


class TransferQueueWorker(QObject):
    """Background queue manager processing TransferJobs sequentially off the UI thread."""

    job_started = pyqtSignal(str)
    job_progress = pyqtSignal(str, int, int, float)
    job_finished = pyqtSignal(str, str, str)
    log_message = pyqtSignal(str, str)
    queue_idle = pyqtSignal()

    def __init__(self, gcp: GcpBackend, sftp: Optional[SftpBackend] = None) -> None:
        super().__init__()
        self._engine = TransferEngine(gcp=gcp, sftp=sftp)
        self._queue: deque[TransferJob] = deque()
        self._lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._running = False
        self._thread: Optional[_TransferThread] = None

    def set_backends(self, gcp: GcpBackend, sftp: Optional[SftpBackend]) -> None:
        self._engine = TransferEngine(gcp=gcp, sftp=sftp)

    def enqueue(self, jobs: list[TransferJob]) -> None:
        with self._lock:
            self._queue.extend(jobs)
            should_start = not self._running
            if should_start:
                self._running = True
                self._cancel_event.clear()

        if should_start:
            self._start_thread()

    def cancel_all(self) -> None:
        self._cancel_event.set()
        cancelled_ids: list[str] = []
        with self._lock:
            while self._queue:
                job = self._queue.popleft()
                job.status = TransferStatus.CANCELLED
                cancelled_ids.append(job.id)
        for jid in cancelled_ids:
            self.job_finished.emit(jid, TransferStatus.CANCELLED.value, "Cancelled by user.")

    def _start_thread(self) -> None:
        thread = _TransferThread(self._process_loop)
        thread.finished.connect(thread.deleteLater)
        self._thread = thread
        thread.start()

    def _process_loop(self) -> None:
        try:
            while True:
                with self._lock:
                    if not self._queue:
                        self._running = False
                        break
                    job = self._queue.popleft()

                if self._cancel_event.is_set():
                    job.status = TransferStatus.CANCELLED
                    self.job_finished.emit(
                        job.id, TransferStatus.CANCELLED.value, "Cancelled by user."
                    )
                    continue

                job.status = TransferStatus.TRANSFERRING
                self.job_started.emit(job.id)
                self.log_message.emit(
                    "INFO", f"Starting transfer: {job.source_label} -> {job.dest_label}"
                )

                try:
                    self._engine.execute_job(
                        job,
                        cancel_event=self._cancel_event,
                        on_progress=lambda done, total, bps, jid=job.id: self.job_progress.emit(
                            jid, done, total, bps
                        ),
                    )
                    job.status = TransferStatus.DONE
                    self.job_finished.emit(job.id, TransferStatus.DONE.value, "")
                    self.log_message.emit(
                        "INFO", f"Completed transfer: {job.source_label} -> {job.dest_label}"
                    )
                except TransferCancelledError as exc:
                    job.status = TransferStatus.CANCELLED
                    self.job_finished.emit(job.id, TransferStatus.CANCELLED.value, str(exc))
                    self.log_message.emit("WARN", f"Cancelled: {job.source_label}")
                except Exception as exc:
                    job.status = TransferStatus.FAILED
                    job.error_message = str(exc)
                    self.job_finished.emit(job.id, TransferStatus.FAILED.value, str(exc))
                    self.log_message.emit(
                        "ERROR", f"Transfer failed ({job.source_label}): {exc}"
                    )
        finally:
            self._cancel_event.clear()
            self._thread = None
            self.queue_idle.emit()

    def wait_for_idle(self, timeout_ms: int = 3000) -> None:
        thread = self._thread
        if thread is not None and thread.isRunning():
            self._cancel_event.set()
            thread.wait(timeout_ms)
