"""Editor for the highlight rules applied to log rows."""

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QColorDialog,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from magnalog.models.highlighting import HighlightRule
from magnalog.models.validation import validation_message


def _color_icon(color: str) -> QIcon:
    swatch = QPixmap(18, 18)
    swatch.fill(Qt.GlobalColor.transparent)
    painter = QPainter(swatch)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QColor("#91A1B4"))
    painter.setBrush(QColor(color))
    painter.drawRoundedRect(QRectF(0.5, 0.5, 17, 17), 4, 4)
    painter.end()
    icon = QIcon(swatch)
    icon.addPixmap(swatch, QIcon.Mode.Selected)
    return icon


class HighlightDialog(QDialog):
    def __init__(
        self, rules: tuple[HighlightRule, ...], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._rules = rules
        self.setObjectName("highlightDialog")
        if parent is not None:
            self.setPalette(parent.palette())
            self.setFont(parent.font())
        self.setWindowTitle("Reglas de resaltado")
        self.resize(650, 420)
        self.setMinimumSize(580, 365)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(16)
        header = QVBoxLayout()
        header.setSpacing(4)
        title = QLabel("Reglas de resaltado")
        title.setObjectName("panelTitle")
        hint = QLabel("La primera regla que coincide colorea toda la fila.")
        hint.setObjectName("dialogHint")
        hint.setWordWrap(True)
        header.addWidget(title)
        header.addWidget(hint)
        layout.addLayout(header)

        body = QHBoxLayout()
        body.setSpacing(16)
        body.addLayout(self._build_rule_list(), 6)
        body.addWidget(self._build_editor(), 5)
        layout.addLayout(body, 1)

        buttons = QDialogButtonBox()
        save = buttons.addButton("Guardar", QDialogButtonBox.ButtonRole.AcceptRole)
        if save is not None:
            save.setProperty("variant", "primary")
            save.setDefault(True)
        cancel = buttons.addButton("Cancelar", QDialogButtonBox.ButtonRole.RejectRole)
        if cancel is not None:
            cancel.setProperty("variant", "secondary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._list.currentRowChanged.connect(self._show_selected_rule)
        for rule in rules:
            self._append_rule(rule.keyword, rule.color)
        if rules:
            self._list.setCurrentRow(0)
        else:
            self._show_selected_rule(-1)

    def _build_rule_list(self) -> QVBoxLayout:
        layout = QVBoxLayout()
        layout.setSpacing(8)
        toolbar = QHBoxLayout()
        label = QLabel("Orden de aplicación")
        label.setObjectName("dialogSection")
        toolbar.addWidget(label, 1)
        add_button = QPushButton("Añadir regla")
        add_button.setObjectName("addHighlightRule")
        add_button.setProperty("variant", "secondary")
        add_button.setAutoDefault(False)
        add_button.clicked.connect(self._add_rule)
        toolbar.addWidget(add_button)
        layout.addLayout(toolbar)

        self._list = QListWidget()
        self._list.setAccessibleName("Orden de las reglas")
        self._list.setObjectName("highlightRules")
        self._empty = QFrame()
        self._empty.setObjectName("highlightEmpty")
        empty_layout = QVBoxLayout(self._empty)
        empty_layout.setContentsMargins(14, 12, 14, 12)
        empty_hint = QLabel("Añade una regla para resaltar filas.")
        empty_hint.setObjectName("dialogHint")
        empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_hint.setWordWrap(True)
        empty_layout.addWidget(empty_hint, 1)
        self._list_stack = QStackedWidget()
        self._list_stack.addWidget(self._list)
        self._list_stack.addWidget(self._empty)
        layout.addWidget(self._list_stack, 1)

        actions = QHBoxLayout()
        actions.setSpacing(6)
        self._remove_button = QPushButton("Eliminar")
        self._remove_button.setObjectName("removeHighlightRule")
        self._remove_button.clicked.connect(self._remove_rule)
        self._up_button = QPushButton("Subir")
        self._up_button.setObjectName("moveHighlightUp")
        self._up_button.clicked.connect(lambda: self._move_rule(-1))
        self._down_button = QPushButton("Bajar")
        self._down_button.setObjectName("moveHighlightDown")
        self._down_button.clicked.connect(lambda: self._move_rule(1))
        for button in (self._up_button, self._down_button, self._remove_button):
            button.setAutoDefault(False)
            button.setProperty("variant", "quiet")
        for button in (self._up_button, self._down_button):
            actions.addWidget(button)
        actions.addStretch()
        actions.addWidget(self._remove_button)
        layout.addLayout(actions)
        return layout

    def _build_editor(self) -> QFrame:
        editor = QFrame()
        editor.setObjectName("highlightEditor")
        layout = QVBoxLayout(editor)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)
        title = QLabel("Editar regla")
        title.setObjectName("dialogSection")
        layout.addWidget(title)
        layout.addSpacing(4)

        self._keyword = QLineEdit()
        self._keyword.setObjectName("highlightKeyword")
        self._keyword.textEdited.connect(self._edit_keyword)
        keyword_label = QLabel("Texto a buscar")
        keyword_label.setBuddy(self._keyword)
        layout.addWidget(keyword_label)
        layout.addWidget(self._keyword)

        layout.addSpacing(4)
        self._color_button = QPushButton("Elegir color…")
        self._color_button.setObjectName("highlightColor")
        self._color_button.setProperty("variant", "secondary")
        self._color_button.setAutoDefault(False)
        self._color_button.clicked.connect(self._choose_color)
        color_label = QLabel("Color de la fila")
        color_label.setBuddy(self._color_button)
        layout.addWidget(color_label)
        layout.addWidget(self._color_button)

        self._error = QLabel()
        self._error.setObjectName("dialogError")
        self._error.setTextFormat(Qt.TextFormat.PlainText)
        self._error.setWordWrap(True)
        self._error.hide()
        layout.addWidget(self._error)
        layout.addStretch()
        return editor

    @property
    def rules(self) -> tuple[HighlightRule, ...]:
        """Return the rules committed by accepting the dialog."""
        return self._rules

    def accept(self) -> None:
        rules = []
        for row in range(self._list.count()):
            item = self._list.item(row)
            if item is None:
                continue
            keyword, color = item.data(Qt.ItemDataRole.UserRole)
            try:
                rules.append(HighlightRule(keyword, color))
            except ValueError as error:
                self._list.setCurrentRow(row)
                self._keyword.setFocus()
                self._error.setText(validation_message(error))
                self._error.show()
                return
        self._rules = tuple(rules)
        super().accept()

    @staticmethod
    def _set_item(item: QListWidgetItem, keyword: str, color: str) -> None:
        item.setData(Qt.ItemDataRole.UserRole, (keyword, color))
        item.setText(keyword.strip() or "Nueva regla")
        item.setIcon(_color_icon(color))

    def _append_rule(self, keyword: str, color: str) -> None:
        item = QListWidgetItem()
        self._set_item(item, keyword, color)
        self._list.addItem(item)

    def _add_rule(self) -> None:
        self._append_rule("", "#FFD166")
        self._list.setCurrentRow(self._list.count() - 1)
        self._keyword.setFocus()

    def _remove_rule(self) -> None:
        self._list.takeItem(self._list.currentRow())
        self._show_selected_rule(self._list.currentRow())
        self._error.hide()

    def _move_rule(self, offset: int) -> None:
        row = self._list.currentRow()
        item = self._list.takeItem(row)
        if item is not None:
            self._list.insertItem(row + offset, item)
            self._list.setCurrentRow(row + offset)

    def _show_selected_rule(self, row: int) -> None:
        item = self._list.item(row)
        self._list_stack.setCurrentWidget(
            self._list if self._list.count() else self._empty
        )
        self._keyword.setEnabled(item is not None)
        self._color_button.setEnabled(item is not None)
        self._remove_button.setEnabled(item is not None)
        self._up_button.setEnabled(row > 0)
        self._down_button.setEnabled(0 <= row < self._list.count() - 1)

        if item is None:
            self._keyword.clear()
            self._keyword.setPlaceholderText("Añade una regla")
            self._color_button.setIcon(QIcon())
            self._color_button.setText("Elegir color…")
        else:
            keyword, color = item.data(Qt.ItemDataRole.UserRole)
            self._keyword.setPlaceholderText("Ej. ERROR")
            self._keyword.setText(keyword)
            self._show_color(color)

    def _edit_keyword(self, keyword: str) -> None:
        item = self._list.currentItem()
        if item is not None:
            _, color = item.data(Qt.ItemDataRole.UserRole)
            self._set_item(item, keyword, color)
            self._error.hide()

    def _choose_color(self) -> None:
        item = self._list.currentItem()
        if item is None:
            return
        keyword, current_color = item.data(Qt.ItemDataRole.UserRole)
        color = QColorDialog.getColor(
            QColor(current_color), self, "Elegir color de resaltado"
        )
        if color.isValid():
            chosen = color.name().upper()
            self._set_item(item, keyword, chosen)
            self._show_color(chosen)

    def _show_color(self, color: str) -> None:
        self._color_button.setIcon(_color_icon(color))
        self._color_button.setText(f"Elegir color… {color}")
