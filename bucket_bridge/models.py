"""Data models for Bucket Bridge connections, entries, and transfer jobs."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional
import uuid


class LeftPaneMode(str, Enum):
    """Supported left-pane source/target environments."""

    LOCAL = "local"
    LINUX_SFTP = "linux_sftp"


class TransferDirection(str, Enum):
    """Transfer direction between left pane and right GCP bucket pane."""

    TO_GCP = "to_gcp"
    FROM_GCP = "from_gcp"


class TransferStatus(str, Enum):
    """Lifecycle states of a queued transfer item."""

    QUEUED = "Queued"
    TRANSFERRING = "Transferring"
    DONE = "Done"
    FAILED = "Failed"
    CANCELLED = "Cancelled"


@dataclass
class FileEntry:
    """Unified file/folder entry rendered by both left and right file panes."""

    name: str
    full_path: str
    is_dir: bool
    size: int = 0
    modified: Optional[datetime] = None
    item_type: str = ""
    extra: str = ""
    is_parent_link: bool = False


@dataclass
class GcpCredential:
    """Saved GCP JSON credential entry (typically stored or discovered in %APPDATA%)."""

    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    name: str = ""
    json_path: str = ""
    cred_type: str = ""
    project_id: str = ""
    client_email: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "json_path": self.json_path,
            "cred_type": self.cred_type,
            "project_id": self.project_id,
            "client_email": self.client_email,
        }

    @classmethod
    def from_dict(cls, data: dict) -> GcpCredential:
        return cls(
            id=data.get("id") or str(uuid.uuid4()),
            name=data.get("name", ""),
            json_path=data.get("json_path", ""),
            cred_type=data.get("cred_type", ""),
            project_id=data.get("project_id", ""),
            client_email=data.get("client_email", ""),
        )


@dataclass
class GcpBucketProfile:
    """Saved GCP bucket connection referencing a saved GCP credential."""

    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    name: str = ""
    credential_id: str = ""
    bucket_name: str = ""
    default_prefix: str = ""
    project_id: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "credential_id": self.credential_id,
            "bucket_name": self.bucket_name,
            "default_prefix": self.default_prefix,
            "project_id": self.project_id,
        }

    @classmethod
    def from_dict(cls, data: dict) -> GcpBucketProfile:
        return cls(
            id=data.get("id") or str(uuid.uuid4()),
            name=data.get("name", ""),
            credential_id=data.get("credential_id", ""),
            bucket_name=data.get("bucket_name", ""),
            default_prefix=data.get("default_prefix", ""),
            project_id=data.get("project_id", ""),
        )


@dataclass
class LinuxCredential:
    """Saved remote Linux SSH/SFTP connection and authentication profile."""

    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    name: str = ""
    host: str = ""
    port: int = 22
    username: str = ""
    auth_method: str = "password"  # "password" or "key"
    password: str = ""
    key_path: str = ""
    passphrase: str = ""
    default_path: str = "/"

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "host": self.host,
            "port": int(self.port),
            "username": self.username,
            "auth_method": self.auth_method,
            "password": self.password,
            "key_path": self.key_path,
            "passphrase": self.passphrase,
            "default_path": self.default_path,
        }

    @classmethod
    def from_dict(cls, data: dict) -> LinuxCredential:
        return cls(
            id=data.get("id") or str(uuid.uuid4()),
            name=data.get("name", ""),
            host=data.get("host", ""),
            port=int(data.get("port", 22)),
            username=data.get("username", ""),
            auth_method=data.get("auth_method", "password"),
            password=data.get("password", ""),
            key_path=data.get("key_path", ""),
            passphrase=data.get("passphrase", ""),
            default_path=data.get("default_path", "/"),
        )


@dataclass
class BridgeSession:
    """Saved WinSCP-style session pairing Left mode (Local or Linux) with a GCP Bucket."""

    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    name: str = ""
    left_mode: str = LeftPaneMode.LOCAL.value
    local_start_path: str = ""
    linux_credential_id: str = ""
    gcp_bucket_profile_id: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "left_mode": self.left_mode,
            "local_start_path": self.local_start_path,
            "linux_credential_id": self.linux_credential_id,
            "gcp_bucket_profile_id": self.gcp_bucket_profile_id,
        }

    @classmethod
    def from_dict(cls, data: dict) -> BridgeSession:
        return cls(
            id=data.get("id") or str(uuid.uuid4()),
            name=data.get("name", ""),
            left_mode=data.get("left_mode", LeftPaneMode.LOCAL.value),
            local_start_path=data.get("local_start_path", ""),
            linux_credential_id=data.get("linux_credential_id", ""),
            gcp_bucket_profile_id=data.get("gcp_bucket_profile_id", ""),
        )


@dataclass
class TransferJob:
    """Represents a single file or folder transfer job in the queue."""

    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    source_label: str = ""
    dest_label: str = ""
    source_path: str = ""
    dest_path: str = ""
    is_dir: bool = False
    direction: TransferDirection = TransferDirection.TO_GCP
    left_mode: LeftPaneMode = LeftPaneMode.LOCAL
    total_bytes: int = 0
    transferred_bytes: int = 0
    status: TransferStatus = TransferStatus.QUEUED
    error_message: str = ""
    speed_bps: float = 0.0
