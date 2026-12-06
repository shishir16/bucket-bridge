"""Tests for %APPDATA% GCP JSON discovery, DPAPI secret protection, and CredentialStore."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bucket_bridge.credentials import (
    CredentialStore,
    discover_appdata_gcp_credentials,
    inspect_gcp_json_file,
    protect_secret,
    unprotect_secret,
)
from bucket_bridge.models import BridgeSession, GcpBucketProfile, LeftPaneMode, LinuxCredential


def _write_service_account_json(path: Path, project_id: str = "demo-proj") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "type": "service_account",
                "project_id": project_id,
                "private_key_id": "key123",
                "private_key": "-----BEGIN PRIVATE KEY-----\nFAKE\n-----END PRIVATE KEY-----\n",
                "client_email": f"sa@{project_id}.iam.gserviceaccount.com",
                "client_id": "1234567890",
            }
        ),
        encoding="utf-8",
    )
    return path


def _write_adc_json(path: Path, quota_project: str = "adc-proj") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "type": "authorized_user",
                "client_id": "client-id.apps.googleusercontent.com",
                "client_secret": "secret",
                "refresh_token": "1//refresh",
                "quota_project_id": quota_project,
            }
        ),
        encoding="utf-8",
    )
    return path


def test_inspect_and_discover_appdata_gcp_credentials(tmp_path: Path) -> None:
    appdata = tmp_path / "Roaming"
    adc = _write_adc_json(appdata / "gcloud" / "application_default_credentials.json")
    sa = _write_service_account_json(appdata / "BucketBridge" / "gcp_credentials" / "prod.json")
    # Invalid JSON should be skipped cleanly during discovery
    bad = appdata / "gcloud" / "random.json"
    bad.write_text('{"foo": "bar"}', encoding="utf-8")

    discovered = discover_appdata_gcp_credentials(appdata_dir=appdata)
    found_paths = {d["json_path"] for d in discovered}
    assert str(adc.resolve()) in found_paths
    assert str(sa.resolve()) in found_paths
    assert str(bad.resolve()) not in found_paths

    meta = inspect_gcp_json_file(sa)
    assert meta["cred_type"] == "service_account"
    assert meta["project_id"] == "demo-proj"
    assert meta["client_email"] == "sa@demo-proj.iam.gserviceaccount.com"


def test_inspect_invalid_gcp_json_raises(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text('{"type": "unknown"}', encoding="utf-8")
    with pytest.raises(ValueError):
        inspect_gcp_json_file(bad)


def test_dpapi_round_trip() -> None:
    secret = "S3cr3t!Passphrase#2026"
    protected = protect_secret(secret)
    assert protected != ""
    assert unprotect_secret(protected) == secret


def test_credential_store_save_and_reload_linux_and_gcp_pair(tmp_path: Path) -> None:
    app_dir = tmp_path / "BucketBridge"
    src_sa = _write_service_account_json(tmp_path / "downloads" / "my-sa.json", "bridge-proj")

    store = CredentialStore(app_dir=app_dir)
    gcp_cred = store.import_gcp_json(src_sa, name="Prod SA", copy_to_appdata=True)
    assert Path(gcp_cred.json_path).parent == store.gcp_creds_dir

    bucket_prof = GcpBucketProfile(
        name="Analytics Bucket",
        credential_id=gcp_cred.id,
        bucket_name="analytics-raw-data",
        default_prefix="incoming/",
    )
    store.upsert_gcp_bucket(bucket_prof)

    linux_cred = LinuxCredential(
        name="Ubuntu Worker",
        host="10.0.0.25",
        port=2222,
        username="ubuntu",
        auth_method="password",
        password="linux-password-123",
        default_path="/data",
    )
    store.upsert_linux_credential(linux_cred)

    session = BridgeSession(
        name="Ubuntu -> Analytics",
        left_mode=LeftPaneMode.LINUX_SFTP.value,
        linux_credential_id=linux_cred.id,
        gcp_bucket_profile_id=bucket_prof.id,
    )
    store.upsert_bridge_session(session)

    # Reload into a fresh store instance
    reloaded = CredentialStore(app_dir=app_dir)
    assert len(reloaded.gcp_credentials) == 1
    assert len(reloaded.gcp_buckets) == 1
    assert len(reloaded.linux_credentials) == 1
    assert len(reloaded.bridge_sessions) == 1
    assert reloaded.linux_credentials[0].password == "linux-password-123"
    assert reloaded.bridge_sessions[0].linux_credential_id == linux_cred.id
    assert reloaded.bridge_sessions[0].gcp_bucket_profile_id == bucket_prof.id
