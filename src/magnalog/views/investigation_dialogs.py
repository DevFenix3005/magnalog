"""Editors and lists for investigating imported events."""

from collections.abc import Callable
from html import escape
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPalette
from PyQt6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from magnalog.models.investigation import (
    Bookmark,
    ExceptionGroup,
    FilterCondition,
    FilterGroup,
    SavedSearch,
)
from magnalog.models.validation import validation_message
from magnalog.viewmodels.log_viewmodel import LogViewModel

from .analysis_dialogs import _dialog_close_buttons, _plain_label
from .theme import ThemedComboBox, apply_theme


class _ConditionEditor(QWidget):
    def __init__(
        self,
        fields: tuple[str, ...],
        remove: Callable[["_ConditionEditor"], None],
        condition: FilterCondition | None,
    ) -> None:
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._field = ThemedComboBox()
        self._field.setObjectName("advancedConditionField")
        self._field.setAccessibleName("Campo de la condición")
        self._field.addItem("Texto original", None)
        for field in fields:
            self._field.addItem(field or "(Nombre vacío)", field)
        self._field.setMinimumContentsLength(12)
        self._field.setSizeAdjustPolicy(
            ThemedComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._operator = ThemedComboBox()
        self._operator.setObjectName("advancedConditionOperator")
        self._operator.setAccessibleName("Comparación de la condición")
        self._operator.addItem("Contiene", "contains")
        self._operator.addItem("Es igual a", "equals")
        self._operator.addItem("No contiene", "not_contains")
        self._value = QLineEdit()
        self._value.setObjectName("advancedConditionValue")
        self._value.setPlaceholderText("Valor")
        self._value.setAccessibleName("Valor de la condición")
        if condition is not None:
            selected_field = condition.field
            if selected_field is not None and selected_field not in fields:
                self._field.addItem(selected_field or "(Nombre vacío)", selected_field)
            self._field.setCurrentIndex(max(0, self._field.findData(selected_field)))
            self._operator.setCurrentIndex(self._operator.findData(condition.operator))
            self._value.setText(condition.value)

        delete = QPushButton("Quitar")
        delete.setAccessibleName("Quitar condición")
        delete.setProperty("variant", "quiet")
        delete.clicked.connect(lambda: remove(self))
        layout.addWidget(self._field, stretch=1)
        layout.addWidget(self._operator)
        layout.addWidget(self._value, stretch=2)
        layout.addWidget(delete)

    def condition(self) -> FilterCondition:
        return FilterCondition(
            field=self._field.currentData(),
            operator=self._operator.currentData(),
            value=self._value.text(),
        )


class _GroupEditor(QFrame):
    def __init__(
        self,
        fields: tuple[str, ...],
        remove: Callable[["_GroupEditor"], None],
        group: FilterGroup | None,
    ) -> None:
        super().__init__()
        self.setObjectName("highlightEditor")
        self._fields = fields
        self._conditions: list[_ConditionEditor] = []
        self._layout = QVBoxLayout(self)
        header = QHBoxLayout()
        self._mode = ThemedComboBox()
        self._mode.setObjectName("advancedGroupMode")
        self._mode.setAccessibleName("Coincidencia de las condiciones del grupo")
        self._mode.addItem("Todas las condiciones", "all")
        self._mode.addItem("Cualquiera de las condiciones", "any")
        header.addWidget(self._mode)
        header.addStretch()
        add = QPushButton("Añadir condición")
        add.setObjectName("addAdvancedCondition")
        add.clicked.connect(lambda: self._add_condition(None))
        delete = QPushButton("Eliminar grupo")
        delete.setProperty("variant", "quiet")
        delete.clicked.connect(lambda: remove(self))
        header.addWidget(add)
        header.addWidget(delete)
        self._layout.addLayout(header)
        if group is None:
            self._add_condition(None)
        else:
            self._mode.setCurrentIndex(self._mode.findData(group.mode))
            for condition in group.conditions:
                self._add_condition(condition)

    def _add_condition(self, condition: FilterCondition | None) -> None:
        editor = _ConditionEditor(self._fields, self._remove_condition, condition)
        self._conditions.append(editor)
        self._layout.addWidget(editor)

    def _remove_condition(self, editor: _ConditionEditor) -> None:
        self._conditions.remove(editor)
        self._layout.removeWidget(editor)
        editor.deleteLater()

    def group(self) -> FilterGroup:
        return FilterGroup(
            mode=self._mode.currentData(),
            conditions=tuple(editor.condition() for editor in self._conditions),
        )


class AdvancedFiltersDialog(QDialog):
    def __init__(self, viewmodel: LogViewModel, parent: QWidget) -> None:
        super().__init__(parent)
        self._viewmodel = viewmodel
        self._fields = viewmodel.table.columns
        self._editors: list[_GroupEditor] = []
        self._saved_searches: tuple[SavedSearch, ...] = ()
        self.setObjectName("advancedFiltersDialog")
        self.setWindowTitle("Filtros avanzados")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(750, 530)

        layout = QVBoxLayout(self)
        saved_row = QHBoxLayout()
        self._saved = ThemedComboBox()
        self._saved.setObjectName("savedSearches")
        self._saved.setAccessibleName("Búsquedas guardadas")
        self._saved.setMinimumContentsLength(22)
        self._saved.setSizeAdjustPolicy(
            ThemedComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._load_saved = QPushButton("Cargar búsqueda")
        self._load_saved.clicked.connect(self._load_search)
        self._delete_saved = QPushButton("Eliminar")
        self._delete_saved.setAccessibleName("Eliminar búsqueda guardada")
        self._delete_saved.clicked.connect(self._delete_search)
        saved_row.addWidget(self._saved, stretch=1)
        saved_row.addWidget(self._load_saved)
        saved_row.addWidget(self._delete_saved)
        layout.addLayout(saved_row)

        hint = _plain_label(
            "Cada registro debe cumplir todos los grupos. Dentro de cada grupo, elige cómo combinar las condiciones."
        )
        hint.setObjectName("dialogHint")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        container = QWidget()
        container.setAutoFillBackground(True)
        container.setBackgroundRole(QPalette.ColorRole.Window)
        self._groups_layout = QVBoxLayout(container)
        self._groups_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._empty_groups = _plain_label("Añade un grupo para empezar.")
        self._empty_groups.setObjectName("dialogHint")
        self._groups_layout.addWidget(self._empty_groups)
        scroll.setWidget(container)
        layout.addWidget(scroll, stretch=1)
        add_group = QPushButton("Añadir grupo")
        add_group.setObjectName("addAdvancedGroup")
        add_group.clicked.connect(lambda: self._add_group(None))
        layout.addWidget(add_group, alignment=Qt.AlignmentFlag.AlignLeft)

        save_row = QHBoxLayout()
        self._name = QLineEdit()
        self._name.setObjectName("savedSearchName")
        self._name.setPlaceholderText("Nombre para guardar esta búsqueda")
        self._name.setAccessibleName("Nombre de la búsqueda")
        save = QPushButton("Guardar búsqueda")
        save.setObjectName("saveAdvancedSearch")
        save.clicked.connect(self._save_search)
        save_row.addWidget(self._name, stretch=1)
        save_row.addWidget(save)
        layout.addLayout(save_row)

        self._feedback = _plain_label()
        self._feedback.setObjectName("dialogHint")
        self._feedback.setWordWrap(True)
        layout.addWidget(self._feedback)
        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("Cancelar")
        cancel.clicked.connect(self.reject)
        submit = QPushButton("Aplicar filtros")
        submit.setObjectName("applyAdvancedFilters")
        submit.setProperty("variant", "primary")
        submit.clicked.connect(self._apply)
        buttons.addWidget(cancel)
        buttons.addWidget(submit)
        layout.addLayout(buttons)

        self._saved.currentIndexChanged.connect(self._sync_saved_selection)
        viewmodel.saved_searches_changed.connect(self._set_saved_searches)
        viewmodel.error_occurred.connect(self._feedback.setText)
        self._set_saved_searches(viewmodel.saved_searches)
        self._set_groups(viewmodel.filter_groups)
        apply_theme(self)

    def _set_groups(self, groups: tuple[FilterGroup, ...]) -> None:
        for editor in self._editors.copy():
            self._remove_group(editor)
        for group in groups:
            self._add_group(group)

    def _add_group(self, group: FilterGroup | None) -> None:
        editor = _GroupEditor(self._fields, self._remove_group, group)
        self._editors.append(editor)
        self._empty_groups.hide()
        self._groups_layout.addWidget(editor)

    def _remove_group(self, editor: _GroupEditor) -> None:
        self._editors.remove(editor)
        self._groups_layout.removeWidget(editor)
        editor.deleteLater()
        self._empty_groups.setVisible(not self._editors)

    def _set_saved_searches(self, searches: tuple[SavedSearch, ...]) -> None:
        selected = self._name.text().strip() or self._saved.currentData()
        self._saved_searches = searches
        self._saved.clear()
        self._saved.addItem("Búsquedas guardadas", None)
        for search in searches:
            self._saved.addItem(search.name, search.name)
        self._saved.setCurrentIndex(max(0, self._saved.findData(selected)))
        self._sync_saved_selection()
        if self._saved.currentData() == selected and selected:
            self._feedback.clear()

    def _sync_saved_selection(self) -> None:
        selected = self._saved.currentIndex() > 0
        self._load_saved.setEnabled(selected)
        self._delete_saved.setEnabled(selected)

    def _load_search(self) -> None:
        index = self._saved.currentIndex() - 1
        if index >= 0:
            saved = self._saved_searches[index]
            self._set_groups(saved.groups)
            self._name.setText(saved.name)
            self._feedback.clear()

    def _delete_search(self) -> None:
        name = self._saved.currentData()
        if isinstance(name, str):
            self._viewmodel.delete_search(name)

    def _group_values(self) -> tuple[FilterGroup, ...] | None:
        try:
            return tuple(editor.group() for editor in self._editors)
        except ValueError as error:
            self._feedback.setText(validation_message(error))
            return None

    def _save_search(self) -> None:
        groups = self._group_values()
        if groups is not None:
            self._viewmodel.save_search(self._name.text(), groups)

    def _apply(self) -> None:
        groups = self._group_values()
        if groups is not None:
            self._viewmodel.set_filter_groups(groups)
            self.accept()


class ExceptionGroupsDialog(QDialog):
    def __init__(
        self,
        groups: tuple[ExceptionGroup, ...],
        apply_group: Callable[[str], None],
        parent: QWidget,
    ) -> None:
        super().__init__(parent)
        self._apply_group = apply_group
        self.setObjectName("exceptionGroupsDialog")
        self.setWindowTitle("Errores repetidos")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(850, 460)

        layout = QVBoxLayout(self)
        if not groups:
            layout.addWidget(
                _plain_label("No se detectaron grupos de errores repetidos.")
            )
        self._groups = QTreeWidget()
        self._groups.setObjectName("exceptionGroups")
        self._groups.setRootIsDecorated(False)
        self._groups.setAlternatingRowColors(True)
        self._groups.setHeaderLabels(
            ("Error", "Ubicación", "Repeticiones", "Primera", "Última")
        )
        for group in groups:
            cells = (
                group.exception_type,
                group.location,
                str(group.count),
                group.first,
                group.last,
            )
            item = QTreeWidgetItem(cells)
            item.setData(0, Qt.ItemDataRole.UserRole, group.key)
            for column, text in enumerate(cells):
                item.setToolTip(column, f"<pre>{escape(text)}</pre>")
            self._groups.addTopLevelItem(item)
        self._groups.setColumnWidth(0, 150)
        self._groups.setColumnWidth(1, 175)
        self._groups.setColumnWidth(2, 100)
        self._groups.setColumnWidth(3, 190)
        self._groups.currentItemChanged.connect(self._sync_selection)
        self._groups.itemDoubleClicked.connect(self._use_selected)
        layout.addWidget(self._groups, stretch=1)

        buttons = _dialog_close_buttons(self)
        self._apply = QPushButton("Filtrar este grupo")
        self._apply.setObjectName("applyExceptionGroup")
        self._apply.setProperty("variant", "primary")
        self._apply.clicked.connect(self._use_selected)
        buttons.addButton(self._apply, buttons.ButtonRole.ActionRole)
        layout.addWidget(buttons)
        self._sync_selection()
        apply_theme(self)

    def _sync_selection(self) -> None:
        self._apply.setEnabled(self._groups.currentItem() is not None)

    def _use_selected(self) -> None:
        if (item := self._groups.currentItem()) is not None:
            self._apply_group(item.data(0, Qt.ItemDataRole.UserRole))
            self.accept()


class BookmarksDialog(QDialog):
    def __init__(
        self,
        viewmodel: LogViewModel,
        export: Callable[[], None],
        parent: QWidget,
    ) -> None:
        super().__init__(parent)
        self._viewmodel = viewmodel
        self._bookmarks: tuple[Bookmark, ...] = ()
        self.setObjectName("bookmarksDialog")
        self.setWindowTitle("Marcadores")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(820, 500)

        layout = QVBoxLayout(self)
        self._status = _plain_label()
        self._status.setObjectName("dialogHint")
        self._status.setWordWrap(True)
        layout.addWidget(self._status)
        areas = QGridLayout()
        self._list = QListWidget()
        self._list.setObjectName("bookmarksList")
        self._list.setAccessibleName("Eventos marcados")
        self._list.currentRowChanged.connect(self._show_bookmark)
        self._list.itemDoubleClicked.connect(self._open_selected)
        areas.addWidget(self._list, 0, 0, 4, 1)
        areas.addWidget(_plain_label("Texto original"), 0, 1)
        self._raw = QPlainTextEdit()
        self._raw.setReadOnly(True)
        self._raw.setAccessibleName("Texto original del evento marcado")
        areas.addWidget(self._raw, 1, 1)
        areas.addWidget(_plain_label("Nota"), 2, 1)
        self._note = QPlainTextEdit()
        self._note.setObjectName("bookmarkNote")
        self._note.setAccessibleName("Nota del marcador")
        self._note.setPlaceholderText("Escribe una nota para este evento")
        areas.addWidget(self._note, 3, 1)
        areas.setColumnStretch(0, 2)
        areas.setColumnStretch(1, 3)
        areas.setRowStretch(1, 2)
        areas.setRowStretch(3, 1)
        layout.addLayout(areas, stretch=1)

        buttons = QHBoxLayout()
        self._open = QPushButton("Abrir detalle")
        self._open.setObjectName("openMarkedEvent")
        self._open.clicked.connect(self._open_selected)
        self._save = QPushButton("Guardar nota")
        self._save.setObjectName("saveBookmarkNote")
        self._save.clicked.connect(self._save_note)
        self._remove = QPushButton("Quitar marcador")
        self._remove.setObjectName("removeBookmark")
        self._remove.clicked.connect(self._remove_selected)
        self._export = QPushButton("Exportar…")
        self._export.setObjectName("exportBookmarks")
        self._export.clicked.connect(export)
        buttons.addWidget(self._open)
        buttons.addWidget(self._save)
        buttons.addWidget(self._remove)
        buttons.addStretch()
        buttons.addWidget(self._export)
        buttons.addWidget(_dialog_close_buttons(self))
        layout.addLayout(buttons)

        viewmodel.bookmarks_changed.connect(self._set_bookmarks)
        viewmodel.export_finished.connect(self._show_export)
        viewmodel.error_occurred.connect(self._status.setText)
        self._set_bookmarks(viewmodel.bookmarks)
        apply_theme(self)

    def _set_bookmarks(self, values: tuple[Bookmark, ...]) -> None:
        selected = self._list.currentRow()
        self._bookmarks = values
        self._list.clear()
        for bookmark in values:
            record = bookmark.record
            origin = Path(record.source).name if record.source else "Archivo"
            end = record.end_line or record.line_number
            location = (
                str(end) if end == record.line_number else f"{record.line_number}–{end}"
            )
            item = QListWidgetItem(f"{origin} · {location}")
            item.setToolTip(f"<pre>{escape(record.source or origin)}</pre>")
            self._list.addItem(item)
        if values:
            self._list.setCurrentRow(max(0, min(selected, len(values) - 1)))
        self._show_bookmark(self._list.currentRow())
        if values:
            noun = "marcador" if len(values) == 1 else "marcadores"
            self._status.setText(f"{len(values)} {noun}")
        else:
            self._status.setText("Aún no has marcado eventos.")
        self._export.setEnabled(bool(values))

    def _show_bookmark(self, row: int) -> None:
        selected = row >= 0
        for widget in (self._open, self._save, self._remove, self._note):
            widget.setEnabled(selected)
        self._raw.setPlainText(self._bookmarks[row].record.raw if selected else "")
        self._note.setPlainText(self._bookmarks[row].note if selected else "")

    def _open_selected(self) -> None:
        if (row := self._list.currentRow()) >= 0:
            self.accept()
            self._viewmodel.open_bookmark(row)

    def _save_note(self) -> None:
        if (row := self._list.currentRow()) >= 0:
            self._viewmodel.edit_bookmark(row, self._note.toPlainText())

    def _remove_selected(self) -> None:
        if (row := self._list.currentRow()) >= 0:
            self._viewmodel.remove_bookmark(row)

    def _show_export(self, count: int, path: str) -> None:
        self._status.setText(f"{count} marcadores exportados a {Path(path).name}.")
