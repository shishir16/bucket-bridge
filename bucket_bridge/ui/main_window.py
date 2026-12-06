"""Main WinSCP-style dual-pane window for Bucket Bridge."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import posixpath
from typing import Callable, Optional

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QAction, QKeySequence
from PyQt6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
    QHeaderView,
)

from bucket_bridge import __app_name__, __version__
from bucket_bridge.backends.base import FileBackend, format_size
from bucket_bridge.backends.gcp_backend import GcpBackend, normalize_prefix
from bucket_bridge.backends.local_backend import LocalBackend
from bucket_bridge.backends.sftp_backend import SftpBackend
from bucket_bridge.credentials import CredentialStore, discover_appdata_gcp_credentials
from bucket_bridge.models import (
    BridgeSession,
    FileEntry,
    LeftPaneMode,
    TransferDirection,
    TransferJob,
    TransferStatus,
)
from bucket_bridge.transfer import TransferQueueWorker
from bucket_bridge.ui.connection_dialog import ConnectionDialog
from bucket_bridge.ui.file_pane import FilePaneWidget
from bucket_bridge.ui.theme import build_app_icon


class _AsyncCallThread(QThread):
    """Run a blocking backend call off the GUI thread and emit result or error."""

    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, fn: Callable[[], object]) -> None:
        super().__init__()
        self._fn = fn

    def run(self) -> None:
        try:
            res = self._fn()
            self.succeeded.emit(res)
        except Exception as exc:
            self.failed.emit(str(exc))


class MainWindow(QMainWindow):
    """Dual-pane file manager and transfer UI for Local/Linux SFTP <-> GCP Bucket."""

    def __init__(self, store: Optional[CredentialStore] = None) -> None:
        super().__init__()
        self.store = store or CredentialStore()
        self.local_backend = LocalBackend()
        self.sftp_backend = SftpBackend()
        self.gcp_backend = GcpBackend()

        self._left_mode = LeftPaneMode.LOCAL
        self._left_path = self.local_backend.current_root()
        self._right_path = ""
        self._active_threads: list[_AsyncCallThread] = []
        self._job_rows: dict[str, int] = {}
        self._jobs: dict[str, TransferJob] = {}

        self.transfer_worker = TransferQueueWorker(gcp=self.gcp_backend, sftp=self.sftp_backend)
        self.transfer_worker.job_started.connect(self._on_job_started)
        self.transfer_worker.job_progress.connect(self._on_job_progress)
        self.transfer_worker.job_finished.connect(self._on_job_finished)
        self.transfer_worker.log_message.connect(self.append_log)
        self.transfer_worker.queue_idle.connect(self._on_queue_idle)

        self.setWindowTitle(f"{__app_name__} v{__version__} — GCP & Linux Bucket Transfer")
        self.setWindowIcon(build_app_icon())
        self.resize(1320, 820)

        self._build_menu()
        self._build_toolbar()
        self._build_central_ui()
        self._refresh_toolbar_profiles()

        # Load local pane immediately on startup
        self._load_left_dir(self._left_path)
        self._update_left_header()
        self._update_right_header()
        self.append_log("INFO", f"{__app_name__} initialized. Config dir: {self.store.app_dir}")
        self._auto_discover_hint()

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------
    def _build_menu(self) -> None:
        menu_bar = self.menuBar()

        session_menu = menu_bar.addMenu("&Session")
        open_mgr = QAction("&Session & Credential Manager...", self)
        open_mgr.setShortcut(QKeySequence("Ctrl+N"))
        open_mgr.triggered.connect(self.open_connection_manager)
        session_menu.addAction(open_mgr)

        disc_act = QAction("&Disconnect Remote Connections", self)
        disc_act.triggered.connect(self.disconnect_remotes)
        session_menu.addAction(disc_act)
        session_menu.addSeparator()

        exit_act = QAction("E&xit", self)
        exit_act.triggered.connect(self.close)
        session_menu.addAction(exit_act)

        transfer_menu = menu_bar.addMenu("&Transfer")
        up_act = QAction("Transfer Left -> Right (&GCP)", self)
        up_act.setShortcut(QKeySequence("F5"))
        up_act.triggered.connect(self.transfer_left_to_right)
        transfer_menu.addAction(up_act)

        down_act = QAction("Transfer Right (GCP) -> &Left", self)
        down_act.setShortcut(QKeySequence("F6"))
        down_act.triggered.connect(self.transfer_right_to_left)
        transfer_menu.addAction(down_act)

        transfer_menu.addSeparator()
        cancel_act = QAction("&Cancel All Transfers", self)
        cancel_act.triggered.connect(self.transfer_worker.cancel_all)
        transfer_menu.addAction(cancel_act)

        view_menu = menu_bar.addMenu("&View")
        ref_act = QAction("&Refresh Both Panes", self)
        ref_act.setShortcut(QKeySequence("Ctrl+R"))
        ref_act.triggered.connect(self.refresh_both_panes)
        view_menu.addAction(ref_act)

        help_menu = menu_bar.addMenu("&Help")
        about_act = QAction("&About Bucket Bridge", self)
        about_act.triggered.connect(self._show_about)
        help_menu.addAction(about_act)

    def _build_toolbar(self) -> None:
        tb = QToolBar("Main Toolbar")
        tb.setMovable(False)
        self.addToolBar(tb)

        mgr_btn = QPushButton("Session & Credentials")
        mgr_btn.setObjectName("primaryBtn")
        mgr_btn.clicked.connect(self.open_connection_manager)
        tb.addWidget(mgr_btn)

        tb.addSeparator()
        tb.addWidget(QLabel(" Left Mode: "))
        self.left_mode_combo = QComboBox()
        self.left_mode_combo.addItem("Local Machine", LeftPaneMode.LOCAL.value)
        self.left_mode_combo.addItem("Remote Linux (SFTP)", LeftPaneMode.LINUX_SFTP.value)
        self.left_mode_combo.currentIndexChanged.connect(self._on_toolbar_left_mode_changed)
        tb.addWidget(self.left_mode_combo)

        self.linux_profile_combo = QComboBox()
        self.linux_profile_combo.setMinimumWidth(160)
        tb.addWidget(self.linux_profile_combo)

        self.connect_linux_btn = QPushButton("Connect Linux")
        self.connect_linux_btn.clicked.connect(self._connect_selected_linux_from_toolbar)
        tb.addWidget(self.connect_linux_btn)

        tb.addSeparator()
        tb.addWidget(QLabel(" GCP Bucket: "))
        self.gcp_profile_combo = QComboBox()
        self.gcp_profile_combo.setMinimumWidth(190)
        tb.addWidget(self.gcp_profile_combo)

        self.connect_gcp_btn = QPushButton("Connect GCP")
        self.connect_gcp_btn.clicked.connect(self._connect_selected_gcp_from_toolbar)
        tb.addWidget(self.connect_gcp_btn)

        tb.addSeparator()
        refresh_both_btn = QPushButton("Refresh Both")
        refresh_both_btn.clicked.connect(self.refresh_both_panes)
        tb.addWidget(refresh_both_btn)

        self._sync_linux_toolbar_visibility()

    def _build_central_ui(self) -> None:
        central = QWidget()
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(6, 6, 6, 6)
        main_layout.setSpacing(6)

        v_splitter = QSplitter(Qt.Orientation.Vertical)

        # Top area: Left Pane | Center Action Strip | Right Pane
        panes_container = QWidget()
        panes_layout = QHBoxLayout(panes_container)
        panes_layout.setContentsMargins(0, 0, 0, 0)
        panes_layout.setSpacing(4)

        self.left_pane = FilePaneWidget("LOCAL MACHINE", "Transfer -> GCP (F5)")
        self.right_pane = FilePaneWidget("GCP BUCKET", "<- Transfer to Left (F6)")

        # Wire Left Pane signals
        self.left_pane.navigate_requested.connect(self._load_left_dir)
        self.left_pane.up_requested.connect(self._left_up)
        self.left_pane.home_requested.connect(self._left_home)
        self.left_pane.refresh_requested.connect(lambda: self._load_left_dir(self._left_path))
        self.left_pane.mkdir_requested.connect(self._left_mkdir)
        self.left_pane.rename_requested.connect(self._left_rename)
        self.left_pane.delete_requested.connect(self._left_delete)
        self.left_pane.transfer_requested.connect(lambda items: self.transfer_left_to_right(items))
        self.left_pane.root_selected.connect(self._load_left_dir)

        # Wire Right Pane signals
        self.right_pane.navigate_requested.connect(self._load_right_dir)
        self.right_pane.up_requested.connect(self._right_up)
        self.right_pane.home_requested.connect(lambda: self._load_right_dir(""))
        self.right_pane.refresh_requested.connect(lambda: self._load_right_dir(self._right_path))
        self.right_pane.mkdir_requested.connect(self._right_mkdir)
        self.right_pane.rename_requested.connect(self._right_rename)
        self.right_pane.delete_requested.connect(self._right_delete)
        self.right_pane.transfer_requested.connect(lambda items: self.transfer_right_to_left(items))
        self.right_pane.root_selected.connect(self._on_right_bucket_switched)

        # Center transfer strip
        strip = QWidget()
        strip_layout = QVBoxLayout(strip)
        strip_layout.setContentsMargins(2, 0, 2, 0)
        strip_layout.addStretch(1)

        self.to_gcp_btn = QPushButton("->\nGCP\n(F5)")
        self.to_gcp_btn.setObjectName("primaryBtn")
        self.to_gcp_btn.setToolTip("Transfer selected items from Left Pane to GCP Bucket (F5)")
        self.to_gcp_btn.setMinimumWidth(56)
        self.to_gcp_btn.clicked.connect(lambda: self.transfer_left_to_right())

        self.from_gcp_btn = QPushButton("<-\nLeft\n(F6)")
        self.from_gcp_btn.setToolTip("Download selected items from GCP Bucket to Left Pane (F6)")
        self.from_gcp_btn.setMinimumWidth(56)
        self.from_gcp_btn.clicked.connect(lambda: self.transfer_right_to_left())

        strip_layout.addWidget(self.to_gcp_btn)
        strip_layout.addSpacing(10)
        strip_layout.addWidget(self.from_gcp_btn)
        strip_layout.addStretch(1)

        panes_layout.addWidget(self.left_pane, 1)
        panes_layout.addWidget(strip)
        panes_layout.addWidget(self.right_pane, 1)
        v_splitter.addWidget(panes_container)

        # Bottom area: Transfer Queue & Session Log
        bottom_tabs = QTabWidget()

        queue_tab = QWidget()
        q_layout = QVBoxLayout(queue_tab)
        q_layout.setContentsMargins(4, 4, 4, 4)

        q_controls = QHBoxLayout()
        cancel_btn = QPushButton("Cancel Active / Queued")
        cancel_btn.setObjectName("dangerBtn")
        cancel_btn.clicked.connect(self.transfer_worker.cancel_all)
        clear_btn = QPushButton("Clear Completed")
        clear_btn.clicked.connect(self._clear_completed_jobs)
        q_controls.addWidget(QLabel("Transfer Queue"))
        q_controls.addStretch(1)
        q_controls.addWidget(clear_btn)
        q_controls.addWidget(cancel_btn)
        q_layout.addLayout(q_controls)

        self.queue_table = QTableWidget(0, 7)
        self.queue_table.setHorizontalHeaderLabels(
            ["Direction", "Source", "Destination", "Size", "Progress", "Speed", "Status"]
        )
        self.queue_table.verticalHeader().setVisible(False)
        self.queue_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        qh = self.queue_table.horizontalHeader()
        qh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        qh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        qh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        qh.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        qh.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.queue_table.setColumnWidth(4, 140)
        qh.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        qh.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        q_layout.addWidget(self.queue_table, 1)
        bottom_tabs.addTab(queue_tab, "Transfer Queue")

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(1000)
        bottom_tabs.addTab(self.log_view, "Session Log")

        v_splitter.addWidget(bottom_tabs)
        v_splitter.setSizes([540, 210])

        main_layout.addWidget(v_splitter, 1)
        self.setCentralWidget(central)
        self.statusBar().showMessage("Ready — Select or configure a GCP Bucket connection to begin.")

    # ------------------------------------------------------------------
    # Helpers: async runner, logging, headers, profiles
    # ------------------------------------------------------------------
    def _run_async(self, fn: Callable[[], object], on_success, on_error=None) -> None:
        thread = _AsyncCallThread(fn)
        self._active_threads.append(thread)

        def _cleanup() -> None:
            if thread in self._active_threads:
                self._active_threads.remove(thread)
            thread.deleteLater()

        thread.succeeded.connect(on_success)
        thread.failed.connect(
            on_error if on_error is not None else lambda msg: self._show_error("Operation Error", msg)
        )
        thread.finished.connect(_cleanup)
        thread.start()

    def _show_error(self, title: str, message: str) -> None:
        self.append_log("ERROR", f"{title}: {message}")
        QMessageBox.critical(self, title, message)

    def append_log(self, level: str, message: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self.log_view.appendPlainText(f"[{ts}] [{level}] {message}")

    def _auto_discover_hint(self) -> None:
        if not self.store.gcp_credentials:
            found = discover_appdata_gcp_credentials()
            if found:
                self.append_log(
                    "INFO",
                    f"Detected {len(found)} GCP JSON credential(s) in %APPDATA%. "
                    "Open 'Session & Credentials' -> 'GCP Credentials & Buckets' to import them.",
                )

    def _refresh_toolbar_profiles(self) -> None:
        prev_linux = self.linux_profile_combo.currentData()
        self.linux_profile_combo.clear()
        for cred in self.store.linux_credentials:
            self.linux_profile_combo.addItem(
                f"{cred.name} ({cred.username}@{cred.host})", cred.id
            )
        if prev_linux:
            ConnectionDialog._select_combo_by_data(self.linux_profile_combo, prev_linux)

        prev_gcp = self.gcp_profile_combo.currentData()
        self.gcp_profile_combo.clear()
        for prof in self.store.gcp_buckets:
            self.gcp_profile_combo.addItem(
                f"{prof.name} (gs://{prof.bucket_name})", prof.id
            )
        if prev_gcp:
            ConnectionDialog._select_combo_by_data(self.gcp_profile_combo, prev_gcp)

    def _sync_linux_toolbar_visibility(self) -> None:
        is_linux = self.left_mode_combo.currentData() == LeftPaneMode.LINUX_SFTP.value
        self.linux_profile_combo.setVisible(is_linux)
        self.connect_linux_btn.setVisible(is_linux)

    def _active_left_backend(self) -> FileBackend:
        if self._left_mode == LeftPaneMode.LINUX_SFTP:
            return self.sftp_backend
        return self.local_backend

    def _update_left_header(self) -> None:
        if self._left_mode == LeftPaneMode.LOCAL:
            self.left_pane.set_header("LOCAL MACHINE", str(Path(self._left_path)), "#e0f2fe")
            self.left_pane.set_roots(self.local_backend.list_roots(), Path(self._left_path).drive + "\\")
        else:
            if self.sftp_backend.is_connected() and self.sftp_backend.profile:
                p = self.sftp_backend.profile
                self.left_pane.set_header(
                    "REMOTE LINUX (SFTP)",
                    f"{p.username}@{p.host}:{p.port}",
                    "#dcfce7",
                )
            else:
                self.left_pane.set_header("REMOTE LINUX (SFTP)", "Not connected", "#fef3c7")
            self.left_pane.set_roots(["/"], "/")

    def _update_right_header(self) -> None:
        if self.gcp_backend.is_connected():
            self.right_pane.set_header(
                "GCP BUCKET",
                f"gs://{self.gcp_backend.bucket_name} ({self.gcp_backend.credential_name})",
                "#ede9fe",
            )
        else:
            self.right_pane.set_header("GCP BUCKET", "Not connected", "#f1f5f9")
            self.right_pane.set_roots([])

    def _update_status_bar(self) -> None:
        if self._left_mode == LeftPaneMode.LOCAL:
            left_desc = "Local Machine"
        elif self.sftp_backend.is_connected() and self.sftp_backend.profile:
            p = self.sftp_backend.profile
            left_desc = f"Linux SFTP ({p.username}@{p.host})"
        else:
            left_desc = "Linux SFTP (disconnected)"

        right_desc = (
            f"gs://{self.gcp_backend.bucket_name}"
            if self.gcp_backend.is_connected()
            else "GCP (disconnected)"
        )
        self.statusBar().showMessage(f"Active Bridge: {left_desc}  <-->  {right_desc}")

    # ------------------------------------------------------------------
    # Connections & Session Manager
    # ------------------------------------------------------------------
    def open_connection_manager(self) -> None:
        dlg = ConnectionDialog(self.store, parent=self)
        accepted = dlg.exec()
        self._refresh_toolbar_profiles()
        if accepted == ConnectionDialog.DialogCode.Accepted and dlg.selected_session:
            self.apply_bridge_session(dlg.selected_session)

    def apply_bridge_session(self, sess: BridgeSession) -> None:
        """Connect both panes according to a saved or ad-hoc BridgeSession."""
        if sess.left_mode == LeftPaneMode.LINUX_SFTP.value:
            idx = self.left_mode_combo.findData(LeftPaneMode.LINUX_SFTP.value)
            if idx >= 0:
                self.left_mode_combo.blockSignals(True)
                self.left_mode_combo.setCurrentIndex(idx)
                self.left_mode_combo.blockSignals(False)
            self._left_mode = LeftPaneMode.LINUX_SFTP
            self._sync_linux_toolbar_visibility()
            ConnectionDialog._select_combo_by_data(
                self.linux_profile_combo, sess.linux_credential_id
            )
            self._connect_linux_by_id(sess.linux_credential_id)
        else:
            idx = self.left_mode_combo.findData(LeftPaneMode.LOCAL.value)
            if idx >= 0:
                self.left_mode_combo.blockSignals(True)
                self.left_mode_combo.setCurrentIndex(idx)
                self.left_mode_combo.blockSignals(False)
            self._left_mode = LeftPaneMode.LOCAL
            self._sync_linux_toolbar_visibility()
            start_local = sess.local_start_path or self.local_backend.current_root()
            self._update_left_header()
            self._load_left_dir(start_local)

        if sess.gcp_bucket_profile_id:
            ConnectionDialog._select_combo_by_data(
                self.gcp_profile_combo, sess.gcp_bucket_profile_id
            )
            self._connect_gcp_by_id(sess.gcp_bucket_profile_id)

    def _on_toolbar_left_mode_changed(self) -> None:
        mode = self.left_mode_combo.currentData()
        self._left_mode = (
            LeftPaneMode.LINUX_SFTP
            if mode == LeftPaneMode.LINUX_SFTP.value
            else LeftPaneMode.LOCAL
        )
        self._sync_linux_toolbar_visibility()
        self._update_left_header()
        if self._left_mode == LeftPaneMode.LOCAL:
            self._load_left_dir(self.local_backend.current_root())
        else:
            if self.sftp_backend.is_connected():
                self._load_left_dir(self.sftp_backend.current_root())
            else:
                self.left_pane.clear_entries("Select a Linux credential and click Connect Linux")
        self._update_status_bar()

    def _connect_selected_linux_from_toolbar(self) -> None:
        linux_id = self.linux_profile_combo.currentData()
        if not linux_id:
            self.open_connection_manager()
            return
        self._connect_linux_by_id(linux_id)

    def _connect_linux_by_id(self, linux_id: str) -> None:
        cred = self.store.get_linux_credential(linux_id)
        if cred is None:
            self._show_error("Missing Linux Profile", "Selected Linux SSH credential was not found.")
            return
        self.statusBar().showMessage(f"Connecting to {cred.username}@{cred.host}:{cred.port}...")
        self.append_log("INFO", f"Connecting to Linux SFTP: {cred.username}@{cred.host}:{cred.port}")

        def _do():
            self.sftp_backend.connect(cred)
            root = self.sftp_backend.current_root()
            entries = self.sftp_backend.list_dir(root)
            return root, entries

        def _ok(res) -> None:
            root, entries = res
            self._left_mode = LeftPaneMode.LINUX_SFTP
            self._left_path = root
            self._update_left_header()
            self.left_pane.set_entries(entries, root)
            self.transfer_worker.set_backends(self.gcp_backend, self.sftp_backend)
            self._update_status_bar()
            self.append_log("INFO", f"Connected to Linux SFTP: {cred.username}@{cred.host} ({root})")

        self._run_async(_do, _ok)

    def _connect_selected_gcp_from_toolbar(self) -> None:
        gcp_id = self.gcp_profile_combo.currentData()
        if not gcp_id:
            self.open_connection_manager()
            return
        self._connect_gcp_by_id(gcp_id)

    def _connect_gcp_by_id(self, gcp_id: str) -> None:
        prof = self.store.get_gcp_bucket(gcp_id)
        if prof is None:
            self._show_error("Missing GCP Profile", "Selected GCP Bucket profile was not found.")
            return
        cred = self.store.get_gcp_credential(prof.credential_id)
        if cred is None:
            self._show_error(
                "Missing GCP Credential",
                f"The JSON credential linked to '{prof.name}' could not be found.",
            )
            return

        self.statusBar().showMessage(f"Connecting to gs://{prof.bucket_name}...")
        self.append_log("INFO", f"Connecting to GCP bucket gs://{prof.bucket_name} using {cred.name}")

        def _do():
            self.gcp_backend.connect_profile(cred, prof)
            prefix = normalize_prefix(prof.default_prefix)
            entries = self.gcp_backend.list_dir(prefix)
            try:
                buckets = self.gcp_backend.list_buckets()
            except Exception:
                buckets = [prof.bucket_name]
            if prof.bucket_name not in buckets:
                buckets.insert(0, prof.bucket_name)
            return prefix, entries, buckets

        def _ok(res) -> None:
            prefix, entries, buckets = res
            self._right_path = prefix
            self._update_right_header()
            self.right_pane.set_roots(buckets, self.gcp_backend.bucket_name)
            self.right_pane.set_entries(entries, prefix)
            self.transfer_worker.set_backends(self.gcp_backend, self.sftp_backend)
            self._update_status_bar()
            self.append_log("INFO", f"Connected to gs://{self.gcp_backend.bucket_name}/{prefix}")

        self._run_async(_do, _ok)

    def _on_right_bucket_switched(self, bucket_name: str) -> None:
        if not self.gcp_backend.is_connected() or bucket_name == self.gcp_backend.bucket_name:
            return
        self.append_log("INFO", f"Switching active GCP bucket to gs://{bucket_name}")

        def _do():
            self.gcp_backend.select_bucket(bucket_name)
            return self.gcp_backend.list_dir("")

        def _ok(entries) -> None:
            self._right_path = ""
            self._update_right_header()
            self.right_pane.set_entries(entries, "")
            self._update_status_bar()

        self._run_async(_do, _ok)

    def disconnect_remotes(self) -> None:
        self.sftp_backend.close()
        self.gcp_backend.close()
        if self._left_mode == LeftPaneMode.LINUX_SFTP:
            self.left_pane.clear_entries("Disconnected")
        self.right_pane.clear_entries("Disconnected")
        self._update_left_header()
        self._update_right_header()
        self._update_status_bar()
        self.append_log("INFO", "Disconnected remote SFTP and GCP sessions.")

    # ------------------------------------------------------------------
    # Pane Navigation & File Ops
    # ------------------------------------------------------------------
    def _load_left_dir(self, path: str) -> None:
        backend = self._active_left_backend()
        if not backend.is_connected():
            self.left_pane.clear_entries("Not connected")
            return
        target = path or backend.current_root()

        if self._left_mode == LeftPaneMode.LOCAL:
            try:
                entries = self.local_backend.list_dir(target)
                self._left_path = str(Path(target).resolve())
                self.left_pane.set_entries(entries, self._left_path)
                self._update_left_header()
            except Exception as exc:
                self._show_error("Local Folder Error", str(exc))
        else:
            self._run_async(
                lambda: (target, self.sftp_backend.list_dir(target)),
                lambda res: self._on_left_sftp_loaded(res[0], res[1]),
            )

    def _on_left_sftp_loaded(self, target: str, entries: list[FileEntry]) -> None:
        self._left_path = posixpath.normpath(target)
        self.left_pane.set_entries(entries, self._left_path)

    def _left_up(self) -> None:
        backend = self._active_left_backend()
        if not backend.is_connected():
            return
        parent = backend.parent_path(self._left_path)
        if parent is not None:
            self._load_left_dir(parent)

    def _left_home(self) -> None:
        backend = self._active_left_backend()
        if backend.is_connected():
            self._load_left_dir(backend.current_root())

    def _left_mkdir(self, name: str) -> None:
        backend = self._active_left_backend()
        if not backend.is_connected():
            return
        if self._left_mode == LeftPaneMode.LOCAL:
            try:
                backend.mkdir(self._left_path, name)
                self._load_left_dir(self._left_path)
            except Exception as exc:
                self._show_error("New Folder Failed", str(exc))
        else:
            self._run_async(
                lambda: backend.mkdir(self._left_path, name),
                lambda _: self._load_left_dir(self._left_path),
            )

    def _left_rename(self, entry: FileEntry, new_name: str) -> None:
        backend = self._active_left_backend()
        if not backend.is_connected():
            return
        if self._left_mode == LeftPaneMode.LOCAL:
            try:
                backend.rename(entry.full_path, new_name)
                self._load_left_dir(self._left_path)
            except Exception as exc:
                self._show_error("Rename Failed", str(exc))
        else:
            self._run_async(
                lambda: backend.rename(entry.full_path, new_name),
                lambda _: self._load_left_dir(self._left_path),
            )

    def _left_delete(self, entries: list[FileEntry]) -> None:
        backend = self._active_left_backend()
        if not backend.is_connected():
            return

        def _do():
            for e in entries:
                backend.delete(e.full_path, is_dir=e.is_dir)

        if self._left_mode == LeftPaneMode.LOCAL:
            try:
                _do()
                self._load_left_dir(self._left_path)
            except Exception as exc:
                self._show_error("Delete Failed", str(exc))
        else:
            self._run_async(_do, lambda _: self._load_left_dir(self._left_path))

    def _load_right_dir(self, prefix: str) -> None:
        if not self.gcp_backend.is_connected():
            self.right_pane.clear_entries("Not connected to GCP bucket")
            return
        norm = normalize_prefix(prefix)
        self._run_async(
            lambda: (norm, self.gcp_backend.list_dir(norm)),
            lambda res: self._on_right_loaded(res[0], res[1]),
        )

    def _on_right_loaded(self, prefix: str, entries: list[FileEntry]) -> None:
        self._right_path = prefix
        self.right_pane.set_entries(entries, prefix)

    def _right_up(self) -> None:
        if not self.gcp_backend.is_connected():
            return
        parent = self.gcp_backend.parent_path(self._right_path)
        if parent is not None:
            self._load_right_dir(parent)

    def _right_mkdir(self, name: str) -> None:
        if not self.gcp_backend.is_connected():
            return
        self._run_async(
            lambda: self.gcp_backend.mkdir(self._right_path, name),
            lambda _: self._load_right_dir(self._right_path),
        )

    def _right_rename(self, entry: FileEntry, new_name: str) -> None:
        if not self.gcp_backend.is_connected():
            return
        self._run_async(
            lambda: self.gcp_backend.rename(entry.full_path, new_name),
            lambda _: self._load_right_dir(self._right_path),
        )

    def _right_delete(self, entries: list[FileEntry]) -> None:
        if not self.gcp_backend.is_connected():
            return

        def _do():
            for e in entries:
                self.gcp_backend.delete(e.full_path, is_dir=e.is_dir)

        self._run_async(_do, lambda _: self._load_right_dir(self._right_path))

    def refresh_both_panes(self) -> None:
        self._load_left_dir(self._left_path)
        if self.gcp_backend.is_connected():
            self._load_right_dir(self._right_path)

    # ------------------------------------------------------------------
    # Transfer Enqueueing & Queue Progress
    # ------------------------------------------------------------------
    def _ensure_ready_for_transfer(self) -> bool:
        if not self.gcp_backend.is_connected():
            QMessageBox.warning(
                self,
                "GCP Not Connected",
                "Please connect to a GCP Bucket first using the toolbar or Session Manager.",
            )
            return False
        if self._left_mode == LeftPaneMode.LINUX_SFTP and not self.sftp_backend.is_connected():
            QMessageBox.warning(
                self,
                "Linux SFTP Not Connected",
                "Left pane is set to Remote Linux (SFTP). Please connect a Linux SSH credential first.",
            )
            return False
        return True

    def transfer_left_to_right(self, items: Optional[list[FileEntry]] = None) -> None:
        if not self._ensure_ready_for_transfer():
            return
        selected = items if items is not None else self.left_pane.selected_entries()
        if not selected:
            QMessageBox.information(self, "No Selection", "Select one or more items in the left pane.")
            return

        jobs: list[TransferJob] = []
        left_tag = "Linux" if self._left_mode == LeftPaneMode.LINUX_SFTP else "Local"
        for entry in selected:
            dest_key = self.gcp_backend.join_path(self._right_path, entry.name)
            if entry.is_dir:
                dest_key = normalize_prefix(dest_key)
            jobs.append(
                TransferJob(
                    source_label=f"[{left_tag}] {entry.full_path}",
                    dest_label=self.gcp_backend.format_gs_uri(dest_key),
                    source_path=entry.full_path,
                    dest_path=dest_key,
                    is_dir=entry.is_dir,
                    direction=TransferDirection.TO_GCP,
                    left_mode=self._left_mode,
                    total_bytes=entry.size,
                )
            )
        self._enqueue_jobs(jobs)

    def transfer_right_to_left(self, items: Optional[list[FileEntry]] = None) -> None:
        if not self._ensure_ready_for_transfer():
            return
        selected = items if items is not None else self.right_pane.selected_entries()
        if not selected:
            QMessageBox.information(self, "No Selection", "Select one or more items in the GCP pane.")
            return

        jobs: list[TransferJob] = []
        left_backend = self._active_left_backend()
        left_tag = "Linux" if self._left_mode == LeftPaneMode.LINUX_SFTP else "Local"
        for entry in selected:
            dest_path = left_backend.join_path(self._left_path, entry.name)
            jobs.append(
                TransferJob(
                    source_label=self.gcp_backend.format_gs_uri(entry.full_path),
                    dest_label=f"[{left_tag}] {dest_path}",
                    source_path=entry.full_path,
                    dest_path=dest_path,
                    is_dir=entry.is_dir,
                    direction=TransferDirection.FROM_GCP,
                    left_mode=self._left_mode,
                    total_bytes=entry.size,
                )
            )
        self._enqueue_jobs(jobs)

    def _enqueue_jobs(self, jobs: list[TransferJob]) -> None:
        for job in jobs:
            self._jobs[job.id] = job
            row = self.queue_table.rowCount()
            self.queue_table.insertRow(row)
            self._job_rows[job.id] = row

            left_lbl = "Linux" if job.left_mode == LeftPaneMode.LINUX_SFTP else "Local"
            dir_lbl = (
                f"{left_lbl} -> GCP"
                if job.direction == TransferDirection.TO_GCP
                else f"GCP -> {left_lbl}"
            )
            self.queue_table.setItem(row, 0, QTableWidgetItem(dir_lbl))
            self.queue_table.setItem(row, 1, QTableWidgetItem(job.source_label))
            self.queue_table.setItem(row, 2, QTableWidgetItem(job.dest_label))
            self.queue_table.setItem(
                row, 3, QTableWidgetItem("Folder" if job.is_dir else format_size(job.total_bytes))
            )

            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(0)
            self.queue_table.setCellWidget(row, 4, bar)
            self.queue_table.setItem(row, 5, QTableWidgetItem("-"))
            self.queue_table.setItem(row, 6, QTableWidgetItem(job.status.value))

        self.transfer_worker.set_backends(self.gcp_backend, self.sftp_backend)
        self.transfer_worker.enqueue(jobs)

    def _on_job_started(self, job_id: str) -> None:
        row = self._job_rows.get(job_id)
        if row is not None and row < self.queue_table.rowCount():
            self.queue_table.item(row, 6).setText(TransferStatus.TRANSFERRING.value)

    def _on_job_progress(self, job_id: str, done: int, total: int, bps: float) -> None:
        row = self._job_rows.get(job_id)
        if row is None or row >= self.queue_table.rowCount():
            return
        self.queue_table.item(row, 3).setText(format_size(total))
        bar = self.queue_table.cellWidget(row, 4)
        if isinstance(bar, QProgressBar):
            pct = 100 if total <= 0 else min(100, int((done / total) * 100))
            bar.setValue(pct)
        self.queue_table.item(row, 5).setText(f"{format_size(int(bps))}/s" if bps > 0 else "-")

    def _on_job_finished(self, job_id: str, status: str, error_msg: str) -> None:
        row = self._job_rows.get(job_id)
        if row is None or row >= self.queue_table.rowCount():
            return
        bar = self.queue_table.cellWidget(row, 4)
        if isinstance(bar, QProgressBar) and status == TransferStatus.DONE.value:
            bar.setValue(100)
        status_item = self.queue_table.item(row, 6)
        status_item.setText(status if not error_msg else f"{status}: {error_msg}")
        if error_msg:
            status_item.setToolTip(error_msg)

    def _on_queue_idle(self) -> None:
        self.refresh_both_panes()

    def _clear_completed_jobs(self) -> None:
        keep_statuses = {TransferStatus.QUEUED.value, TransferStatus.TRANSFERRING.value}
        for row in range(self.queue_table.rowCount() - 1, -1, -1):
            status_text = self.queue_table.item(row, 6).text().split(":", 1)[0]
            if status_text not in keep_statuses:
                self.queue_table.removeRow(row)
                for jid, r in list(self._job_rows.items()):
                    if r == row:
                        self._job_rows.pop(jid, None)
                    elif r > row:
                        self._job_rows[jid] = r - 1

    def _show_about(self) -> None:
        QMessageBox.about(
            self,
            f"About {__app_name__}",
            f"<b>{__app_name__} v{__version__}</b><br><br>"
            "WinSCP-style dual-pane file transfer client for:<br>"
            "• Local Machine &lt;-&gt; GCP Cloud Storage Buckets<br>"
            "• Remote Linux (SSH/SFTP) &lt;-&gt; GCP Cloud Storage Buckets<br><br>"
            f"Saved profiles &amp; credentials folder:<br><code>{self.store.app_dir}</code>",
        )

    def closeEvent(self, event) -> None:
        self.transfer_worker.wait_for_idle(timeout_ms=2000)
        self.sftp_backend.close()
        self.gcp_backend.close()
        super().closeEvent(event)
