from collections.abc import Callable
from html import escape
from pathlib import Path
from typing import Literal

from PyQt6.QtCore import (
    QDateTime,
    QFileInfo,
    QModelIndex,
    QPersistentModelIndex,
    QPoint,
    Qt,
    QTimeZone,
)
from PyQt6.QtGui import (
    QAction,
    QCloseEvent,
    QColor,
    QFontDatabase,
    QFontMetrics,
    QIcon,
    QKeySequence,
    QPainter,
    QPixmap,
    QShortcut,
)
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStackedLayout,
    QStatusBar,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from magnalog.database.models import LogRecord
from magnalog.models.investigation import ExceptionGroup, FilterGroup
from magnalog.models.profiles import LogProfile, ParserSettings
from magnalog.models.validation import validation_message
from magnalog.viewmodels.log_viewmodel import LogViewModel

from .analysis_dialogs import LogDetailDialog, ProfilesDialog, TimelineDialog
from .highlight_dialog import HighlightDialog
from .investigation_dialogs import (
    AdvancedFiltersDialog,
    BookmarksDialog,
    ExceptionGroupsDialog,
)
from .theme import ThemedComboBox, apply_theme

_LOG_FILES = "Archivos de logs (*.log *.txt *.csv *.tsv *.jsonl *.ndjson);;Todos los archivos (*)"


def _log_icon(size: int, scale: float) -> QPixmap:
    pixels = round(size * scale)
    pixmap = QPixmap(pixels, pixels)
    pixmap.setDevicePixelRatio(scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 40, size / 40)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#163c3b"))
    painter.drawRoundedRect(0, 0, 40, 40, 11, 11)
    painter.setBrush(QColor("#5ee5c2"))
    painter.drawRoundedRect(10, 11, 20, 3, 1.5, 1.5)
    painter.drawRoundedRect(10, 18, 14, 3, 1.5, 1.5)
    painter.drawRoundedRect(10, 25, 18, 3, 1.5, 1.5)
    painter.end()
    return pixmap


def _panel(name: str) -> tuple[QFrame, QVBoxLayout]:
    panel = QFrame()
    panel.setObjectName(name)
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(16, 13, 16, 13)
    layout.setSpacing(10)
    return panel, layout


def _panel_title(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("panelTitle")
    return label


def _menu_action(
    menu: QMenu, text: str, name: str, callback: Callable[[], None]
) -> QAction:
    action = QAction(text, menu)
    action.setObjectName(name)
    action.triggered.connect(callback)
    menu.addAction(action)
    return action


class MainWindow(QMainWindow):
    def __init__(self, viewmodel: LogViewModel) -> None:
        super().__init__()
        self._viewmodel = viewmodel
        self._busy = False
        self._importing = False
        self._has_data = False
        self._event_count = 0
        self._pending_paths: tuple[str, ...] = ()
        self._source_count = 0
        self._page = (0, 0, 0)
        self._horizontal_scroll = 0
        self._column_schema: tuple[object, ...] = ()
        self._manual_widths: set[int] = set()
        self._sizing_columns = False

        self.setWindowTitle("MagnaLog")
        self.setObjectName("magnaWindow")
        self.resize(1240, 790)
        self.setMinimumSize(840, 550)
        self._status_bar = QStatusBar(self)
        self._status_bar.setSizeGripEnabled(False)
        self.setStatusBar(self._status_bar)

        central = QWidget(self)
        central.setObjectName("workspace")
        layout = QVBoxLayout(central)
        layout.setContentsMargins(20, 18, 20, 10)
        layout.setSpacing(14)
        layout.addWidget(self._build_masthead())
        controls = QHBoxLayout()
        controls.setSpacing(14)
        controls.addWidget(self._build_import_controls(), 4)
        controls.addWidget(self._build_filter_controls(), 6)
        layout.addLayout(controls)
        layout.addWidget(self._build_progress())
        layout.addWidget(self._build_results(), stretch=1)
        self.setCentralWidget(central)
        apply_theme(self)

        find = QShortcut(QKeySequence(QKeySequence.StandardKey.Find), self)
        find.activated.connect(self._focus_search)
        self._search.setToolTip(
            f"Buscar en el texto original ({find.key().toString()})"
        )

        viewmodel.busy_changed.connect(self._set_busy)
        viewmodel.importing_changed.connect(self._show_import_progress)
        viewmodel.progress_changed.connect(self._update_progress)
        viewmodel.import_finished.connect(self._finish_import)
        viewmodel.follow_refreshed.connect(self._show_refresh)
        viewmodel.following_changed.connect(self._follow_box.setChecked)
        viewmodel.follow_view_requested.connect(self._scroll_to_latest)
        viewmodel.import_cancelled.connect(self._cancelled)
        viewmodel.error_occurred.connect(self._show_error)
        viewmodel.columns_changed.connect(self._set_fields)
        viewmodel.page_changed.connect(self._set_page)
        viewmodel.detail_ready.connect(self._show_detail)
        viewmodel.time_range_changed.connect(self._set_time_range)
        viewmodel.export_finished.connect(self._finish_export)
        viewmodel.sources_changed.connect(self._set_sources)
        viewmodel.exception_groups_ready.connect(self._show_exception_groups)
        viewmodel.investigation_filters_changed.connect(self._set_investigation_filters)
        viewmodel.correlation_applied.connect(self._show_correlation)
        viewmodel.table.modelAboutToBeReset.connect(self._remember_table_position)

        self._sync_parser_controls()
        self._set_page(0, 0, 0)
        self._show_import_progress(False)
        self._open_button.setFocus(Qt.FocusReason.OtherFocusReason)

    def _build_masthead(self) -> QWidget:
        header = QWidget()
        layout = QHBoxLayout(header)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        mark = QLabel()
        icon = _log_icon(40, self.devicePixelRatioF())
        mark.setPixmap(icon)
        self.setWindowIcon(QIcon(icon))
        brand = QLabel("MagnaLog")
        brand.setObjectName("brandName")
        layout.addWidget(mark)
        layout.addWidget(brand)
        layout.addSpacing(10)

        source = QFrame()
        source.setObjectName("sourceChip")
        source_layout = QVBoxLayout(source)
        source_layout.setContentsMargins(12, 5, 12, 5)
        source_layout.setSpacing(0)
        self._source_caption = QLabel("Archivo")
        self._source_caption.setObjectName("sourceCaption")
        self._file_name = QLabel("Ningún archivo abierto")
        self._file_name.setObjectName("sourceFile")
        self._file_name.setTextFormat(Qt.TextFormat.PlainText)
        self._file_name.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        source_layout.addWidget(self._source_caption)
        source_layout.addWidget(self._file_name)
        layout.addWidget(source, stretch=1)
        layout.addSpacing(4)

        self._open_button = QPushButton("Abrir archivo…")
        self._open_button.setObjectName("openFile")
        self._open_button.setProperty("variant", "primary")
        open_key = QKeySequence(QKeySequence.StandardKey.Open)
        self._open_button.setShortcut(open_key)
        self._open_button.setToolTip(f"Abrir archivo ({open_key.toString()})")
        self._open_button.clicked.connect(self._open_file)
        self._combine_button = QPushButton("Combinar…")
        self._combine_button.setObjectName("combineFiles")
        self._combine_button.setToolTip("Combinar archivos de logs")
        self._combine_button.clicked.connect(self._open_files)
        self._reload_button = QPushButton("Recargar")
        self._reload_button.setObjectName("reloadFile")
        reload_key = QKeySequence(QKeySequence.StandardKey.Refresh)
        self._reload_button.setShortcut(reload_key)
        self._reload_button.setToolTip(
            f"Recargar el archivo actual ({reload_key.toString()})"
        )
        self._reload_button.clicked.connect(self._reload_file)
        self._follow_box = QCheckBox("Seguir archivo")
        self._follow_box.setObjectName("followFile")
        self._follow_box.setToolTip("Avanza automáticamente a las líneas más recientes")
        self._follow_box.setChecked(self._viewmodel.following)
        self._follow_box.clicked.connect(self._viewmodel.set_following)
        layout.addWidget(self._follow_box)
        layout.addWidget(self._reload_button)
        layout.addWidget(self._combine_button)
        layout.addWidget(self._open_button)
        return header

    def _build_import_controls(self) -> QWidget:
        panel, layout = _panel("importPanel")
        header = QHBoxLayout()
        header.addWidget(_panel_title("Opciones de lectura"), stretch=1)
        self._profiles_button = QPushButton("Perfiles…")
        self._profiles_button.setObjectName("editProfiles")
        self._profiles_button.clicked.connect(self._show_profiles)
        header.addWidget(self._profiles_button)
        layout.addLayout(header)

        self._strategy = ThemedComboBox()
        self._strategy.setObjectName("strategy")
        self._strategy.addItem("Delimitador", "delimiter")
        self._strategy.addItem("Expresión regular", "regex")
        self._strategy.addItem("JSON por línea (NDJSON)", "json")
        self._strategy.currentIndexChanged.connect(self._sync_parser_controls)

        self._pattern = QLineEdit()
        self._pattern.setObjectName("parsePattern")
        self._pattern.setPlaceholderText(r"(?P<nivel>\w+) (?P<mensaje>.+)")
        self._pattern_label = QLabel("&Patrón")
        self._pattern_label.setBuddy(self._pattern)

        self._separator = ThemedComboBox()
        self._separator.setObjectName("separator")
        self._separator.addItem("Espacios en blanco", " ")
        self._separator.addItem("Tabulador", "\t")
        self._separator.addItem("Pleca (|)", "|")
        self._separator.addItem("Coma (,)", ",")
        self._separator.addItem("Personalizado", None)
        self._separator.currentIndexChanged.connect(self._sync_parser_controls)
        self._custom_separator = QLineEdit()
        self._custom_separator.setAccessibleName("Separador personalizado")
        self._custom_separator.setPlaceholderText("Carácter separador")
        self._separator_row = QWidget()
        separator_layout = QHBoxLayout(self._separator_row)
        separator_layout.setContentsMargins(0, 0, 0, 0)
        separator_layout.setSpacing(8)
        separator_layout.addWidget(self._separator, 1)
        separator_layout.addWidget(self._custom_separator, 1)
        self._separator_label = QLabel("&Separador")
        self._separator_label.setBuddy(self._separator)

        self._names = QLineEdit()
        self._names.setObjectName("fieldNames")
        self._names.setPlaceholderText("nivel, mensaje")
        self._names_label = QLabel("&Campos (opcional)")
        self._names_label.setBuddy(self._names)

        self._group_lines = QCheckBox("Agrupar líneas")
        self._group_lines.setObjectName("groupLines")
        self._group_lines.setToolTip(
            "Une las líneas que siguen al inicio de cada evento"
        )
        self._group_lines.toggled.connect(self._sync_parser_controls)
        self._event_start = QLineEdit()
        self._event_start.setObjectName("eventStartPattern")
        self._event_start.setPlaceholderText(r"^\d{4}-\d{2}-\d{2}")
        self._event_start_label = QLabel("&Inicio de evento")
        self._event_start_label.setBuddy(self._event_start)

        options = QFormLayout()
        options.setHorizontalSpacing(12)
        options.setVerticalSpacing(8)
        options.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow
        )
        options.addRow("&Formato", self._strategy)
        options.addRow(self._pattern_label, self._pattern)
        options.addRow(self._separator_label, self._separator_row)
        options.addRow(self._names_label, self._names)
        options.addRow(self._group_lines)
        options.addRow(self._event_start_label, self._event_start)
        layout.addLayout(options)
        layout.addStretch()
        return panel

    def _build_progress(self) -> QWidget:
        self._progress_row = QFrame()
        self._progress_row.setObjectName("progressPanel")
        progress_layout = QHBoxLayout(self._progress_row)
        progress_layout.setContentsMargins(14, 5, 8, 5)
        progress_layout.setSpacing(14)
        self._progress_label = QLabel()
        progress = QProgressBar()
        progress.setAccessibleName("Progreso de importación")
        progress.setTextVisible(False)
        progress.setFixedHeight(6)
        progress.setRange(0, 0)
        self._cancel_button = QPushButton("Cancelar carga")
        self._cancel_button.clicked.connect(self._cancel_import)
        progress_layout.addWidget(self._progress_label)
        progress_layout.addWidget(progress, stretch=1)
        progress_layout.addWidget(self._cancel_button)
        return self._progress_row

    def _build_filter_controls(self) -> QWidget:
        panel, layout = _panel("filterPanel")
        layout.addWidget(_panel_title("Buscar y filtrar"))
        self._filters = QWidget()
        controls = QVBoxLayout(self._filters)
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(8)
        layout.addWidget(self._filters)
        layout.addStretch()

        self._search = QLineEdit()
        self._search.setObjectName("searchText")
        self._search.setAccessibleName("Buscar texto en la línea original")
        self._search.setPlaceholderText("Buscar texto en la línea original")
        self._search.returnPressed.connect(self._apply_filters)
        controls.addWidget(self._search)

        self._field = ThemedComboBox()
        self._field.setObjectName("filterField")
        self._field.setMinimumContentsLength(15)
        self._field.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._field.addItem("Sin filtro de campo", None)
        self._field.setAccessibleName("Campo")

        self._value = QLineEdit()
        self._value.setObjectName("filterValue")
        self._value.setAccessibleName("Valor del campo")
        self._value.setPlaceholderText("Valor del campo")
        self._value.returnPressed.connect(self._apply_filters)
        self._field.currentIndexChanged.connect(self._sync_value_input)
        self._sync_value_input()

        self._status = ThemedComboBox()
        self._status.setObjectName("filterStatus")
        self._status.setAccessibleName("Estado del parseo")
        self._status.addItem("Todos los estados", "all")
        self._status.addItem("Parseados", "parsed")
        self._status.addItem("Sin parsear", "malformed")

        self._apply_button = QPushButton("&Aplicar filtros")
        self._apply_button.setObjectName("applyFilters")
        self._apply_button.setProperty("variant", "primary")
        self._apply_button.clicked.connect(self._apply_filters)
        clear_button = QPushButton("Limpiar")
        clear_button.setObjectName("clearFilters")
        clear_button.setProperty("variant", "quiet")
        clear_button.clicked.connect(self._clear_filters)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)
        filter_row.addWidget(self._field)
        filter_row.addWidget(self._value, stretch=1)
        controls.addLayout(filter_row)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.addWidget(self._status)
        actions.addStretch()
        actions.addWidget(clear_button)
        actions.addWidget(self._apply_button)
        controls.addLayout(actions)
        self._time_strip = self._build_time_filter()
        controls.addWidget(self._time_strip)
        self._time_strip.hide()
        self._advanced_strip, self._advanced_summary = self._build_investigation_strip(
            "Filtros avanzados",
            "Quitar filtros",
            "clearAdvancedFilters",
            lambda: self._viewmodel.set_filter_groups(()),
        )
        self._exception_strip, _ = self._build_investigation_strip(
            "Grupo de errores activo",
            "Quitar grupo",
            "clearExceptionGroup",
            self._viewmodel.clear_exception_group,
        )
        for strip in (self._advanced_strip, self._exception_strip):
            controls.addWidget(strip)
            strip.hide()
        return panel

    def _build_investigation_strip(
        self, title: str, action: str, name: str, clear: Callable[[], None]
    ) -> tuple[QFrame, QLabel]:
        strip = QFrame()
        strip.setObjectName("sourceChip")
        layout = QHBoxLayout(strip)
        layout.setContentsMargins(8, 3, 4, 3)
        label = QLabel(title)
        button = QPushButton(action)
        button.setObjectName(name)
        button.setProperty("variant", "quiet")
        button.clicked.connect(clear)
        layout.addWidget(label, stretch=1)
        layout.addWidget(button)
        return strip, label

    def _build_time_filter(self) -> QWidget:
        strip = QFrame()
        strip.setObjectName("sourceChip")
        layout = QHBoxLayout(strip)
        layout.setContentsMargins(8, 3, 4, 3)
        self._time_summary = QLabel()
        self._time_summary.setObjectName("activeTimeRange")
        self._time_summary.setTextFormat(Qt.TextFormat.PlainText)
        self._time_summary.setWordWrap(True)
        self._time_summary.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        layout.addWidget(self._time_summary, stretch=1)
        clear = QPushButton("Quitar intervalo")
        clear.setObjectName("clearTimeRange")
        clear.setProperty("variant", "quiet")
        clear.clicked.connect(self._viewmodel.clear_time_range)
        layout.addWidget(clear)
        return strip

    def _build_results(self) -> QWidget:
        panel, layout = _panel("resultsPanel")
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        header = QHBoxLayout()
        header.setContentsMargins(16, 9, 12, 9)
        header.setSpacing(8)
        header.addWidget(_panel_title("Registros"), stretch=1)
        self._detail_button = QPushButton("Detalle…")
        self._detail_button.setObjectName("openDetail")
        self._detail_button.clicked.connect(
            lambda: self._request_detail(self._table.currentIndex())
        )
        self._timeline_button = QPushButton("Línea de tiempo…")
        self._timeline_button.setObjectName("openTimeline")
        self._timeline_button.clicked.connect(self._show_timeline)
        self._export_button = QPushButton("Exportar…")
        self._export_button.setObjectName("exportResults")
        self._export_button.clicked.connect(self._export_results)
        header.addWidget(self._detail_button)
        header.addWidget(self._timeline_button)
        highlight_button = QPushButton("Resaltado…")
        highlight_button.setObjectName("editHighlightRules")
        highlight_button.clicked.connect(self._edit_highlight_rules)
        header.addWidget(highlight_button)
        header.addWidget(self._build_investigation_menu())
        header.addWidget(self._export_button)
        layout.addLayout(header)

        self._table = self._build_table()
        self._empty_state = self._build_empty_state()
        self._results_stack = QStackedLayout()
        self._results_stack.addWidget(self._table)
        self._results_stack.addWidget(self._empty_state)
        layout.addLayout(self._results_stack, stretch=1)

        divider = QFrame()
        divider.setObjectName("panelDivider")
        divider.setFixedHeight(1)
        layout.addWidget(divider)
        layout.addLayout(self._build_pagination())
        return panel

    def _build_investigation_menu(self) -> QPushButton:
        button = QPushButton("Investigar")
        button.setObjectName("investigateResults")
        menu = QMenu(button)
        self._advanced_action = _menu_action(
            menu,
            "Filtros avanzados…",
            "openAdvancedFilters",
            self._show_advanced_filters,
        )
        self._exceptions_action = _menu_action(
            menu,
            "Errores repetidos…",
            "openExceptionGroups",
            self._viewmodel.request_exception_groups,
        )
        self._correlate_action = _menu_action(
            menu, "Correlacionar celda", "correlateCell", self._correlate_current
        )
        menu.addSeparator()
        self._mark_action = _menu_action(
            menu,
            "Marcar evento o editar nota…",
            "bookmarkEvent",
            self._bookmark_current,
        )
        _menu_action(menu, "Marcadores…", "openBookmarks", self._show_bookmarks)
        button.setMenu(menu)
        return button

    def _build_empty_state(self) -> QWidget:
        empty = QWidget()
        empty.setObjectName("resultEmptyState")
        layout = QVBoxLayout(empty)
        layout.setContentsMargins(16, 10, 16, 10)
        layout.setSpacing(9)
        layout.addStretch()
        mark = QLabel()
        mark.setPixmap(_log_icon(50, self.devicePixelRatioF()))
        layout.addWidget(mark, alignment=Qt.AlignmentFlag.AlignHCenter)
        self._empty_title = QLabel()
        self._empty_title.setObjectName("emptyTitle")
        self._empty_description = QLabel()
        self._empty_description.setObjectName("emptyDescription")
        self._empty_description.setWordWrap(True)
        self._empty_description.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._empty_title, alignment=Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self._empty_description)
        layout.addStretch()
        return empty

    def _build_table(self) -> QTableView:
        table = QTableView()
        table.setObjectName("logTable")
        table.setAccessibleName("Registros")
        table.setModel(self._viewmodel.table)
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        font.setPixelSize(13)
        table.setFont(font)
        table.setAlternatingRowColors(True)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.doubleClicked.connect(self._request_detail)
        selection = table.selectionModel()
        if selection is not None:
            selection.currentChanged.connect(self._sync_buttons)
        table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        table.customContextMenuRequested.connect(self._show_record_menu)
        table.setShowGrid(False)
        table.setWordWrap(False)
        row_header = table.verticalHeader()
        if row_header is not None:
            row_header.setDefaultSectionSize(29)
            row_header.hide()
        header = table.horizontalHeader()
        if header is not None:
            header.setDefaultSectionSize(140)
            header.setDefaultAlignment(
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            )
            header.setStretchLastSection(False)
        table.setColumnWidth(0, 110)
        if header is not None:
            header.sectionResized.connect(self._remember_column_width)
        return table

    def _build_pagination(self) -> QHBoxLayout:
        layout = QHBoxLayout()
        layout.setContentsMargins(16, 8, 12, 8)
        layout.setSpacing(8)
        self._page_label = QLabel()
        self._page_label.setObjectName("pageSummary")
        self._previous_button = QPushButton("Anterior")
        self._previous_button.clicked.connect(self._viewmodel.previous_page)
        self._next_button = QPushButton("Siguiente")
        self._next_button.clicked.connect(self._viewmodel.next_page)
        layout.addWidget(self._page_label, stretch=1)
        layout.addWidget(self._previous_button)
        layout.addWidget(self._next_button)
        return layout

    def _sync_parser_controls(self) -> None:
        strategy = self._strategy.currentData()
        self._pattern_label.setVisible(strategy == "regex")
        self._pattern.setVisible(strategy == "regex")
        self._separator_label.setVisible(strategy == "delimiter")
        self._separator_row.setVisible(strategy == "delimiter")
        self._custom_separator.setVisible(self._separator.currentData() is None)
        self._names_label.setVisible(strategy != "json")
        self._names.setVisible(strategy != "json")
        self._event_start_label.setVisible(self._group_lines.isChecked())
        self._event_start.setVisible(self._group_lines.isChecked())

    def _parser_settings(self) -> ParserSettings:
        strategy = self._strategy.currentData()
        separator = self._separator.currentData()
        if separator is None:
            separator = self._custom_separator.text()
        event_start = self._event_start.text() if self._group_lines.isChecked() else ""
        if self._group_lines.isChecked() and not event_start:
            raise ValueError(
                "Escribe una expresión regular para el inicio de cada evento."
            )
        return ParserSettings(
            strategy=strategy,
            pattern=self._pattern.text(),
            delimiter=separator,
            fields=self._names.text() if strategy != "json" else "",
            event_start=event_start,
        )

    def _validated_parser_settings(self) -> ParserSettings | None:
        try:
            return self._parser_settings()
        except ValueError as error:
            self._status_bar.showMessage(validation_message(error))
            if self._group_lines.isChecked() and not self._event_start.text():
                self._event_start.setFocus()
            return None

    def _open_file(self) -> None:
        settings = self._validated_parser_settings()
        if settings is None:
            return
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Abrir archivo de logs",
            "",
            _LOG_FILES,
        )
        if not path:
            return
        self._status_bar.clearMessage()
        self._pending_paths = (path,)
        self._viewmodel.load_file(path, settings=settings)

    def _open_files(self) -> None:
        settings = self._validated_parser_settings()
        if settings is None:
            return
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Combinar archivos de logs", "", _LOG_FILES
        )
        if not paths:
            return
        self._status_bar.clearMessage()
        self._pending_paths = tuple(paths)
        self._viewmodel.load_files(self._pending_paths, settings=settings)

    def _set_sources(self, paths: tuple[str, ...]) -> None:
        self._source_count = len(paths)
        self._source_caption.setText(
            f"{len(paths)} archivos" if len(paths) > 1 else "Archivo"
        )
        names = ", ".join(QFileInfo(path).fileName() for path in paths)
        self._file_name.setText(names or "Ningún archivo abierto")
        tooltip = escape("\n".join(paths))
        self._file_name.setToolTip(f"<pre>{tooltip}</pre>" if tooltip else "")
        self._follow_box.setText(
            "Seguir archivos" if len(paths) > 1 else "Seguir archivo"
        )

    def _reload_file(self) -> None:
        settings = self._validated_parser_settings()
        if settings is not None:
            self._viewmodel.reload_file(settings=settings)

    def _show_profiles(self) -> None:
        ProfilesDialog(
            self._viewmodel, self._parser_settings, self._apply_profile, self
        ).open()

    def _apply_profile(self, profile: LogProfile) -> None:
        parser = profile.parser
        self._strategy.setCurrentIndex(self._strategy.findData(parser.strategy))
        self._pattern.setText(parser.pattern)
        self._names.setText(parser.fields)
        separator = self._separator.findData(parser.delimiter)
        if separator < 0:
            separator = self._separator.count() - 1
            self._custom_separator.setText(parser.delimiter)
        self._separator.setCurrentIndex(separator)
        self._event_start.setText(parser.event_start)
        self._group_lines.setChecked(bool(parser.event_start))
        self._viewmodel.apply_profile(profile)
        self._status_bar.showMessage(f"Perfil aplicado: {profile.name}.")

    def _request_detail(self, index: QModelIndex) -> None:
        if index.isValid():
            self._viewmodel.request_detail(index.row())

    def _show_detail(
        self, record: LogRecord, context: tuple[tuple[int, str], ...]
    ) -> None:
        LogDetailDialog(record, context, self).open()

    def _show_timeline(self) -> None:
        TimelineDialog(self._viewmodel, self).open()

    def _show_advanced_filters(self) -> None:
        AdvancedFiltersDialog(self._viewmodel, self).open()

    def _show_exception_groups(self, groups: tuple[ExceptionGroup, ...]) -> None:
        ExceptionGroupsDialog(
            groups, self._viewmodel.apply_exception_group, self
        ).open()

    def _set_investigation_filters(
        self, groups: tuple[FilterGroup, ...], exception_key: str | None
    ) -> None:
        self._advanced_summary.setText(f"Filtros avanzados · {len(groups)} grupos")
        self._advanced_strip.setVisible(bool(groups))
        self._exception_strip.setVisible(exception_key is not None)

    def _show_record_menu(self, position: QPoint) -> None:
        viewport = self._table.viewport()
        index = QPersistentModelIndex(self._table.indexAt(position))
        if self._busy or not index.isValid() or viewport is None:
            return
        menu = QMenu(self)
        detail = menu.addAction("Ver detalle…")
        correlate = menu.addAction("Correlacionar celda")
        bookmark = menu.addAction("Marcar evento o editar nota…")
        selected = menu.exec(viewport.mapToGlobal(position))
        menu.deleteLater()
        if selected is None or not index.isValid():
            return
        if selected == detail:
            self._viewmodel.request_detail(index.row())
        elif selected == correlate:
            self._viewmodel.correlate(index.row(), index.column())
        elif selected == bookmark:
            self._edit_bookmark(index.row())

    def _correlate_current(self) -> None:
        index = self._table.currentIndex()
        if index.isValid():
            self._viewmodel.correlate(index.row(), index.column())

    def _show_correlation(self, text: str) -> None:
        self._reset_filter_controls()
        self._search.setText(text)

    def _bookmark_current(self) -> None:
        index = self._table.currentIndex()
        if index.isValid():
            self._edit_bookmark(index.row())

    def _edit_bookmark(self, row: int) -> None:
        record = self._viewmodel.table.record_at(row)
        if record is None:
            return
        note = self._viewmodel.bookmark_note(row)
        text, accepted = QInputDialog.getMultiLineText(
            self, "Marcar evento", "Nota del marcador (opcional)", note or ""
        )
        if accepted:
            self._viewmodel.save_bookmark(record, text)

    def _show_bookmarks(self) -> None:
        BookmarksDialog(self._viewmodel, self._export_bookmarks, self).open()

    def _set_time_range(self, active: tuple[str, int, int] | None) -> None:
        if active is not None:
            field, start, end = active
            timezone: QTimeZone = QTimeZone.utc()
            first: str = QDateTime.fromSecsSinceEpoch(start, timezone).toString(
                "yyyy-MM-dd HH:mm"
            )
            last: str = QDateTime.fromSecsSinceEpoch(end, timezone).toString(
                "yyyy-MM-dd HH:mm"
            )
            self._time_summary.setText(f"{field} · {first} – {last} UTC")
        self._time_strip.setVisible(active is not None)

    def _export_results(self) -> None:
        target = self._choose_export("Exportar resultados", "registros")
        if target is not None:
            self._status_bar.showMessage("Exportando coincidencias…")
            self._viewmodel.export_results(*target)

    def _export_bookmarks(self) -> None:
        target = self._choose_export("Exportar marcadores", "marcadores")
        if target is not None:
            self._status_bar.showMessage("Exportando marcadores…")
            self._viewmodel.export_bookmarks(*target)

    def _choose_export(
        self, title: str, name: str
    ) -> tuple[str, Literal["csv", "ndjson"]] | None:
        csv = "CSV (*.csv)"
        ndjson = "NDJSON (*.ndjson)"
        path, selected = QFileDialog.getSaveFileName(
            self, title, name, f"{csv};;{ndjson}"
        )
        if not path:
            return None
        format: Literal["csv", "ndjson"] = "ndjson" if selected == ndjson else "csv"
        if not Path(path).suffix:
            path += f".{format}"
            if Path(path).exists() and not self._confirm_export_replace(path):
                return None
        return path, format

    def _confirm_export_replace(self, path: str) -> bool:
        prompt = QMessageBox(self)
        prompt.setWindowTitle("Reemplazar archivo")
        prompt.setTextFormat(Qt.TextFormat.PlainText)
        prompt.setText(
            f"Ya existe «{QFileInfo(path).fileName()}». ¿Quieres reemplazarlo?"
        )
        prompt.setStandardButtons(
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        prompt.setDefaultButton(QMessageBox.StandardButton.No)
        confirmed = prompt.exec() == QMessageBox.StandardButton.Yes
        prompt.deleteLater()
        return confirmed

    def _finish_export(self, count: int, path: str) -> None:
        self._status_bar.showMessage(
            f"{count} registros exportados a {QFileInfo(path).fileName()}."
        )

    def _edit_highlight_rules(self) -> None:
        dialog = HighlightDialog(self._viewmodel.highlight_rules, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._viewmodel.set_highlight_rules(dialog.rules)
        dialog.deleteLater()

    def _focus_search(self) -> None:
        if self._search.isEnabled():
            self._search.setFocus(Qt.FocusReason.ShortcutFocusReason)
            self._search.selectAll()

    def _apply_filters(self) -> None:
        field = self._field.currentData()
        self._viewmodel.set_filters(
            self._search.text(),
            field,
            self._value.text() if field is not None else "",
            self._status.currentData(),
        )

    def _clear_filters(self) -> None:
        self._reset_filter_controls()
        self._viewmodel.clear_filters()

    def _reset_filter_controls(self) -> None:
        self._search.clear()
        self._field.setCurrentIndex(0)
        self._value.clear()
        self._status.setCurrentIndex(0)

    def _set_fields(self, names: tuple[str, ...]) -> None:
        selected = self._field.currentData()
        self._field.clear()
        self._field.addItem("Sin filtro de campo", None)
        for name in names:
            self._field.addItem(name or "(Nombre vacío)", name)
        index = self._field.findData(selected)
        if index < 0:
            self._value.clear()
        self._field.setCurrentIndex(max(0, index))

    def _sync_value_input(self) -> None:
        self._value.setEnabled(self._field.currentData() is not None)

    def _set_page(self, first: int, last: int, total: int) -> None:
        self._page = (first, last, total)
        if total:
            self._page_label.setText(f"Registros {first}–{last} de {total}")
        else:
            self._page_label.setText("0 registros")
        self._sync_buttons()
        self._fit_table_columns()

    def _remember_table_position(self) -> None:
        self._sizing_columns = True
        bar = self._table.horizontalScrollBar()
        if bar is not None:
            self._horizontal_scroll = bar.value()

    def _remember_column_width(self, column: int, _old: int, _new: int) -> None:
        if not self._sizing_columns:
            self._manual_widths.add(column)

    def _fit_table_columns(self) -> None:
        table = self._table
        model = self._viewmodel.table
        header = table.horizontalHeader()
        viewport = table.viewport()
        if header is None or viewport is None or not model.rowCount():
            self._sizing_columns = False
            return
        self._sizing_columns = True
        columns = model.columnCount()
        schema = tuple(
            model.headerData(column, Qt.Orientation.Horizontal)
            for column in range(columns)
        )
        same_schema = self._column_schema == schema
        if not same_schema:
            self._manual_widths.clear()
            self._column_schema = schema
        font = QFontMetrics(table.font())
        last = columns - 1
        for column in range(columns):
            if column in self._manual_widths:
                continue
            if column == 0:
                table.setColumnWidth(column, 110)
                continue
            width = max(
                140,
                header.fontMetrics().horizontalAdvance(str(schema[column])[:1024]) + 24,
            )
            for row in range(model.rowCount()):
                value = model.data(
                    model.index(row, column), Qt.ItemDataRole.DisplayRole
                )
                if value is not None:
                    line = str(value)[:1024].split("\n", 1)[0]
                    width = max(width, font.horizontalAdvance(line) + 24)
            if column == last:
                available = (
                    viewport.width() - header.length() + header.sectionSize(last)
                )
                width = max(width, available)
            if same_schema:
                width = max(width, header.sectionSize(column))
            table.setColumnWidth(column, min(width, 6400))
        bar = table.horizontalScrollBar()
        if bar is not None:
            bar.setValue(self._horizontal_scroll)
        self._sizing_columns = False

    def _scroll_to_latest(self) -> None:
        bar = self._table.horizontalScrollBar()
        position = bar.value() if bar is not None else 0
        self._table.scrollToBottom()
        if bar is not None:
            bar.setValue(position)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        first, last, total = self._page
        self._open_button.setEnabled(not self._busy)
        self._combine_button.setEnabled(not self._busy)
        self._reload_button.setEnabled(self._has_data and not self._busy)
        self._profiles_button.setEnabled(not self._busy)
        self._filters.setEnabled(self._has_data and not self._busy)
        self._detail_button.setEnabled(
            not self._busy and self._table.currentIndex().isValid()
        )
        self._timeline_button.setEnabled(
            self._has_data and not self._busy and bool(self._viewmodel.table.columns)
        )
        self._export_button.setEnabled(self._has_data and not self._busy)
        selected = self._table.currentIndex().isValid()
        self._correlate_action.setEnabled(selected and not self._busy)
        self._mark_action.setEnabled(selected and not self._busy)
        self._advanced_action.setEnabled(self._has_data and not self._busy)
        self._exceptions_action.setEnabled(self._has_data and not self._busy)
        self._previous_button.setEnabled(not self._busy and first > 1)
        self._next_button.setEnabled(not self._busy and last < total)
        self._sync_result_view()

    def _sync_result_view(self) -> None:
        if self._page[1]:
            self._results_stack.setCurrentWidget(self._table)
            return

        if self._importing:
            title = "Cargando registros"
            description = "Los registros aparecerán en esta tabla."
        elif self._busy:
            title = "Consultando registros"
            description = "La tabla se actualizará con los resultados."
        elif not self._has_data:
            title = "Abre un archivo para empezar"
            description = "Selecciona el formato y pulsa Abrir archivo."
        elif self._event_count == 0:
            title = (
                "Los archivos están vacíos"
                if self._source_count > 1
                else "El archivo está vacío"
            )
            description = (
                "Recárgalo o activa el seguimiento para ver las líneas nuevas."
            )
        else:
            title = "Sin coincidencias"
            description = "Prueba con otra búsqueda o limpia los filtros."

        self._empty_title.setText(title)
        self._empty_description.setText(description)
        self._results_stack.setCurrentWidget(self._empty_state)

    def _show_import_progress(self, importing: bool) -> None:
        self._importing = importing
        if importing:
            self._cancel_button.setEnabled(True)
            self._update_progress(0)
        self._progress_row.setVisible(importing)
        self._sync_result_view()

    def _update_progress(self, processed: int) -> None:
        self._progress_label.setText(f"Importando · {processed:,} líneas leídas")

    def _cancel_import(self) -> None:
        self._cancel_button.setEnabled(False)
        self._viewmodel.cancel_import()

    def _finish_import(self, total: int, malformed: int) -> None:
        self._has_data = True
        self._event_count = total
        if self._pending_paths:
            self._reset_filter_controls()
            self._horizontal_scroll = 0
            self._column_schema = ()
            self._manual_widths.clear()
            self._set_sources(self._pending_paths)
            self._pending_paths = ()
        self._status_bar.showMessage(
            f"Eventos importados: {total}. Sin parsear: {malformed}."
        )
        self._sync_buttons()

    def _show_refresh(self, total: int, malformed: int) -> None:
        self._event_count = total
        self._sync_result_view()
        self._status_bar.showMessage(
            f"Archivo actualizado. {total} eventos en total y {malformed} sin parsear."
        )

    def _cancelled(self) -> None:
        self._pending_paths = ()
        self._status_bar.showMessage("Carga cancelada.")

    def _show_error(self, message: str) -> None:
        if self._busy:
            self._pending_paths = ()
        self._status_bar.showMessage(message)

    def closeEvent(self, event: QCloseEvent | None) -> None:
        self._viewmodel.shutdown()
        super().closeEvent(event)
