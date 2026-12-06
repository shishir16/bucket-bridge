"""Visual theme, stylesheet, and generated application icon for Bucket Bridge."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPen, QPixmap

APP_STYLESHEET = """
QMainWindow, QDialog {
    background-color: #f4f6f9;
    color: #1e293b;
    font-family: "Segoe UI", Arial, sans-serif;
    font-size: 9.5pt;
}

QToolBar {
    background-color: #ffffff;
    border-bottom: 1px solid #cbd5e1;
    spacing: 6px;
    padding: 4px 8px;
}

QPushButton {
    background-color: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 4px;
    padding: 5px 10px;
    color: #1e293b;
}

QPushButton:hover {
    background-color: #f1f5f9;
    border-color: #94a3b8;
}

QPushButton:pressed {
    background-color: #e2e8f0;
}

QPushButton#primaryBtn {
    background-color: #2563eb;
    border-color: #1d4ed8;
    color: #ffffff;
    font-weight: 600;
}

QPushButton#primaryBtn:hover {
    background-color: #1d4ed8;
}

QPushButton#dangerBtn {
    background-color: #fef2f2;
    border-color: #fca5a5;
    color: #b91c1c;
}

QPushButton#dangerBtn:hover {
    background-color: #fee2e2;
}

QLineEdit, QComboBox, QSpinBox, QPlainTextEdit {
    background-color: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 4px;
    padding: 4px 6px;
    color: #0f172a;
}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
    border-color: #2563eb;
}

QTableWidget {
    background-color: #ffffff;
    alternate-background-color: #f8fafc;
    border: 1px solid #cbd5e1;
    gridline-color: #e2e8f0;
    selection-background-color: #dbeafe;
    selection-color: #0f172a;
}

QHeaderView::section {
    background-color: #f1f5f9;
    color: #334155;
    border: none;
    border-right: 1px solid #cbd5e1;
    border-bottom: 1px solid #cbd5e1;
    padding: 5px 8px;
    font-weight: 600;
}

QTabWidget::pane {
    border: 1px solid #cbd5e1;
    background-color: #ffffff;
}

QTabBar::tab {
    background-color: #e2e8f0;
    color: #334155;
    padding: 6px 14px;
    border: 1px solid #cbd5e1;
    border-bottom: none;
    border-top-left-radius: 4px;
    border-top-right-radius: 4px;
    margin-right: 2px;
}

QTabBar::tab:selected {
    background-color: #ffffff;
    color: #0f172a;
    font-weight: 600;
}

QGroupBox {
    font-weight: 600;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    margin-top: 8px;
    padding-top: 10px;
    background-color: #ffffff;
}

QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
}

QStatusBar {
    background-color: #ffffff;
    border-top: 1px solid #cbd5e1;
}
"""


def build_app_icon() -> QIcon:
    """Create a crisp dual-pane bridge application icon in memory."""
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    grad = QLinearGradient(0, 0, 64, 64)
    grad.setColorAt(0.0, QColor("#1d4ed8"))
    grad.setColorAt(1.0, QColor("#0284c7"))
    painter.setBrush(grad)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(2, 2, 60, 60, 12, 12)

    # Left & Right panes
    painter.setBrush(QColor(255, 255, 255, 235))
    painter.drawRoundedRect(9, 14, 20, 36, 3, 3)
    painter.drawRoundedRect(35, 14, 20, 36, 3, 3)

    # Bridge arrows
    painter.setPen(QPen(QColor("#2563eb"), 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawLine(14, 26, 50, 26)
    painter.drawLine(45, 22, 50, 26)
    painter.drawLine(45, 30, 50, 26)

    painter.setPen(QPen(QColor("#0284c7"), 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawLine(50, 38, 14, 38)
    painter.drawLine(19, 34, 14, 38)
    painter.drawLine(19, 42, 14, 38)

    painter.setPen(QColor("#1e293b"))
    painter.setFont(QFont("Segoe UI", 6, QFont.Weight.Bold))
    painter.end()
    return QIcon(pixmap)
