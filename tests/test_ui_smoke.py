"""Headless PyQt6 smoke tests for MainWindow and ConnectionDialog."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from bucket_bridge.credentials import CredentialStore
from bucket_bridge.ui.connection_dialog import ConnectionDialog
from bucket_bridge.ui.main_window import MainWindow


_QAPP: QApplication | None = None


def _ensure_qapp() -> QApplication:
    global _QAPP
    app = QApplication.instance()
    if app is None:
        _QAPP = QApplication([])
        return _QAPP
    return app  # type: ignore[return-value]


def test_main_window_and_connection_dialog_smoke(tmp_path: Path) -> None:
    app = _ensure_qapp()
    assert app is not None
    store = CredentialStore(app_dir=tmp_path / "BucketBridge")
    win = MainWindow(store=store)
    assert win.left_pane is not None
    assert win.right_pane is not None
    assert win.left_pane.table.rowCount() >= 0

    dlg = ConnectionDialog(store=store, parent=win)
    assert dlg.tabs.count() == 3
    dlg.close()
    win.close()
