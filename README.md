# Bucket Bridge

**Bucket Bridge** is a WinSCP-style dual-pane desktop GUI application built with **PyQt6** for transferring files and folders between your **local Windows laptop/desktop** (or a **remote Linux machine over SSH/SFTP**) and **Google Cloud Storage (GCP) buckets**.

---

## Features

- **WinSCP-Style Dual-Pane Interface**
  - **Left Pane**: Browse your **Local Machine** (drives, folders, files) or switch to a **Remote Linux (SSH/SFTP)** host.
  - **Right Pane**: Browse **GCP Cloud Storage Buckets** and folder prefixes (`gs://<bucket>/<prefix>`), switch between accessible buckets, create prefixes, rename, and delete objects.
  - **Center Transfer Controls & Keyboard Shortcuts**: Transfer files/folders in either direction (`F5` Left → GCP, `F6` GCP → Left), double-click folders to navigate, filter current directories, and manage files via right-click context menus.
- **GCP Credential Discovery & Storage (`%APPDATA%`)**
  - Automatically scans Windows `%APPDATA%\gcloud` (e.g., `application_default_credentials.json`) and `%APPDATA%\BucketBridge\gcp_credentials` for GCP JSON credentials (`service_account` or `authorized_user`).
  - Supports importing `.json` key files or pasting JSON credentials directly, and saving multiple named **GCP Bucket Connections** (with bucket auto-fetch and connection testing).
- **Remote Linux (SFTP) ↔ GCP Bucket Bridge**
  - Save **two credentials together** as a reusable **Bridge Session**:
    1. **Remote Linux SSH/SFTP credential** (password or private key + optional passphrase, encrypted at rest using Windows DPAPI).
    2. **GCP Bucket profile** (linked to a saved GCP JSON credential).
  - Streams files and recursive directories directly between the remote Linux host and the GCP bucket with live progress, transfer speed, and cancellation support.
- **Background Transfer Queue & Session Log**
  - Non-blocking transfer worker thread with per-item progress bars, speed readout, cancellation, and timestamped session logging.
- **Windows Executable Packaging**
  - Includes a PyInstaller packaging script (`scripts/build_exe.py` and `package.bat`) that generates `dist\BucketBridge\BucketBridge.exe` along with its required `.dll` runtime libraries and subdirectories.

---

## Project Structure

```text
bucket-bridge/
├── bucket_bridge/
│   ├── main.py                 # Application entry point
│   ├── models.py               # Data models for sessions, credentials, and transfer jobs
│   ├── credentials.py          # %APPDATA% GCP JSON discovery, DPAPI encryption, profile store
│   ├── transfer.py             # Chunked streaming transfer engine & background queue worker
│   ├── backends/
│   │   ├── base.py             # Abstract FileBackend interface
│   │   ├── local_backend.py    # Local Windows/POSIX filesystem backend
│   │   ├── gcp_backend.py      # Google Cloud Storage backend
│   │   └── sftp_backend.py     # Remote Linux SSH/SFTP backend (Paramiko)
│   └── ui/
│       ├── main_window.py      # Dual-pane main window, transfer queue, and session log
│       ├── file_pane.py        # Reusable directory table pane with context menu
│       ├── connection_dialog.py# Session & Credential Manager dialog
│       └── theme.py            # Stylesheet and application icon
├── scripts/
│   └── build_exe.py            # PyInstaller packaging script
├── tests/                      # Automated unit & UI smoke tests
├── package.bat                 # Windows one-click packaging script
├── requirements.txt
└── .gitignore
```

---

## Running from Source

1. Create/activate the virtual environment and install dependencies:
   ```powershell
   .\venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
2. Launch the GUI:
   ```powershell
   .\venv\Scripts\python.exe -m bucket_bridge.main
   ```

---

## Credential Storage on Windows

- **GCP JSON credentials**: Discovered from `%APPDATA%\gcloud\` (such as `application_default_credentials.json`) or imported/saved into `%APPDATA%\BucketBridge\gcp_credentials\`.
- **Saved profiles & Bridge sessions**: Stored in `%APPDATA%\BucketBridge\profiles.json`. Linux SSH passwords and private key passphrases are protected with **Windows DPAPI** (`CryptProtectData`).

---

## Packaging into a Windows Executable (`.exe`)

Run the packaging script (which uses PyInstaller in `--onedir` mode to create `BucketBridge.exe` with its bundled DLLs and subdirectories under `dist\BucketBridge\`):

```powershell
.\package.bat
```

Or run the Python build script directly:

```powershell
.\venv\Scripts\python.exe scripts\build_exe.py
```

The distributable folder will be created at:
- `dist\BucketBridge\BucketBridge.exe`
- `dist\BucketBridge\_internal\` (Qt6, Python, OpenSSL/cryptography DLLs, and plugin subdirectories)

---

## Running Tests

```powershell
.\venv\Scripts\pytest.exe -v
```

---

## License

This project is licensed under the **MIT License** — free for anyone to use, modify, and distribute. See [LICENSE](LICENSE) for the full text.
