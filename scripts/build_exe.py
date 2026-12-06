"""Package Bucket Bridge into a Windows executable distribution using PyInstaller."""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import subprocess
import sys

ROOT_DIR = Path(__file__).resolve().parent.parent
ENTRY_SCRIPT = ROOT_DIR / "bucket_bridge" / "main.py"
DIST_DIR = ROOT_DIR / "dist"
BUILD_DIR = ROOT_DIR / "build"
APP_NAME = "BucketBridge"


def build_executable(onefile: bool = False) -> Path:
    """Invoke PyInstaller to produce dist/BucketBridge/BucketBridge.exe (with DLLs & subdirs)."""
    if not ENTRY_SCRIPT.is_file():
        raise FileNotFoundError(f"Entry script not found: {ENTRY_SCRIPT}")

    if BUILD_DIR.exists():
        shutil.rmtree(BUILD_DIR)
    target_dist = DIST_DIR / APP_NAME
    if target_dist.exists():
        shutil.rmtree(target_dist)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--name",
        APP_NAME,
        "--onefile" if onefile else "--onedir",
        "--paths",
        str(ROOT_DIR),
        # Ensure dynamically loaded GCP/SSH/crypto submodules are bundled
        "--collect-submodules",
        "google.cloud.storage",
        "--collect-submodules",
        "google.auth",
        "--collect-submodules",
        "google_crc32c",
        "--collect-submodules",
        "paramiko",
        "--collect-submodules",
        "cryptography",
        "--hidden-import",
        "PyQt6.sip",
        "--distpath",
        str(DIST_DIR),
        "--workpath",
        str(BUILD_DIR),
        "--specpath",
        str(BUILD_DIR),
        str(ENTRY_SCRIPT),
    ]

    print("Running PyInstaller:")
    print(" ", " ".join(cmd))
    subprocess.run(cmd, cwd=str(ROOT_DIR), check=True)

    exe_path = (
        DIST_DIR / f"{APP_NAME}.exe"
        if onefile
        else DIST_DIR / APP_NAME / f"{APP_NAME}.exe"
    )
    if not exe_path.is_file():
        raise RuntimeError(f"Expected executable was not generated: {exe_path}")

    if not onefile:
        for doc_name in ("README.md", "LICENSE"):
            doc_src = ROOT_DIR / doc_name
            if doc_src.is_file():
                shutil.copy2(doc_src, DIST_DIR / APP_NAME / doc_name)

        dll_count = len(list((DIST_DIR / APP_NAME).rglob("*.dll")))
        subdir_count = len([p for p in (DIST_DIR / APP_NAME).iterdir() if p.is_dir()])
        print(f"\nDistribution created: {DIST_DIR / APP_NAME}")
        print(f"Executable:          {exe_path}")
        print(f"Bundled DLL files:   {dll_count}")
        print(f"Subdirectories:      {subdir_count}")
    else:
        print(f"\nSingle-file executable created: {exe_path}")

    return exe_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Build BucketBridge Windows executable.")
    parser.add_argument(
        "--onefile",
        action="store_true",
        help="Bundle into a single .exe instead of a folder with DLLs and subdirectories.",
    )
    args = parser.parse_args()
    build_executable(onefile=args.onefile)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
