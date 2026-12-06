"""Reusable WinSCP-style file browser pane widget."""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from bucket_bridge.backends.base import format_size
from bucket_bridge.models import FileEntry


class _SortableItem(QTableWidgetItem):
    """Table item supporting custom numeric/date sort keys via UserRole + 1."""

    def __lt__(self, other: QTableWidgetItem) -> bool:
        a = self.data(Qt.ItemDataRole.UserRole + 1)
        b = other.data(Qt.ItemDataRole.UserRole + 1)
        if a is not None and b is not None:
            return a < b
        return super().__lt__(other)


class FilePaneWidget(QWidget):
    """WinSCP-like directory pane used for both Left (Local/Linux) and Right (GCP) sides."""

    navigate_requested = pyqtSignal(str)
    up_requested = pyqtSignal()
    home_requested = pyqtSignal()
    refresh_requested = pyqtSignal()
    mkdir_requested = pyqtSignal(str)
    rename_requested = pyqtSignal(object, str)
    delete_requested = pyqtSignal(list)
    transfer_requested = pyqtSignal(list)
    root_selected = pyqtSignal(str)

    def __init__(self, side_title: str, transfer_btn_label: str, parent=None) -> None:
        super().__init__(parent)
        self._entries: list[FileEntry] = []
        self._visible_entries: list[FileEntry] = []
        self._current_path: str = ""
        self._transfer_btn_label = transfer_btn_label

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(4, 4, 4, 4)
        root_layout.setSpacing(4)

        # Header banner
        self.header_frame = QWidget()
        header_layout = QHBoxLayout(self.header_frame)
        header_layout.setContentsMargins(8, 5, 8, 5)
        self.badge_label = QLabel(side_title)
        self.badge_label.setStyleSheet("font-weight: 700;")
        self.endpoint_label = QLabel("Ready")
        self.endpoint_label.setStyleSheet("color: #475569;")
        header_layout.addWidget(self.badge_label)
        header_layout.addWidget(self.endpoint_label, 1)

        self.root_combo = QComboBox()
        self.root_combo.setMinimumWidth(140)
        self.root_combo.setVisible(False)
        self.root_combo.activated.connect(self._on_root_activated)
        header_layout.addWidget(self.root_combo)
        root_layout.addWidget(self.header_frame)

        # Path & Navigation bar
        nav_layout = QHBoxLayout()
        nav_layout.setSpacing(4)
        self.up_btn = QPushButton("Up")
        self.up_btn.setToolTip("Go to parent folder (Backspace)")
        self.up_btn.clicked.connect(self.up_requested.emit)

        self.home_btn = QPushButton("Home")
        self.home_btn.setToolTip("Go to home / root")
        self.home_btn.clicked.connect(self.home_requested.emit)

        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("Path or prefix...")
        self.path_edit.returnPressed.connect(
            lambda: self.navigate_requested.emit(self.path_edit.text().strip())
        )

        self.go_btn = QPushButton("Go")
        self.go_btn.clicked.connect(
            lambda: self.navigate_requested.emit(self.path_edit.text().strip())
        )

        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.refresh_requested.emit)

        self.mkdir_btn = QPushButton("New Folder")
        self.mkdir_btn.clicked.connect(self._prompt_mkdir)

        nav_layout.addWidget(self.up_btn)
        nav_layout.addWidget(self.home_btn)
        nav_layout.addWidget(self.path_edit, 1)
        nav_layout.addWidget(self.go_btn)
        nav_layout.addWidget(self.refresh_btn)
        nav_layout.addWidget(self.mkdir_btn)
        root_layout.addLayout(nav_layout)

        # Quick filter bar
        filter_layout = QHBoxLayout()
        filter_layout.setSpacing(4)
        filter_lbl = QLabel("Filter:")
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Type to filter current folder...")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self._apply_filter)
        filter_layout.addWidget(filter_lbl)
        filter_layout.addWidget(self.filter_edit, 1)
        root_layout.addLayout(filter_layout)

        # File listing table
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Name", "Size", "Type", "Modified"])
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setSortingEnabled(True)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        self.table.cellDoubleClicked.connect(self._on_double_click)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)

        root_layout.addWidget(self.table, 1)

        # Footer summary
        self.summary_label = QLabel("Not loaded")
        self.summary_label.setStyleSheet("color: #475569; padding: 2px 4px;")
        root_layout.addWidget(self.summary_label)

        # Keyboard shortcuts scoped to table
        QShortcut(QKeySequence(Qt.Key.Key_Backspace), self.table, activated=self.up_requested.emit)
        QShortcut(QKeySequence(Qt.Key.Key_F2), self.table, activated=self._prompt_rename)
        QShortcut(QKeySequence(Qt.Key.Key_Delete), self.table, activated=self._prompt_delete)

    def set_header(self, badge: str, endpoint: str, accent_bg: str = "#e2e8f0") -> None:
        self.badge_label.setText(badge)
        self.endpoint_label.setText(endpoint)
        self.header_frame.setStyleSheet(
            f"background-color: {accent_bg}; border-radius: 4px; border: 1px solid #cbd5e1;"
        )

    def set_roots(self, roots: list[str], active_root: str = "") -> None:
        self.root_combo.blockSignals(True)
        self.root_combo.clear()
        self.root_combo.addItems(roots)
        self.root_combo.setVisible(bool(roots))
        if active_root and active_root in roots:
            self.root_combo.setCurrentText(active_root)
        self.root_combo.blockSignals(False)

    def set_path(self, path: str) -> None:
        self._current_path = path
        self.path_edit.setText(path)

    def current_path(self) -> str:
        return self._current_path

    def set_entries(self, entries: list[FileEntry], current_path: str) -> None:
        self._entries = entries
        self.set_path(current_path)
        self._apply_filter()

    def clear_entries(self, message: str = "Not connected") -> None:
        self._entries = []
        self._visible_entries = []
        self.table.setRowCount(0)
        self.path_edit.clear()
        self._current_path = ""
        self.summary_label.setText(message)

    def selected_entries(self) -> list[FileEntry]:
        rows = sorted({idx.row() for idx in self.table.selectedIndexes()})
        result: list[FileEntry] = []
        for row in rows:
            item = self.table.item(row, 0)
            if item is None:
                continue
            entry: Optional[FileEntry] = item.data(Qt.ItemDataRole.UserRole)
            if entry and not entry.is_parent_link:
                result.append(entry)
        return result

    def _on_root_activated(self, idx: int) -> None:
        text = self.root_combo.itemText(idx)
        if text:
            self.root_selected.emit(text)

    def _apply_filter(self) -> None:
        needle = self.filter_edit.text().strip().lower()
        if not needle:
            self._visible_entries = list(self._entries)
        else:
            self._visible_entries = [
                e for e in self._entries if e.is_parent_link or needle in e.name.lower()
            ]
        self._populate_table()

    def _populate_table(self) -> None:
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(self._visible_entries))

        dir_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_DirIcon)
        file_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_FileIcon)
        up_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogToParent)

        folder_count = 0
        file_count = 0
        total_bytes = 0

        for row, entry in enumerate(self._visible_entries):
            sort_group = 0 if entry.is_parent_link else (1 if entry.is_dir else 2)
            name_item = _SortableItem(entry.name)
            name_item.setData(Qt.ItemDataRole.UserRole, entry)
            name_item.setData(
                Qt.ItemDataRole.UserRole + 1, (sort_group, entry.name.lower())
            )
            if entry.is_parent_link:
                name_item.setIcon(up_icon)
                name_item.setForeground(QColor("#475569"))
            elif entry.is_dir:
                name_item.setIcon(dir_icon)
                folder_count += 1
            else:
                name_item.setIcon(file_icon)
                file_count += 1
                total_bytes += entry.size

            size_text = "" if entry.is_dir else format_size(entry.size)
            size_item = _SortableItem(size_text)
            size_item.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            size_item.setData(
                Qt.ItemDataRole.UserRole + 1, (sort_group, -1 if entry.is_dir else entry.size)
            )

            type_item = _SortableItem(entry.item_type)
            type_item.setData(
                Qt.ItemDataRole.UserRole + 1, (sort_group, entry.item_type.lower())
            )

            mod_text = (
                entry.modified.strftime("%Y-%m-%d %H:%M:%S") if entry.modified else ""
            )
            mod_ts = entry.modified.timestamp() if entry.modified else 0.0
            mod_item = _SortableItem(mod_text)
            mod_item.setData(Qt.ItemDataRole.UserRole + 1, (sort_group, mod_ts))

            self.table.setItem(row, 0, name_item)
            self.table.setItem(row, 1, size_item)
            self.table.setItem(row, 2, type_item)
            self.table.setItem(row, 3, mod_item)

        self.table.setSortingEnabled(True)
        self.summary_label.setText(
            f"{folder_count} folder(s), {file_count} file(s) — {format_size(total_bytes)}"
        )

    def _on_double_click(self, row: int, _col: int) -> None:
        item = self.table.item(row, 0)
        if item is None:
            return
        entry: Optional[FileEntry] = item.data(Qt.ItemDataRole.UserRole)
        if entry is None:
            return
        if entry.is_dir or entry.is_parent_link:
            self.navigate_requested.emit(entry.full_path)
        else:
            self.transfer_requested.emit([entry])

    def _show_context_menu(self, pos) -> None:
        menu = QMenu(self)
        selected = self.selected_entries()

        if selected:
            transfer_act = QAction(self._transfer_btn_label, self)
            transfer_act.triggered.connect(lambda: self.transfer_requested.emit(selected))
            menu.addAction(transfer_act)

            if len(selected) == 1 and selected[0].is_dir:
                open_act = QAction("Open Folder", self)
                open_act.triggered.connect(
                    lambda: self.navigate_requested.emit(selected[0].full_path)
                )
                menu.addAction(open_act)

            menu.addSeparator()

            if len(selected) == 1:
                rename_act = QAction("Rename (F2)", self)
                rename_act.triggered.connect(self._prompt_rename)
                menu.addAction(rename_act)

            delete_act = QAction("Delete (Del)", self)
            delete_act.triggered.connect(self._prompt_delete)
            menu.addAction(delete_act)
            menu.addSeparator()

        mkdir_act = QAction("New Folder...", self)
        mkdir_act.triggered.connect(self._prompt_mkdir)
        menu.addAction(mkdir_act)

        refresh_act = QAction("Refresh", self)
        refresh_act.triggered.connect(self.refresh_requested.emit)
        menu.addAction(refresh_act)

        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _prompt_mkdir(self) -> None:
        name, ok = QInputDialog.getText(self, "New Folder", "Folder name:")
        if ok and name.strip():
            self.mkdir_requested.emit(name.strip())

    def _prompt_rename(self) -> None:
        selected = self.selected_entries()
        if len(selected) != 1:
            return
        entry = selected[0]
        new_name, ok = QInputDialog.getText(
            self, "Rename", "New name:", text=entry.name
        )
        if ok and new_name.strip() and new_name.strip() != entry.name:
            self.rename_requested.emit(entry, new_name.strip())

    def _prompt_delete(self) -> None:
        selected = self.selected_entries()
        if not selected:
            return
        names = ", ".join(e.name for e in selected[:5])
        if len(selected) > 5:
            names += f" (+{len(selected) - 5} more)"
        ans = QMessageBox.question(
            self,
            "Confirm Delete",
            f"Delete {len(selected)} selected item(s)?\n\n{names}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.delete_requested.emit(selected)
