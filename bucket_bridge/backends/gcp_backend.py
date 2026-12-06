"""Google Cloud Storage (GCP Bucket) backend."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import google.auth
from google.cloud import storage

from bucket_bridge.backends.base import FileBackend
from bucket_bridge.models import FileEntry, GcpBucketProfile, GcpCredential


def normalize_prefix(prefix: str) -> str:
    """Normalize a GCS prefix into '' or 'folder/sub/' form."""
    cleaned = prefix.strip().lstrip("/")
    if not cleaned:
        return ""
    if not cleaned.endswith("/"):
        cleaned += "/"
    return cleaned


class GcpBackend(FileBackend):
    """Browse and manage objects/prefixes inside a GCP Cloud Storage bucket."""

    def __init__(self) -> None:
        self._client: Optional[storage.Client] = None
        self._bucket: Optional[storage.Bucket] = None
        self.bucket_name: str = ""
        self.project_id: str = ""
        self.credential_name: str = ""

    def connect(
        self,
        credential: GcpCredential,
        bucket_name: str = "",
        project_id: str = "",
    ) -> None:
        """Authenticate using the saved GCP JSON credential and optionally bind a bucket."""
        json_path = Path(credential.json_path)
        if not json_path.is_file():
            raise FileNotFoundError(f"GCP JSON credential not found: {json_path}")

        creds, detected_project = google.auth.load_credentials_from_file(
            str(json_path),
            scopes=["https://www.googleapis.com/auth/devstorage.read_write"],
        )
        effective_project = (
            project_id.strip()
            or credential.project_id.strip()
            or (detected_project or "").strip()
            or None
        )
        self._client = storage.Client(project=effective_project, credentials=creds)
        self.project_id = effective_project or ""
        self.credential_name = credential.name
        if bucket_name.strip():
            self.select_bucket(bucket_name.strip())
        else:
            self._bucket = None
            self.bucket_name = ""

    def connect_profile(
        self,
        credential: GcpCredential,
        profile: GcpBucketProfile,
    ) -> None:
        """Connect using a saved GcpCredential and GcpBucketProfile pair."""
        self.connect(
            credential=credential,
            bucket_name=profile.bucket_name,
            project_id=profile.project_id or credential.project_id,
        )

    def select_bucket(self, bucket_name: str) -> None:
        """Switch the active bucket on the authenticated GCS client."""
        if self._client is None:
            raise RuntimeError("Not connected to GCP.")
        clean_name = bucket_name.strip().removeprefix("gs://").strip("/")
        if not clean_name:
            raise ValueError("Bucket name cannot be empty.")
        bucket = self._client.bucket(clean_name)
        # Verify bucket metadata/accessibility (lightweight reload)
        bucket.reload()
        self._bucket = bucket
        self.bucket_name = clean_name

    def list_buckets(self) -> list[str]:
        """List accessible bucket names for the connected project/credential."""
        if self._client is None:
            return []
        return sorted(b.name for b in self._client.list_buckets())

    def is_connected(self) -> bool:
        return self._client is not None and self._bucket is not None

    @property
    def client(self) -> storage.Client:
        if self._client is None:
            raise RuntimeError("GCP client is not connected.")
        return self._client

    @property
    def bucket(self) -> storage.Bucket:
        if self._bucket is None:
            raise RuntimeError("No GCP bucket selected.")
        return self._bucket

    def current_root(self) -> str:
        return ""

    def parent_path(self, path: str) -> Optional[str]:
        norm = normalize_prefix(path)
        if not norm:
            return None
        trimmed = norm.rstrip("/")
        if "/" not in trimmed:
            return ""
        return trimmed.rsplit("/", 1)[0] + "/"

    def join_path(self, base: str, name: str) -> str:
        norm = normalize_prefix(base)
        clean_name = name.lstrip("/")
        return f"{norm}{clean_name}"

    def format_gs_uri(self, key_or_prefix: str = "") -> str:
        clean = key_or_prefix.lstrip("/")
        return f"gs://{self.bucket_name}/{clean}"

    def list_dir(self, path: str) -> list[FileEntry]:
        if not self.is_connected():
            raise RuntimeError("No GCP bucket connected.")
        prefix = normalize_prefix(path)
        entries: list[FileEntry] = []

        parent = self.parent_path(prefix)
        if parent is not None:
            entries.append(
                FileEntry(
                    name="..",
                    full_path=parent,
                    is_dir=True,
                    item_type="Parent Prefix",
                    is_parent_link=True,
                )
            )

        iterator = self.client.list_blobs(
            self.bucket,
            prefix=prefix,
            delimiter="/",
        )
        # Force iteration of blobs first so iterator.prefixes gets populated
        blobs = list(iterator)
        subprefixes = sorted(iterator.prefixes)

        dirs: list[FileEntry] = []
        for subprefix in subprefixes:
            folder_name = subprefix[len(prefix) :].rstrip("/")
            if not folder_name:
                continue
            dirs.append(
                FileEntry(
                    name=folder_name,
                    full_path=subprefix,
                    is_dir=True,
                    size=0,
                    modified=None,
                    item_type="Prefix",
                )
            )

        files: list[FileEntry] = []
        for blob in blobs:
            if blob.name == prefix:
                # Skip explicit zero-byte directory marker object for current prefix
                continue
            rel_name = blob.name[len(prefix) :]
            if not rel_name or rel_name.endswith("/"):
                continue
            files.append(
                FileEntry(
                    name=rel_name,
                    full_path=blob.name,
                    is_dir=False,
                    size=int(blob.size or 0),
                    modified=blob.updated,
                    item_type=blob.storage_class or "Object",
                    extra=blob.content_type or "",
                )
            )

        dirs.sort(key=lambda e: e.name.lower())
        files.sort(key=lambda e: e.name.lower())
        return entries + dirs + files

    def mkdir(self, parent_path: str, name: str) -> str:
        clean_name = name.strip().strip("/")
        if not clean_name:
            raise ValueError("Folder name cannot be empty.")
        full_prefix = normalize_prefix(self.join_path(parent_path, clean_name))
        blob = self.bucket.blob(full_prefix)
        blob.upload_from_string(b"", content_type="application/x-directory")
        return full_prefix

    def rename(self, path: str, new_name: str) -> str:
        clean_new = new_name.strip().strip("/")
        if not clean_new:
            raise ValueError("New name cannot be empty.")

        is_prefix = path.endswith("/")
        if is_prefix:
            src_prefix = normalize_prefix(path)
            parent = self.parent_path(src_prefix) or ""
            dst_prefix = normalize_prefix(self.join_path(parent, clean_new))
            blobs = list(self.client.list_blobs(self.bucket, prefix=src_prefix))
            for blob in blobs:
                suffix = blob.name[len(src_prefix) :]
                self.bucket.copy_blob(blob, self.bucket, f"{dst_prefix}{suffix}")
                blob.delete()
            return dst_prefix

        parent = path.rsplit("/", 1)[0] + "/" if "/" in path else ""
        dst_key = f"{parent}{clean_new}"
        src_blob = self.bucket.blob(path)
        self.bucket.copy_blob(src_blob, self.bucket, dst_key)
        src_blob.delete()
        return dst_key

    def delete(self, path: str, is_dir: bool = False) -> None:
        if is_dir or path.endswith("/"):
            prefix = normalize_prefix(path)
            blobs = list(self.client.list_blobs(self.bucket, prefix=prefix))
            for blob in blobs:
                blob.delete()
        else:
            blob = self.bucket.blob(path)
            if blob.exists():
                blob.delete()

    def list_objects_recursive(self, prefix: str) -> list[tuple[str, int]]:
        """Return list of (blob_name, size) for all non-marker objects under prefix."""
        norm = normalize_prefix(prefix)
        results: list[tuple[str, int]] = []
        for blob in self.client.list_blobs(self.bucket, prefix=norm):
            if blob.name.endswith("/"):
                continue
            results.append((blob.name, int(blob.size or 0)))
        return results

    def blob_exists(self, key: str) -> bool:
        return self.bucket.blob(key).exists()

    def get_blob(self, key: str) -> storage.Blob:
        return self.bucket.blob(key)

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
        self._client = None
        self._bucket = None
        self.bucket_name = ""
