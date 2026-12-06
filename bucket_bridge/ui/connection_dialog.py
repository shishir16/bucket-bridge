"""WinSCP-style Connection & Credential Manager dialog."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from bucket_bridge.backends.gcp_backend import GcpBackend
from bucket_bridge.backends.sftp_backend import SftpBackend
from bucket_bridge.credentials import (
    CredentialStore,
    discover_appdata_gcp_credentials,
    get_gcloud_config_dir,
)
from bucket_bridge.models import (
    BridgeSession,
    GcpBucketProfile,
    GcpCredential,
    LeftPaneMode,
    LinuxCredential,
)


class _PasteGcpJsonDialog(QDialog):
    """Modal dialog for pasting raw GCP credential JSON into %APPDATA%."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Save GCP Credential JSON to %APPDATA%")
        self.resize(520, 380)
        layout = QVBoxLayout(self)

        form = QFormLayout()
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("e.g. prod-storage-sa")
        form.addRow("Credential Name:", self.name_edit)
        layout.addLayout(form)

        layout.addWidget(QLabel("Paste GCP Service Account or ADC JSON:"))
        self.json_edit = QPlainTextEdit()
        self.json_edit.setPlaceholderText('{\n  "type": "service_account",\n  "project_id": "...",\n  ...\n}')
        layout.addWidget(self.json_edit, 1)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("Save JSON")
        save_btn.setObjectName("primaryBtn")
        save_btn.clicked.connect(self.accept)
        btns.addWidget(cancel_btn)
        btns.addWidget(save_btn)
        layout.addLayout(btns)


class ConnectionDialog(QDialog):
    """Manage GCP JSON credentials, Linux SSH credentials, and Bridge sessions."""

    def __init__(self, store: CredentialStore, parent=None) -> None:
        super().__init__(parent)
        self.store = store
        self.selected_session: Optional[BridgeSession] = None

        self._editing_bucket_id: Optional[str] = None
        self._editing_linux_id: Optional[str] = None
        self._editing_session_id: Optional[str] = None

        self.setWindowTitle("Session & Credential Manager — Bucket Bridge")
        self.resize(880, 600)

        root = QVBoxLayout(self)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        self._build_sessions_tab()
        self._build_gcp_tab()
        self._build_linux_tab()

        footer = QHBoxLayout()
        appdata_hint = QLabel(
            f"Credentials stored in: {self.store.app_dir}  |  "
            f"gcloud dir: {get_gcloud_config_dir()}"
        )
        appdata_hint.setStyleSheet("color: #475569; font-size: 8.5pt;")
        footer.addWidget(appdata_hint, 1)

        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.reject)
        footer.addWidget(close_btn)
        root.addLayout(footer)

        self.refresh_all_lists()

    # ------------------------------------------------------------------
    # Tab 1: Bridge Sessions (Local <-> GCP or Linux SFTP <-> GCP)
    # ------------------------------------------------------------------
    def _build_sessions_tab(self) -> None:
        tab = QWidget()
        layout = QHBoxLayout(tab)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(splitter)

        # Saved sessions list
        left_panel = QWidget()
        left_layout = QVBoxLayout(left_panel)
        left_layout.addWidget(QLabel("Saved Bridge Sessions"))
        self.session_list = QListWidget()
        self.session_list.currentItemChanged.connect(self._on_session_selected)
        self.session_list.itemDoubleClicked.connect(lambda _item: self._connect_current_session())
        left_layout.addWidget(self.session_list, 1)

        list_btns = QHBoxLayout()
        new_sess_btn = QPushButton("New")
        new_sess_btn.clicked.connect(self._new_session_form)
        del_sess_btn = QPushButton("Delete")
        del_sess_btn.setObjectName("dangerBtn")
        del_sess_btn.clicked.connect(self._delete_selected_session)
        list_btns.addWidget(new_sess_btn)
        list_btns.addWidget(del_sess_btn)
        left_layout.addLayout(list_btns)
        splitter.addWidget(left_panel)

        # Session details form
        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)

        mode_group = QGroupBox("Bridge Session Configuration")
        form = QFormLayout(mode_group)

        self.session_name_edit = QLineEdit()
        self.session_name_edit.setPlaceholderText("e.g. Prod Linux -> Analytics Bucket")
        form.addRow("Session Name:", self.session_name_edit)

        mode_row = QHBoxLayout()
        self.mode_local_radio = QRadioButton("Local Machine <-> GCP Bucket")
        self.mode_linux_radio = QRadioButton("Remote Linux (SFTP) <-> GCP Bucket")
        self.mode_local_radio.setChecked(True)
        self.mode_local_radio.toggled.connect(self._update_session_mode_fields)
        mode_row.addWidget(self.mode_local_radio)
        mode_row.addWidget(self.mode_linux_radio)
        form.addRow("Transfer Mode:", mode_row)

        local_row = QHBoxLayout()
        self.session_local_path_edit = QLineEdit()
        self.session_local_path_edit.setPlaceholderText(str(Path.home()))
        browse_local_btn = QPushButton("Browse...")
        browse_local_btn.clicked.connect(self._browse_session_local_dir)
        local_row.addWidget(self.session_local_path_edit, 1)
        local_row.addWidget(browse_local_btn)
        self.session_local_row_widget = QWidget()
        self.session_local_row_widget.setLayout(local_row)
        form.addRow("Local Start Folder:", self.session_local_row_widget)

        linux_row = QHBoxLayout()
        self.session_linux_combo = QComboBox()
        manage_linux_btn = QPushButton("Configure Linux...")
        manage_linux_btn.clicked.connect(lambda: self.tabs.setCurrentIndex(2))
        linux_row.addWidget(self.session_linux_combo, 1)
        linux_row.addWidget(manage_linux_btn)
        self.session_linux_row_widget = QWidget()
        self.session_linux_row_widget.setLayout(linux_row)
        form.addRow("1. Linux Credential:", self.session_linux_row_widget)

        gcp_row = QHBoxLayout()
        self.session_gcp_combo = QComboBox()
        manage_gcp_btn = QPushButton("Configure GCP...")
        manage_gcp_btn.clicked.connect(lambda: self.tabs.setCurrentIndex(1))
        gcp_row.addWidget(self.session_gcp_combo, 1)
        gcp_row.addWidget(manage_gcp_btn)
        form.addRow("2. GCP Bucket Profile:", gcp_row)

        right_layout.addWidget(mode_group)

        info_box = QLabel(
            "Tip: In 'Remote Linux (SFTP) <-> GCP Bucket' mode, two saved credentials are used "
            "simultaneously (one Linux SSH profile for the left pane and one GCP Bucket profile "
            "for the right pane) so you can transfer files directly between them."
        )
        info_box.setWordWrap(True)
        info_box.setStyleSheet(
            "background-color: #eff6ff; border: 1px solid #bfdbfe; border-radius: 4px; "
            "padding: 8px; color: #1e3a8a;"
        )
        right_layout.addWidget(info_box)
        right_layout.addStretch(1)

        action_row = QHBoxLayout()
        save_sess_btn = QPushButton("Save Session")
        save_sess_btn.clicked.connect(self._save_session)
        connect_btn = QPushButton("Connect Now")
        connect_btn.setObjectName("primaryBtn")
        connect_btn.clicked.connect(self._connect_current_session)
        action_row.addStretch(1)
        action_row.addWidget(save_sess_btn)
        action_row.addWidget(connect_btn)
        right_layout.addLayout(action_row)

        splitter.addWidget(right_panel)
        splitter.setSizes([250, 580])
        self._update_session_mode_fields()
        self.tabs.addTab(tab, "Bridge Sessions")

    def _update_session_mode_fields(self) -> None:
        is_linux = self.mode_linux_radio.isChecked()
        self.session_linux_row_widget.setEnabled(is_linux)
        self.session_local_row_widget.setEnabled(not is_linux)

    def _browse_session_local_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, "Select Local Start Folder", self.session_local_path_edit.text() or str(Path.home())
        )
        if chosen:
            self.session_local_path_edit.setText(chosen)

    def _new_session_form(self) -> None:
        self._editing_session_id = None
        self.session_list.clearSelection()
        self.session_name_edit.clear()
        self.mode_local_radio.setChecked(True)
        self.session_local_path_edit.setText(str(Path.home()))

    def _on_session_selected(self, current: Optional[QListWidgetItem], _prev) -> None:
        if current is None:
            return
        sess_id = current.data(Qt.ItemDataRole.UserRole)
        sess = self.store.get_bridge_session(sess_id)
        if sess is None:
            return
        self._editing_session_id = sess.id
        self.session_name_edit.setText(sess.name)
        if sess.left_mode == LeftPaneMode.LINUX_SFTP.value:
            self.mode_linux_radio.setChecked(True)
        else:
            self.mode_local_radio.setChecked(True)
        self.session_local_path_edit.setText(sess.local_start_path)
        self._select_combo_by_data(self.session_linux_combo, sess.linux_credential_id)
        self._select_combo_by_data(self.session_gcp_combo, sess.gcp_bucket_profile_id)

    def _build_session_from_form(self) -> BridgeSession:
        left_mode = (
            LeftPaneMode.LINUX_SFTP.value
            if self.mode_linux_radio.isChecked()
            else LeftPaneMode.LOCAL.value
        )
        linux_id = self.session_linux_combo.currentData() or ""
        gcp_id = self.session_gcp_combo.currentData() or ""
        name = self.session_name_edit.text().strip()
        if not name:
            gcp_prof = self.store.get_gcp_bucket(gcp_id)
            gcp_label = gcp_prof.bucket_name if gcp_prof else "GCP"
            if left_mode == LeftPaneMode.LINUX_SFTP.value:
                linux_prof = self.store.get_linux_credential(linux_id)
                left_label = linux_prof.name if linux_prof else "Linux"
            else:
                left_label = "Local"
            name = f"{left_label} <-> {gcp_label}"

        sess = BridgeSession(
            name=name,
            left_mode=left_mode,
            local_start_path=self.session_local_path_edit.text().strip(),
            linux_credential_id=linux_id,
            gcp_bucket_profile_id=gcp_id,
        )
        if self._editing_session_id:
            sess.id = self._editing_session_id
        return sess

    def _save_session(self) -> None:
        sess = self._build_session_from_form()
        if not sess.gcp_bucket_profile_id:
            QMessageBox.warning(
                self, "Missing GCP Bucket", "Please select or create a GCP Bucket Profile first."
            )
            return
        if sess.left_mode == LeftPaneMode.LINUX_SFTP.value and not sess.linux_credential_id:
            QMessageBox.warning(
                self,
                "Missing Linux Credential",
                "Remote Linux <-> GCP mode requires a saved Linux SSH credential.",
            )
            return
        self.store.upsert_bridge_session(sess)
        self._editing_session_id = sess.id
        self.refresh_all_lists()
        self._select_list_by_data(self.session_list, sess.id)

    def _delete_selected_session(self) -> None:
        item = self.session_list.currentItem()
        if item is None:
            return
        sess_id = item.data(Qt.ItemDataRole.UserRole)
        self.store.delete_bridge_session(sess_id)
        self._new_session_form()
        self.refresh_all_lists()

    def _connect_current_session(self) -> None:
        sess = self._build_session_from_form()
        if not sess.gcp_bucket_profile_id:
            QMessageBox.warning(
                self,
                "GCP Bucket Required",
                "Select a GCP Bucket Profile (or create one in the 'GCP Credentials & Buckets' tab).",
            )
            return
        if sess.left_mode == LeftPaneMode.LINUX_SFTP.value and not sess.linux_credential_id:
            QMessageBox.warning(
                self,
                "Linux Credential Required",
                "Select a Linux SSH Credential (or create one in the 'Remote Linux (SSH/SFTP)' tab).",
            )
            return
        self.selected_session = sess
        self.accept()

    # ------------------------------------------------------------------
    # Tab 2: GCP JSON Credentials (%APPDATA%) & Bucket Connections
    # ------------------------------------------------------------------
    def _build_gcp_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        # Top: GCP JSON Credentials
        cred_group = QGroupBox("GCP JSON Credentials (from %APPDATA% or imported)")
        cred_layout = QVBoxLayout(cred_group)

        btn_row = QHBoxLayout()
        scan_btn = QPushButton("Scan %APPDATA% for GCP JSON")
        scan_btn.clicked.connect(self._scan_appdata_gcp)
        import_btn = QPushButton("Import JSON File...")
        import_btn.clicked.connect(self._import_gcp_json_file)
        paste_btn = QPushButton("Paste JSON...")
        paste_btn.clicked.connect(self._paste_gcp_json)
        del_cred_btn = QPushButton("Remove Selected")
        del_cred_btn.setObjectName("dangerBtn")
        del_cred_btn.clicked.connect(self._delete_gcp_credential)

        btn_row.addWidget(scan_btn)
        btn_row.addWidget(import_btn)
        btn_row.addWidget(paste_btn)
        btn_row.addStretch(1)
        btn_row.addWidget(del_cred_btn)
        cred_layout.addLayout(btn_row)

        self.gcp_cred_list = QListWidget()
        self.gcp_cred_list.setMaximumHeight(130)
        cred_layout.addWidget(self.gcp_cred_list)
        layout.addWidget(cred_group)

        # Bottom: Bucket profiles
        bucket_group = QGroupBox("Saved GCP Bucket Connections")
        bucket_outer = QHBoxLayout(bucket_group)

        left_col = QVBoxLayout()
        self.gcp_bucket_list = QListWidget()
        self.gcp_bucket_list.currentItemChanged.connect(self._on_bucket_selected)
        left_col.addWidget(self.gcp_bucket_list, 1)

        b_list_btns = QHBoxLayout()
        new_b_btn = QPushButton("New")
        new_b_btn.clicked.connect(self._new_bucket_form)
        del_b_btn = QPushButton("Delete")
        del_b_btn.setObjectName("dangerBtn")
        del_b_btn.clicked.connect(self._delete_bucket_profile)
        b_list_btns.addWidget(new_b_btn)
        b_list_btns.addWidget(del_b_btn)
        left_col.addLayout(b_list_btns)
        bucket_outer.addLayout(left_col, 1)

        right_col = QVBoxLayout()
        b_form = QFormLayout()

        self.bucket_profile_name_edit = QLineEdit()
        self.bucket_profile_name_edit.setPlaceholderText("e.g. Prod Data Lake")
        b_form.addRow("Connection Name:", self.bucket_profile_name_edit)

        self.bucket_cred_combo = QComboBox()
        b_form.addRow("GCP JSON Credential:", self.bucket_cred_combo)

        bucket_name_row = QHBoxLayout()
        self.bucket_name_combo = QComboBox()
        self.bucket_name_combo.setEditable(True)
        self.bucket_name_combo.lineEdit().setPlaceholderText("my-gcs-bucket")
        fetch_buckets_btn = QPushButton("Fetch Buckets")
        fetch_buckets_btn.clicked.connect(self._fetch_gcp_buckets)
        bucket_name_row.addWidget(self.bucket_name_combo, 1)
        bucket_name_row.addWidget(fetch_buckets_btn)
        b_form.addRow("Bucket Name:", bucket_name_row)

        self.bucket_prefix_edit = QLineEdit()
        self.bucket_prefix_edit.setPlaceholderText("Optional subfolder prefix, e.g. backups/")
        b_form.addRow("Default Prefix:", self.bucket_prefix_edit)

        self.bucket_project_edit = QLineEdit()
        self.bucket_project_edit.setPlaceholderText("Optional project ID override")
        b_form.addRow("Project ID:", self.bucket_project_edit)

        right_col.addLayout(b_form)
        right_col.addStretch(1)

        b_actions = QHBoxLayout()
        b_actions.addStretch(1)
        test_b_btn = QPushButton("Test Bucket Connection")
        test_b_btn.clicked.connect(self._test_bucket_connection)
        save_b_btn = QPushButton("Save Bucket Profile")
        save_b_btn.setObjectName("primaryBtn")
        save_b_btn.clicked.connect(self._save_bucket_profile)
        b_actions.addWidget(test_b_btn)
        b_actions.addWidget(save_b_btn)
        right_col.addLayout(b_actions)
        bucket_outer.addLayout(right_col, 2)

        layout.addWidget(bucket_group, 1)
        self.tabs.addTab(tab, "GCP Credentials & Buckets")

    def _scan_appdata_gcp(self) -> None:
        discovered = discover_appdata_gcp_credentials()
        if not discovered:
            QMessageBox.information(
                self,
                "Scan %APPDATA%",
                f"No GCP JSON credentials found under:\n{get_gcloud_config_dir()}\n"
                f"or {self.store.gcp_creds_dir}",
            )
            return

        existing_paths = {str(Path(c.json_path).resolve()) for c in self.store.gcp_credentials}
        added = 0
        for item in discovered:
            if item["json_path"] in existing_paths:
                continue
            self.store.import_gcp_json(
                item["json_path"],
                name=item["suggested_name"],
                copy_to_appdata=False,
            )
            added += 1

        self.refresh_all_lists()
        QMessageBox.information(
            self,
            "Scan Complete",
            f"Found {len(discovered)} GCP JSON file(s) in %APPDATA%.\nAdded {added} new credential(s).",
        )

    def _import_gcp_json_file(self) -> None:
        start_dir = str(get_gcloud_config_dir()) if get_gcloud_config_dir().is_dir() else str(Path.home())
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select GCP Credential JSON File",
            start_dir,
            "JSON Files (*.json);;All Files (*)",
        )
        if not file_path:
            return

        name, ok = QInputDialog.getText(
            self,
            "Credential Name",
            "Save credential as:",
            text=Path(file_path).stem,
        )
        if not ok:
            return

        copy_ans = QMessageBox.question(
            self,
            "Store in %APPDATA%",
            f"Copy JSON file into {self.store.gcp_creds_dir}?\n"
            "(Choose No to reference the original file path directly.)",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        try:
            self.store.import_gcp_json(
                file_path,
                name=name.strip(),
                copy_to_appdata=(copy_ans == QMessageBox.StandardButton.Yes),
            )
            self.refresh_all_lists()
        except Exception as exc:
            QMessageBox.critical(self, "Invalid GCP Credential", str(exc))

    def _paste_gcp_json(self) -> None:
        dlg = _PasteGcpJsonDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        name = dlg.name_edit.text().strip() or "gcp_service_account"
        try:
            self.store.save_gcp_json_text(dlg.json_edit.toPlainText(), name=name)
            self.refresh_all_lists()
        except Exception as exc:
            QMessageBox.critical(self, "Invalid GCP JSON", str(exc))

    def _delete_gcp_credential(self) -> None:
        item = self.gcp_cred_list.currentItem()
        if item is None:
            return
        cred_id = item.data(Qt.ItemDataRole.UserRole)
        self.store.delete_gcp_credential(cred_id)
        self.refresh_all_lists()

    def _new_bucket_form(self) -> None:
        self._editing_bucket_id = None
        self.gcp_bucket_list.clearSelection()
        self.bucket_profile_name_edit.clear()
        self.bucket_name_combo.setCurrentText("")
        self.bucket_prefix_edit.clear()
        self.bucket_project_edit.clear()

    def _on_bucket_selected(self, current: Optional[QListWidgetItem], _prev) -> None:
        if current is None:
            return
        prof = self.store.get_gcp_bucket(current.data(Qt.ItemDataRole.UserRole))
        if prof is None:
            return
        self._editing_bucket_id = prof.id
        self.bucket_profile_name_edit.setText(prof.name)
        self._select_combo_by_data(self.bucket_cred_combo, prof.credential_id)
        self.bucket_name_combo.setCurrentText(prof.bucket_name)
        self.bucket_prefix_edit.setText(prof.default_prefix)
        self.bucket_project_edit.setText(prof.project_id)

    def _build_bucket_from_form(self) -> GcpBucketProfile:
        cred_id = self.bucket_cred_combo.currentData() or ""
        bucket_name = self.bucket_name_combo.currentText().strip().removeprefix("gs://").strip("/")
        name = self.bucket_profile_name_edit.text().strip() or bucket_name
        prof = GcpBucketProfile(
            name=name,
            credential_id=cred_id,
            bucket_name=bucket_name,
            default_prefix=self.bucket_prefix_edit.text().strip(),
            project_id=self.bucket_project_edit.text().strip(),
        )
        if self._editing_bucket_id:
            prof.id = self._editing_bucket_id
        return prof

    def _fetch_gcp_buckets(self) -> None:
        cred_id = self.bucket_cred_combo.currentData() or ""
        cred = self.store.get_gcp_credential(cred_id)
        if cred is None:
            QMessageBox.warning(self, "No Credential", "Select or add a GCP JSON credential first.")
            return
        backend = GcpBackend()
        try:
            backend.connect(cred, project_id=self.bucket_project_edit.text().strip())
            buckets = backend.list_buckets()
            current = self.bucket_name_combo.currentText()
            self.bucket_name_combo.clear()
            self.bucket_name_combo.addItems(buckets)
            if current:
                self.bucket_name_combo.setCurrentText(current)
            QMessageBox.information(self, "Buckets Loaded", f"Found {len(buckets)} accessible bucket(s).")
        except Exception as exc:
            QMessageBox.critical(self, "Failed to Fetch Buckets", str(exc))
        finally:
            backend.close()

    def _test_bucket_connection(self) -> None:
        prof = self._build_bucket_from_form()
        cred = self.store.get_gcp_credential(prof.credential_id)
        if cred is None:
            QMessageBox.warning(self, "Missing Credential", "Please choose a GCP JSON credential.")
            return
        if not prof.bucket_name:
            QMessageBox.warning(self, "Missing Bucket", "Please enter a bucket name.")
            return
        backend = GcpBackend()
        try:
            backend.connect_profile(cred, prof)
            QMessageBox.information(
                self,
                "Connection Successful",
                f"Connected to gs://{backend.bucket_name} (Project: {backend.project_id or 'default'}).",
            )
        except Exception as exc:
            QMessageBox.critical(self, "GCP Connection Failed", str(exc))
        finally:
            backend.close()

    def _save_bucket_profile(self) -> None:
        prof = self._build_bucket_from_form()
        if not prof.credential_id:
            QMessageBox.warning(self, "Missing Credential", "Select a GCP JSON credential first.")
            return
        if not prof.bucket_name:
            QMessageBox.warning(self, "Missing Bucket Name", "Enter a GCP bucket name.")
            return
        self.store.upsert_gcp_bucket(prof)
        self._editing_bucket_id = prof.id
        self.refresh_all_lists()
        self._select_list_by_data(self.gcp_bucket_list, prof.id)

    def _delete_bucket_profile(self) -> None:
        item = self.gcp_bucket_list.currentItem()
        if item is None:
            return
        self.store.delete_gcp_bucket(item.data(Qt.ItemDataRole.UserRole))
        self._new_bucket_form()
        self.refresh_all_lists()

    # ------------------------------------------------------------------
    # Tab 3: Remote Linux SSH / SFTP Credentials
    # ------------------------------------------------------------------
    def _build_linux_tab(self) -> None:
        tab = QWidget()
        layout = QHBoxLayout(tab)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(splitter)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.addWidget(QLabel("Saved Remote Linux Credentials"))
        self.linux_list = QListWidget()
        self.linux_list.currentItemChanged.connect(self._on_linux_selected)
        left_layout.addWidget(self.linux_list, 1)

        l_btns = QHBoxLayout()
        new_l_btn = QPushButton("New")
        new_l_btn.clicked.connect(self._new_linux_form)
        del_l_btn = QPushButton("Delete")
        del_l_btn.setObjectName("dangerBtn")
        del_l_btn.clicked.connect(self._delete_linux_credential)
        l_btns.addWidget(new_l_btn)
        l_btns.addWidget(del_l_btn)
        left_layout.addLayout(l_btns)
        splitter.addWidget(left)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        group = QGroupBox("SSH / SFTP Host Details")
        form = QFormLayout(group)

        self.linux_name_edit = QLineEdit()
        self.linux_name_edit.setPlaceholderText("e.g. ubuntu-etl-node")
        form.addRow("Profile Name:", self.linux_name_edit)

        host_row = QHBoxLayout()
        self.linux_host_edit = QLineEdit()
        self.linux_host_edit.setPlaceholderText("192.168.1.50 or host.example.com")
        self.linux_port_spin = QSpinBox()
        self.linux_port_spin.setRange(1, 65535)
        self.linux_port_spin.setValue(22)
        host_row.addWidget(self.linux_host_edit, 1)
        host_row.addWidget(QLabel("Port:"))
        host_row.addWidget(self.linux_port_spin)
        form.addRow("Host / IP:", host_row)

        self.linux_user_edit = QLineEdit()
        self.linux_user_edit.setPlaceholderText("ubuntu")
        form.addRow("Username:", self.linux_user_edit)

        auth_row = QHBoxLayout()
        self.linux_auth_pwd_radio = QRadioButton("Password")
        self.linux_auth_key_radio = QRadioButton("Private Key File")
        self.linux_auth_pwd_radio.setChecked(True)
        self.linux_auth_pwd_radio.toggled.connect(self._update_linux_auth_fields)
        auth_row.addWidget(self.linux_auth_pwd_radio)
        auth_row.addWidget(self.linux_auth_key_radio)
        form.addRow("Auth Method:", auth_row)

        pwd_row = QHBoxLayout()
        self.linux_pwd_edit = QLineEdit()
        self.linux_pwd_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.linux_show_pwd_cb = QCheckBox("Show")
        self.linux_show_pwd_cb.toggled.connect(
            lambda checked: self.linux_pwd_edit.setEchoMode(
                QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
            )
        )
        pwd_row.addWidget(self.linux_pwd_edit, 1)
        pwd_row.addWidget(self.linux_show_pwd_cb)
        self.linux_pwd_widget = QWidget()
        self.linux_pwd_widget.setLayout(pwd_row)
        form.addRow("Password:", self.linux_pwd_widget)

        key_row = QHBoxLayout()
        self.linux_key_edit = QLineEdit()
        self.linux_key_edit.setPlaceholderText("C:\\Users\\...\\.ssh\\id_ed25519")
        browse_key_btn = QPushButton("Browse...")
        browse_key_btn.clicked.connect(self._browse_ssh_key)
        key_row.addWidget(self.linux_key_edit, 1)
        key_row.addWidget(browse_key_btn)
        self.linux_key_widget = QWidget()
        self.linux_key_widget.setLayout(key_row)
        form.addRow("Private Key:", self.linux_key_widget)

        self.linux_passphrase_edit = QLineEdit()
        self.linux_passphrase_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.linux_passphrase_edit.setPlaceholderText("Optional key passphrase")
        form.addRow("Key Passphrase:", self.linux_passphrase_edit)

        self.linux_default_dir_edit = QLineEdit("/")
        form.addRow("Default Remote Path:", self.linux_default_dir_edit)

        right_layout.addWidget(group)

        note = QLabel(
            "Passwords and private key passphrases are protected with Windows DPAPI in %APPDATA%."
        )
        note.setStyleSheet("color: #475569; font-size: 8.5pt;")
        right_layout.addWidget(note)
        right_layout.addStretch(1)

        l_actions = QHBoxLayout()
        l_actions.addStretch(1)
        test_l_btn = QPushButton("Test SSH Connection")
        test_l_btn.clicked.connect(self._test_linux_connection)
        save_l_btn = QPushButton("Save Linux Credential")
        save_l_btn.setObjectName("primaryBtn")
        save_l_btn.clicked.connect(self._save_linux_credential)
        l_actions.addWidget(test_l_btn)
        l_actions.addWidget(save_l_btn)
        right_layout.addLayout(l_actions)

        splitter.addWidget(right)
        splitter.setSizes([250, 580])
        self._update_linux_auth_fields()
        self.tabs.addTab(tab, "Remote Linux (SSH / SFTP)")

    def _update_linux_auth_fields(self) -> None:
        is_key = self.linux_auth_key_radio.isChecked()
        self.linux_pwd_widget.setEnabled(not is_key)
        self.linux_key_widget.setEnabled(is_key)
        self.linux_passphrase_edit.setEnabled(is_key)

    def _browse_ssh_key(self) -> None:
        ssh_dir = Path.home() / ".ssh"
        start = str(ssh_dir) if ssh_dir.is_dir() else str(Path.home())
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Select SSH Private Key", start, "All Files (*)"
        )
        if file_path:
            self.linux_key_edit.setText(file_path)

    def _new_linux_form(self) -> None:
        self._editing_linux_id = None
        self.linux_list.clearSelection()
        self.linux_name_edit.clear()
        self.linux_host_edit.clear()
        self.linux_port_spin.setValue(22)
        self.linux_user_edit.clear()
        self.linux_auth_pwd_radio.setChecked(True)
        self.linux_pwd_edit.clear()
        self.linux_key_edit.clear()
        self.linux_passphrase_edit.clear()
        self.linux_default_dir_edit.setText("/")

    def _on_linux_selected(self, current: Optional[QListWidgetItem], _prev) -> None:
        if current is None:
            return
        cred = self.store.get_linux_credential(current.data(Qt.ItemDataRole.UserRole))
        if cred is None:
            return
        self._editing_linux_id = cred.id
        self.linux_name_edit.setText(cred.name)
        self.linux_host_edit.setText(cred.host)
        self.linux_port_spin.setValue(cred.port)
        self.linux_user_edit.setText(cred.username)
        if cred.auth_method == "key":
            self.linux_auth_key_radio.setChecked(True)
        else:
            self.linux_auth_pwd_radio.setChecked(True)
        self.linux_pwd_edit.setText(cred.password)
        self.linux_key_edit.setText(cred.key_path)
        self.linux_passphrase_edit.setText(cred.passphrase)
        self.linux_default_dir_edit.setText(cred.default_path or "/")

    def _build_linux_from_form(self) -> LinuxCredential:
        host = self.linux_host_edit.text().strip()
        user = self.linux_user_edit.text().strip()
        name = self.linux_name_edit.text().strip() or (f"{user}@{host}" if host else "")
        cred = LinuxCredential(
            name=name,
            host=host,
            port=self.linux_port_spin.value(),
            username=user,
            auth_method="key" if self.linux_auth_key_radio.isChecked() else "password",
            password=self.linux_pwd_edit.text(),
            key_path=self.linux_key_edit.text().strip(),
            passphrase=self.linux_passphrase_edit.text(),
            default_path=self.linux_default_dir_edit.text().strip() or "/",
        )
        if self._editing_linux_id:
            cred.id = self._editing_linux_id
        return cred

    def _test_linux_connection(self) -> None:
        cred = self._build_linux_from_form()
        if not cred.host or not cred.username:
            QMessageBox.warning(self, "Missing Details", "Host and Username are required.")
            return
        backend = SftpBackend()
        try:
            backend.connect(cred, timeout=10.0)
            QMessageBox.information(
                self,
                "SSH Connection Successful",
                f"Connected to {cred.username}@{cred.host}:{cred.port}\nRoot: {backend.current_root()}",
            )
        except Exception as exc:
            QMessageBox.critical(self, "SSH Connection Failed", str(exc))
        finally:
            backend.close()

    def _save_linux_credential(self) -> None:
        cred = self._build_linux_from_form()
        if not cred.host or not cred.username:
            QMessageBox.warning(self, "Missing Details", "Host and Username are required.")
            return
        self.store.upsert_linux_credential(cred)
        self._editing_linux_id = cred.id
        self.refresh_all_lists()
        self._select_list_by_data(self.linux_list, cred.id)

    def _delete_linux_credential(self) -> None:
        item = self.linux_list.currentItem()
        if item is None:
            return
        self.store.delete_linux_credential(item.data(Qt.ItemDataRole.UserRole))
        self._new_linux_form()
        self.refresh_all_lists()

    # ------------------------------------------------------------------
    # Shared list & combo refresh helpers
    # ------------------------------------------------------------------
    def refresh_all_lists(self) -> None:
        # GCP credentials
        self.gcp_cred_list.clear()
        self.bucket_cred_combo.clear()
        for cred in self.store.gcp_credentials:
            label = f"{cred.name}  [{cred.cred_type}]  {cred.project_id or ''}"
            item = QListWidgetItem(label)
            item.setToolTip(cred.json_path)
            item.setData(Qt.ItemDataRole.UserRole, cred.id)
            self.gcp_cred_list.addItem(item)
            self.bucket_cred_combo.addItem(cred.name, cred.id)

        # GCP buckets
        self.gcp_bucket_list.clear()
        self.session_gcp_combo.clear()
        for prof in self.store.gcp_buckets:
            cred = self.store.get_gcp_credential(prof.credential_id)
            cred_lbl = cred.name if cred else "missing cred"
            item = QListWidgetItem(f"{prof.name} (gs://{prof.bucket_name}) [{cred_lbl}]")
            item.setData(Qt.ItemDataRole.UserRole, prof.id)
            self.gcp_bucket_list.addItem(item)
            self.session_gcp_combo.addItem(
                f"{prof.name} (gs://{prof.bucket_name})", prof.id
            )

        # Linux credentials
        self.linux_list.clear()
        self.session_linux_combo.clear()
        for lcred in self.store.linux_credentials:
            item = QListWidgetItem(f"{lcred.name} ({lcred.username}@{lcred.host}:{lcred.port})")
            item.setData(Qt.ItemDataRole.UserRole, lcred.id)
            self.linux_list.addItem(item)
            self.session_linux_combo.addItem(
                f"{lcred.name} ({lcred.username}@{lcred.host})", lcred.id
            )

        # Bridge sessions
        self.session_list.clear()
        for sess in self.store.bridge_sessions:
            mode_tag = "Linux<->GCP" if sess.left_mode == LeftPaneMode.LINUX_SFTP.value else "Local<->GCP"
            item = QListWidgetItem(f"[{mode_tag}] {sess.name}")
            item.setData(Qt.ItemDataRole.UserRole, sess.id)
            self.session_list.addItem(item)

    @staticmethod
    def _select_combo_by_data(combo: QComboBox, value: str) -> None:
        for i in range(combo.count()):
            if combo.itemData(i) == value:
                combo.setCurrentIndex(i)
                return

    @staticmethod
    def _select_list_by_data(widget: QListWidget, value: str) -> None:
        for i in range(widget.count()):
            item = widget.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == value:
                widget.setCurrentItem(item)
                return
