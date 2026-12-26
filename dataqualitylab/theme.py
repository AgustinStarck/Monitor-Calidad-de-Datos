"""Shared visual system for the Qt desktop workspace."""

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QHeaderView

CANVAS = "#f2f4f7"
SURFACE = "#fcfdfe"
PANEL = "#e9edf4"
BORDER = "#ced6e2"
DIVIDER = "#dde3ec"
TEXT = "#202937"
MUTED = "#536174"
ACCENT = "#254fa7"
ACCENT_HOVER = "#204592"
ACCENT_PRESSED = "#1b3879"
HOVER = "#edf2fa"
SELECTION = "#e1eaff"
VALID = "#137455"
WARNING = "#94600e"
ERROR = "#bb414b"
MONO = "Consolas"
GAP = 8
CONTROL_RADIUS = 7
PANEL_RADIUS = 10

STYLE = f"""
QWidget {{ color: {TEXT}; font-family: "Segoe UI"; font-size: 13px; }}
QMainWindow, QDialog, QScrollArea, QWidget#workspace {{ background: {CANVAS}; }}
QMenuBar, QMenu, QComboBox QAbstractItemView {{ background: {SURFACE}; }}
QMenu {{ border: 1px solid {BORDER}; padding: 4px; }}
QMenu::item {{ padding: 5px 18px; border-radius: 4px; }}
QMenu::item:selected, QMenuBar::item:selected {{ background: {SELECTION}; }}
QFrame[panel="true"] {{
    background: {SURFACE}; border: 1px solid {DIVIDER}; border-radius: {PANEL_RADIUS}px;
}}
QFrame#sidebar {{ background: {PANEL}; border-right: 1px solid {DIVIDER}; }}
QScrollArea#sidebarScroll, QWidget#sidebarBody {{ background: {PANEL}; }}
QFrame#inspector {{ background: {SURFACE}; border: 1px solid {DIVIDER}; }}
QFrame#header {{ background: {SURFACE}; border-bottom: 1px solid {DIVIDER}; }}
QStatusBar {{ background: {PANEL}; border-top: 1px solid {DIVIDER}; }}
QStatusBar::item {{ border: 0; }}
QLabel[role="title"] {{ font-size: 18px; font-weight: bold; }}
QLabel[role="muted"] {{ color: {MUTED}; }}
QLabel[role="section"], QLabel[role="breadcrumb"] {{ font-weight: bold; }}
QLabel[tone="error"] {{ color: {ERROR}; }}
QLabel[role="data"], QLabel[role="kpi"], QStatusBar QLabel, QTableView,
QHeaderView::section, QListWidget[samples="true"], QPlainTextEdit, QSpinBox, QDoubleSpinBox {{ font-family: "{MONO}"; }}
QLabel[role="kpi"] {{ font-size: 21px; font-weight: bold; }}
QProgressBar {{ background: {PANEL}; border: 0; border-radius: 2px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 2px; }}
QProgressBar[tone="error"]::chunk {{ background: {ERROR}; }}
QProgressBar[tone="valid"]::chunk {{ background: {VALID}; }}
QProgressBar[tone="warning"]::chunk {{ background: {WARNING}; }}
QPushButton, QToolButton, QComboBox, QLineEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox {{
    background: {SURFACE}; border: 1px solid {BORDER};
    border-radius: {CONTROL_RADIUS}px; padding: 5px 8px;
}}
QToolButton[popupMode="2"] {{ padding-right: 20px; }}
QPushButton:hover, QToolButton:hover, QComboBox:hover, QTabBar::tab:hover {{ background: {HOVER}; }}
QPushButton:pressed, QToolButton:pressed, QPushButton:checked {{
    background: {SELECTION}; border-color: {ACCENT};
}}
QPushButton[primary="true"], QDialogButtonBox QPushButton:default {{
    background: {ACCENT}; color: {SURFACE}; border-color: {ACCENT}; font-weight: bold;
}}
QPushButton[primary="true"]:hover, QDialogButtonBox QPushButton:default:hover {{
    background: {ACCENT_HOVER};
}}
QPushButton[primary="true"]:pressed, QDialogButtonBox QPushButton:default:pressed {{
    background: {ACCENT_PRESSED};
}}
QPushButton:disabled, QToolButton:disabled, QComboBox:disabled,
QPushButton[primary="true"]:disabled, QDialogButtonBox QPushButton:default:disabled {{
    color: {MUTED}; background: {PANEL}; border-color: {DIVIDER};
}}
QPushButton:focus, QToolButton:focus, QComboBox:focus, QLineEdit:focus,
QPlainTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border-color: {ACCENT}; }}
QPushButton[navigation="true"] {{ text-align: left; border-color: transparent; background: transparent; }}
QPushButton[navigation="true"]:hover, QPushButton[navigation="true"]:checked {{
    background: {SELECTION}; color: {ACCENT};
}}
QPushButton[navigation="true"]:disabled {{ color: {MUTED}; background: transparent; }}
QPushButton[navigation="true"]:focus {{ border-color: {ACCENT}; }}
QTableView, QListWidget {{ background: {SURFACE}; alternate-background-color: {CANVAS};
    border: 1px solid {BORDER}; selection-background-color: {SELECTION};
    selection-color: {TEXT}; gridline-color: {DIVIDER}; }}
QTableView::item:hover {{ background: {PANEL}; }}
QTableView::item:selected {{ background: {SELECTION}; }}
QHeaderView::section {{ background: {PANEL}; color: {TEXT};
    padding: 4px 8px; border: 0; border-right: 1px solid {BORDER};
    border-bottom: 1px solid {BORDER}; }}
QTabWidget::pane {{ border: 1px solid {BORDER}; background: {SURFACE}; }}
QTabWidget#views::pane {{ border: 0; background: {CANVAS}; }}
QTabBar::tab {{ padding: 5px 10px; color: {MUTED}; }}
QTabBar::tab:selected {{ color: {ACCENT}; border-bottom: 2px solid {ACCENT}; }}
QToolTip {{ background: {SURFACE}; color: {TEXT}; border: 1px solid {BORDER}; }}
"""


class HealthHeader(QHeaderView):
    """Render cached, whole-dataset completeness without scanning table rows."""

    def __init__(self, parent):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.report = None
        self.setSectionsClickable(True)
        self.setDefaultSectionSize(155)
        self.setMinimumHeight(43)

    def paintSection(self, painter, rect, index):
        super().paintSection(painter, rect, index)
        report = self.report
        if report is None or not report.rows:
            return
        name = self.model().schema[index][0]
        if name not in report.column_missing:
            return
        width = max(0, rect.width() - 16)
        valid = round(width * (1 - report.column_missing[name] / report.rows))
        painter.fillRect(QRect(rect.x() + 8, rect.bottom() - 4, width, 2), QColor(ERROR))
        painter.fillRect(QRect(rect.x() + 8, rect.bottom() - 4, valid, 2), QColor(VALID))
