"""Application entry point for Bucket Bridge."""

from __future__ import annotations

import sys

from PyQt6.QtWidgets import QApplication

from bucket_bridge import __app_name__
from bucket_bridge.ui.main_window import MainWindow
from bucket_bridge.ui.theme import APP_STYLESHEET, build_app_icon


def main() -> int:
    """Launch the Bucket Bridge PyQt6 GUI."""
    app = QApplication(sys.argv)
    app.setApplicationName(__app_name__)
    app.setStyle("Fusion")
    app.setStyleSheet(APP_STYLESHEET)
    app.setWindowIcon(build_app_icon())

    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
