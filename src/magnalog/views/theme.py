"""Dark presentation theme for the desktop workspace."""

from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import QColor, QPainter, QPaintEvent, QPalette, QPen, QPolygonF
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QStyle,
    QStyleOptionComboBox,
    QWidget,
)

_STYLESHEET = """
QMainWindow#magnaWindow, QDialog#highlightDialog, QDialog#logDetailDialog,
QDialog#timelineDialog, QDialog#profilesDialog {
    background-color: #0e141d;
}

QWidget#importPanel, QWidget#filterPanel, QWidget#resultsPanel {
    background-color: #172131;
    border: 1px solid #29374a;
    border-radius: 13px;
}
QWidget#sourceChip, QWidget#progressPanel {
    background-color: #131e2b;
    border: 1px solid #29374a;
    border-radius: 9px;
}
QFrame#panelDivider {
    background-color: #29374a;
    min-height: 1px;
    max-height: 1px;
    border: none;
}

QLabel#brandName {
    color: #f2f7fc;
    font-size: 28px;
    font-weight: 700;
}
QLabel#panelTitle {
    color: #eaf2fc;
    font-size: 15px;
    font-weight: 600;
}
QLabel#sourceFile {
    color: #bac8da;
    font-size: 13px;
    font-weight: 500;
}
QLabel#sourceCaption {
    color: #93a8c1;
    font-size: 11px;
    font-weight: 600;
}
QLabel#pageSummary, QLabel#dialogHint, QLabel#emptyDescription {
    color: #9badc4;
}
QLabel#pageSummary, QLabel#dialogSection {
    font-size: 13px;
}
QLabel#dialogSection {
    color: #b7c6d9;
    font-weight: 600;
}
QLabel#emptyTitle {
    color: #eaf2fc;
    font-size: 20px;
    font-weight: 600;
}
QLabel#dialogError {
    color: #ffacb1;
}
QDialog#highlightDialog QLabel#panelTitle {
    font-size: 20px;
}
QWidget#resultEmptyState {
    background-color: #111a27;
    border: 1px solid #29374a;
    border-radius: 8px;
}

QPushButton, QCheckBox#followFile {
    background-color: #202d3e;
    border: 1px solid #34465d;
    border-radius: 8px;
    color: #e5edf8;
    padding: 6px 12px;
    min-height: 18px;
    font-weight: 600;
}
QPushButton:hover, QCheckBox#followFile:hover {
    background-color: #2a3a50;
    border-color: #4c617a;
}
QPushButton:pressed, QCheckBox#followFile:pressed {
    background-color: #152334;
}
QPushButton:focus, QCheckBox#followFile:focus {
    border-color: #5ee5c2;
}
QPushButton[variant="primary"] {
    background-color: #5ee5c2;
    border-color: #5ee5c2;
    color: #092620;
}
QPushButton[variant="primary"]:hover {
    background-color: #83eed2;
    border-color: #83eed2;
}
QPushButton[variant="primary"]:pressed {
    background-color: #40c4a2;
    border-color: #40c4a2;
}
QPushButton[variant="primary"]:focus {
    border-color: #d0fff1;
}
QPushButton[variant="quiet"] {
    background-color: transparent;
    border-color: transparent;
    color: #adbed3;
}
QPushButton[variant="quiet"]:hover {
    background-color: #243348;
    color: #f1f6fc;
}
QPushButton[variant="quiet"]:focus {
    border-color: #5ee5c2;
}
QCheckBox#followFile {
    spacing: 7px;
}
QCheckBox#followFile:checked {
    background-color: #173830;
    border-color: #397b69;
    color: #82edd0;
}
QCheckBox#followFile:checked:focus {
    border-color: #5ee5c2;
}
QPushButton:disabled, QCheckBox#followFile:disabled {
    background-color: #182231;
    border-color: #293649;
    color: #8191a6;
}

QLineEdit, QComboBox {
    background-color: #111a27;
    border: 1px solid #34445a;
    border-radius: 7px;
    color: #eaf2fc;
    min-height: 18px;
    padding: 5px 9px;
    selection-background-color: #2d675d;
    selection-color: #f2fff9;
}
QComboBox {
    padding-right: 22px;
}
ThemedComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 24px;
    border: none;
    background: transparent;
}
QLineEdit:hover, QComboBox:hover {
    border-color: #50657e;
}
QLineEdit:focus, QComboBox:focus, QComboBox:on {
    border-color: #5ee5c2;
}
QLineEdit:disabled, QComboBox:disabled {
    background-color: #151e2c;
    border-color: #293649;
    color: #8191a6;
}
QComboBox QAbstractItemView {
    background-color: #1a2738;
    border: 1px solid #405470;
    color: #eaf2fc;
    selection-background-color: #244a45;
    selection-color: #effff9;
    outline: none;
}
QComboBox QAbstractItemView::item {
    min-height: 24px;
    padding: 3px 7px;
}

QTableView#logTable {
    background-color: #111a27;
    alternate-background-color: #152131;
    border: 1px solid #29374a;
    border-radius: 8px;
    gridline-color: #283747;
    outline: none;
    selection-background-color: #24483f;
    selection-color: #f0fff8;
}
QTableView#logTable:focus {
    border-color: #4b7f76;
}
QTableView#logTable::item {
    padding: 0 8px;
}
QHeaderView {
    background-color: #202c3c;
}
QHeaderView::section {
    background-color: #202c3c;
    border: none;
    border-bottom: 1px solid #314359;
    border-right: 1px solid #304055;
    color: #bccbde;
    font-size: 13px;
    font-weight: 600;
    min-height: 32px;
    padding: 0 8px;
}

QFrame#highlightEditor, QFrame#highlightEmpty, QListWidget#highlightRules,
QListWidget#profilesList {
    background-color: #131e2b;
    border: 1px solid #29374a;
    border-radius: 9px;
}
QListWidget#highlightRules, QListWidget#profilesList {
    color: #d9e4f2;
    outline: none;
    padding: 4px;
}
QListWidget#highlightRules:focus, QListWidget#profilesList:focus {
    border-color: #5ee5c2;
}
QListWidget#highlightRules::item, QListWidget#profilesList::item {
    border-radius: 5px;
    min-height: 27px;
    padding: 3px 6px;
}
QListWidget#highlightRules::item:selected, QListWidget#profilesList::item:selected {
    background-color: #234742;
    color: #edfff8;
}

QScrollArea#timelineChart, QTabWidget::pane {
    background-color: #111a27;
    border: 1px solid #29374a;
    border-radius: 8px;
}
QScrollArea#timelineChart QWidget#qt_scrollarea_viewport, QWidget#timelineCanvas {
    background-color: #111a27;
}
QWidget#timelineCanvas QLabel {
    color: #c4d3e5;
}
QTabBar::tab {
    background-color: #172131;
    border: 1px solid #29374a;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    color: #adbed3;
    margin-right: 4px;
    padding: 7px 12px;
}
QTabBar::tab:selected {
    background-color: #203246;
    border-bottom-color: #5ee5c2;
    color: #ecf8ff;
}
QDialog#logDetailDialog QPlainTextEdit {
    background-color: #111a27;
    border: none;
    color: #d9e4f2;
    padding: 6px;
}

QProgressBar {
    background-color: #273449;
    border: none;
    border-radius: 3px;
    min-height: 6px;
    max-height: 6px;
}
QProgressBar::chunk {
    background-color: #5ee5c2;
    border-radius: 3px;
}
QScrollBar:vertical, QScrollBar:horizontal {
    background: #111a27;
    border: none;
    margin: 0;
}
QScrollBar:vertical { width: 12px; }
QScrollBar:horizontal { height: 12px; }
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {
    background-color: #3c5068;
    border: 2px solid #111a27;
    border-radius: 5px;
}
QScrollBar::handle:vertical { min-height: 24px; }
QScrollBar::handle:horizontal { min-width: 24px; }
QScrollBar::handle:hover { background-color: #58708d; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: none; }

QStatusBar {
    background-color: #101924;
    border-top: 1px solid #253347;
    color: #9badc4;
    font-size: 12px;
    padding: 2px 14px;
}
QStatusBar::item { border: none; }
QToolTip {
    background-color: #223147;
    border: 1px solid #455c77;
    color: #eaf2fc;
    padding: 5px;
}
"""


class ThemedComboBox(QComboBox):
    def paintEvent(self, event: QPaintEvent | None) -> None:
        super().paintEvent(event)
        style = self.style()
        if style is None:
            return

        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        center = style.subControlRect(
            QStyle.ComplexControl.CC_ComboBox,
            option,
            QStyle.SubControl.SC_ComboBoxArrow,
            self,
        ).center()
        x, y = center.x(), center.y()
        chevron = QPolygonF(
            [QPointF(x - 3.5, y - 1.5), QPointF(x, y + 2), QPointF(x + 3.5, y - 1.5)]
        )

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor("#9badc4" if self.isEnabled() else "#677990"))
        pen.setWidthF(1.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawPolyline(chevron)
        painter.end()


def apply_theme(widget: QWidget) -> None:
    style = QApplication.style()
    if style is None or style.objectName() != "fusion":
        QApplication.setStyle("Fusion")
    QApplication.setAttribute(
        Qt.ApplicationAttribute.AA_UseStyleSheetPropagationInWidgetStyles, True
    )

    # Native indicators, combo arrows, and view delegates read colors from the palette.
    role = QPalette.ColorRole
    palette = widget.palette()
    colors = {
        role.Window: "#0e141d",
        role.WindowText: "#d9e4f2",
        role.Base: "#111a27",
        role.AlternateBase: "#152131",
        role.Text: "#d9e4f2",
        role.Button: "#202d3e",
        role.ButtonText: "#e5edf8",
        role.Highlight: "#2d675d",
        role.HighlightedText: "#f2fff9",
        role.PlaceholderText: "#8fa2ba",
        role.Link: "#83eed2",
        role.ToolTipBase: "#223147",
        role.ToolTipText: "#eaf2fc",
        role.Accent: "#5ee5c2",
    }
    for color_role, color in colors.items():
        palette.setColor(color_role, QColor(color))
    for color_role in (role.Text, role.WindowText, role.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, color_role, QColor("#8191a6"))
    widget.setPalette(palette)

    font = widget.font()
    font.setPixelSize(14)
    widget.setFont(font)
    widget.setStyleSheet(_STYLESHEET)
