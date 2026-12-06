"""Credential storage, %APPDATA% GCP JSON discovery, and Windows DPAPI secret protection."""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import shutil
import sys
from typing import Optional

from bucket_bridge.models import (
    BridgeSession,
    GcpBucketProfile,
    GcpCredential,
    LinuxCredential,
)

DPAPI_PREFIX = "dpapi:"


def get_appdata_dir() -> Path:
    """Return the user's roaming AppData directory (%APPDATA% on Windows)."""
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata)
    if sys.platform == "win32":
        return Path.home() / "AppData" / "Roaming"
    return Path.home() / ".config"


def get_gcloud_config_dir(appdata_dir: Optional[Path] = None) -> Path:
    """Return the standard gcloud CLI configuration directory inside %APPDATA%."""
    base = appdata_dir or get_appdata_dir()
    env_dir = os.environ.get("CLOUDSDK_CONFIG")
    if env_dir and appdata_dir is None:
        return Path(env_dir)
    return base / "gcloud"


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def protect_secret(plaintext: str) -> str:
    """Encrypt a secret string using Windows DPAPI when available."""
    if not plaintext:
        return ""
    if sys.platform != "win32":
        return plaintext
    try:
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        raw = plaintext.encode("utf-8")
        buf = ctypes.create_string_buffer(raw, len(raw))
        in_blob = _DataBlob(len(raw), buf)
        out_blob = _DataBlob()
        if not crypt32.CryptProtectData(
            ctypes.byref(in_blob),
            "BucketBridge",
            None,
            None,
            None,
            0,
            ctypes.byref(out_blob),
        ):
            return plaintext
        try:
            encrypted = ctypes.string_at(out_blob.pbData, out_blob.cbData)
            return DPAPI_PREFIX + base64.b64encode(encrypted).decode("ascii")
        finally:
            kernel32.LocalFree(out_blob.pbData)
    except Exception:
        return plaintext


def unprotect_secret(stored: str) -> str:
    """Decrypt a DPAPI-protected secret string, or return plaintext as-is."""
    if not stored or not stored.startswith(DPAPI_PREFIX):
        return stored
    if sys.platform != "win32":
        return ""
    try:
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        raw = base64.b64decode(stored[len(DPAPI_PREFIX) :])
        buf = ctypes.create_string_buffer(raw, len(raw))
        in_blob = _DataBlob(len(raw), buf)
        out_blob = _DataBlob()
        if not crypt32.CryptUnprotectData(
            ctypes.byref(in_blob),
            None,
            None,
            None,
            None,
            0,
            ctypes.byref(out_blob),
        ):
            return ""
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData).decode("utf-8")
        finally:
            kernel32.LocalFree(out_blob.pbData)
    except Exception:
        return ""


def inspect_gcp_json_file(json_path: str | Path) -> dict:
    """Parse and validate a GCP credential JSON file.

    Supports service_account, authorized_user (ADC), and external_account JSON formats.
    Raises ValueError if the file is missing, invalid JSON, or missing required fields.
    """
    path = Path(json_path)
    if not path.is_file():
        raise ValueError(f"GCP credential file does not exist: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValueError(f"Invalid JSON in {path.name}: {exc}") from exc

    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object in {path.name}")

    cred_type = str(data.get("type", "")).strip()
    if cred_type == "service_account":
        if not data.get("client_email") or not data.get("private_key"):
            raise ValueError(
                f"Service account JSON '{path.name}' is missing 'client_email' or 'private_key'."
            )
    elif cred_type == "authorized_user":
        if not data.get("client_id") or not data.get("refresh_token"):
            raise ValueError(
                f"Authorized user JSON '{path.name}' is missing 'client_id' or 'refresh_token'."
            )
    elif cred_type in {"external_account", "impersonated_service_account"}:
        pass
    else:
        raise ValueError(
            f"Unsupported or missing GCP credential 'type' ({cred_type!r}) in {path.name}."
        )

    project_id = str(data.get("project_id") or data.get("quota_project_id") or "").strip()
    client_email = str(data.get("client_email") or data.get("account") or "").strip()
    return {
        "cred_type": cred_type,
        "project_id": project_id,
        "client_email": client_email,
        "json_path": str(path.resolve()),
    }


def discover_appdata_gcp_credentials(appdata_dir: Optional[Path] = None) -> list[dict]:
    """Discover GCP JSON credential files under %APPDATA%\\gcloud and %APPDATA%\\BucketBridge."""
    base = appdata_dir or get_appdata_dir()
    gcloud_dir = get_gcloud_config_dir(base)
    app_creds_dir = base / "BucketBridge" / "gcp_credentials"

    candidates: list[Path] = []
    adc = gcloud_dir / "application_default_credentials.json"
    if adc.is_file():
        candidates.append(adc)

    for folder in (gcloud_dir, gcloud_dir / "legacy_credentials", app_creds_dir):
        if folder.is_dir():
            for json_file in sorted(folder.rglob("*.json")):
                if json_file not in candidates:
                    candidates.append(json_file)

    discovered: list[dict] = []
    seen_paths: set[str] = set()
    for candidate in candidates:
        resolved = str(candidate.resolve())
        if resolved in seen_paths:
            continue
        try:
            meta = inspect_gcp_json_file(candidate)
            seen_paths.add(resolved)
            meta["suggested_name"] = _suggest_gcp_cred_name(candidate, meta)
            discovered.append(meta)
        except ValueError:
            continue
    return discovered


def _suggest_gcp_cred_name(path: Path, meta: dict) -> str:
    if path.name == "application_default_credentials.json":
        suffix = meta.get("project_id") or "default"
        return f"gcloud ADC ({suffix})"
    if meta.get("client_email"):
        return f"{meta['client_email']} ({meta.get('project_id') or path.stem})"
    return path.stem


def _sanitize_filename(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name.strip()).strip("._")
    return cleaned or "gcp_credential"


class CredentialStore:
    """Persists GCP credentials, GCP bucket profiles, Linux SSH profiles, and Bridge sessions."""

    def __init__(self, app_dir: Optional[Path] = None) -> None:
        self.app_dir = app_dir or (get_appdata_dir() / "BucketBridge")
        self.gcp_creds_dir = self.app_dir / "gcp_credentials"
        self.profiles_file = self.app_dir / "profiles.json"

        self.gcp_credentials: list[GcpCredential] = []
        self.gcp_buckets: list[GcpBucketProfile] = []
        self.linux_credentials: list[LinuxCredential] = []
        self.bridge_sessions: list[BridgeSession] = []

        self.ensure_dirs()
        self.load()

    def ensure_dirs(self) -> None:
        self.app_dir.mkdir(parents=True, exist_ok=True)
        self.gcp_creds_dir.mkdir(parents=True, exist_ok=True)

    def load(self) -> None:
        """Load saved profiles and decrypt protected secrets from profiles.json."""
        if not self.profiles_file.is_file():
            return
        try:
            raw = json.loads(self.profiles_file.read_text(encoding="utf-8"))
        except Exception:
            return

        self.gcp_credentials = [
            GcpCredential.from_dict(item) for item in raw.get("gcp_credentials", [])
        ]
        self.gcp_buckets = [
            GcpBucketProfile.from_dict(item) for item in raw.get("gcp_buckets", [])
        ]
        self.linux_credentials = []
        for item in raw.get("linux_credentials", []):
            cred = LinuxCredential.from_dict(item)
            cred.password = unprotect_secret(cred.password)
            cred.passphrase = unprotect_secret(cred.passphrase)
            self.linux_credentials.append(cred)
        self.bridge_sessions = [
            BridgeSession.from_dict(item) for item in raw.get("bridge_sessions", [])
        ]

    def save(self) -> None:
        """Persist all profiles to %APPDATA%\\BucketBridge\\profiles.json."""
        self.ensure_dirs()
        linux_serialized: list[dict] = []
        for cred in self.linux_credentials:
            entry = cred.to_dict()
            entry["password"] = protect_secret(cred.password)
            entry["passphrase"] = protect_secret(cred.passphrase)
            linux_serialized.append(entry)

        payload = {
            "version": 1,
            "gcp_credentials": [c.to_dict() for c in self.gcp_credentials],
            "gcp_buckets": [b.to_dict() for b in self.gcp_buckets],
            "linux_credentials": linux_serialized,
            "bridge_sessions": [s.to_dict() for s in self.bridge_sessions],
        }
        tmp_path = self.profiles_file.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp_path.replace(self.profiles_file)

    def import_gcp_json(
        self,
        source_json_path: str | Path,
        name: str = "",
        copy_to_appdata: bool = True,
    ) -> GcpCredential:
        """Validate a GCP JSON credential file and register/copy it in the store."""
        meta = inspect_gcp_json_file(source_json_path)
        src = Path(meta["json_path"])
        display_name = name.strip() or _suggest_gcp_cred_name(src, meta)

        target_path = src
        if copy_to_appdata:
            self.ensure_dirs()
            target_path = self.gcp_creds_dir / f"{_sanitize_filename(display_name)}.json"
            if target_path.resolve() != src.resolve():
                shutil.copy2(src, target_path)

        cred = GcpCredential(
            name=display_name,
            json_path=str(target_path.resolve()),
            cred_type=meta["cred_type"],
            project_id=meta["project_id"],
            client_email=meta["client_email"],
        )
        self.upsert_gcp_credential(cred)
        return cred

    def save_gcp_json_text(self, json_text: str, name: str) -> GcpCredential:
        """Save pasted GCP JSON content into %APPDATA%\\BucketBridge\\gcp_credentials."""
        self.ensure_dirs()
        try:
            parsed = json.loads(json_text)
        except Exception as exc:
            raise ValueError(f"Invalid JSON content: {exc}") from exc
        target = self.gcp_creds_dir / f"{_sanitize_filename(name)}.json"
        target.write_text(json.dumps(parsed, indent=2), encoding="utf-8")
        try:
            return self.import_gcp_json(target, name=name, copy_to_appdata=False)
        except Exception:
            target.unlink(missing_ok=True)
            raise

    # --- Generic upsert / delete / lookup helpers ---

    @staticmethod
    def _upsert(collection: list, item) -> None:
        for idx, existing in enumerate(collection):
            if existing.id == item.id:
                collection[idx] = item
                return
        collection.append(item)

    @staticmethod
    def _delete(collection: list, item_id: str) -> bool:
        before = len(collection)
        collection[:] = [item for item in collection if item.id != item_id]
        return len(collection) < before

    @staticmethod
    def _find(collection: list, item_id: str):
        for item in collection:
            if item.id == item_id:
                return item
        return None

    def upsert_gcp_credential(self, cred: GcpCredential) -> None:
        self._upsert(self.gcp_credentials, cred)
        self.save()

    def delete_gcp_credential(self, cred_id: str) -> bool:
        removed = self._delete(self.gcp_credentials, cred_id)
        if removed:
            self.save()
        return removed

    def get_gcp_credential(self, cred_id: str) -> Optional[GcpCredential]:
        return self._find(self.gcp_credentials, cred_id)

    def upsert_gcp_bucket(self, profile: GcpBucketProfile) -> None:
        self._upsert(self.gcp_buckets, profile)
        self.save()

    def delete_gcp_bucket(self, profile_id: str) -> bool:
        removed = self._delete(self.gcp_buckets, profile_id)
        if removed:
            self.save()
        return removed

    def get_gcp_bucket(self, profile_id: str) -> Optional[GcpBucketProfile]:
        return self._find(self.gcp_buckets, profile_id)

    def upsert_linux_credential(self, cred: LinuxCredential) -> None:
        self._upsert(self.linux_credentials, cred)
        self.save()

    def delete_linux_credential(self, cred_id: str) -> bool:
        removed = self._delete(self.linux_credentials, cred_id)
        if removed:
            self.save()
        return removed

    def get_linux_credential(self, cred_id: str) -> Optional[LinuxCredential]:
        return self._find(self.linux_credentials, cred_id)

    def upsert_bridge_session(self, session: BridgeSession) -> None:
        self._upsert(self.bridge_sessions, session)
        self.save()

    def delete_bridge_session(self, session_id: str) -> bool:
        removed = self._delete(self.bridge_sessions, session_id)
        if removed:
            self.save()
        return removed

    def get_bridge_session(self, session_id: str) -> Optional[BridgeSession]:
        return self._find(self.bridge_sessions, session_id)
