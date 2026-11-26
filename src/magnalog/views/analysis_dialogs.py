"""Dialogs for inspecting events, filtering by time, and managing profiles."""

import json
from collections.abc import Callable
from html import escape
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFontDatabase
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from magnalog.database.models import LogRecord
from magnalog.models.profiles import LogProfile, ParserSettings
from magnalog.models.timeline import Timeline, TimelineBucket
from magnalog.models.validation import validation_message
from magnalog.viewmodels.log_viewmodel import LogViewModel

from .theme import ThemedComboBox, apply_theme


def _plain_label(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def _dialog_close_buttons(dialog: QDialog) -> QDialogButtonBox:
    buttons = QDialogButtonBox()
    buttons.addButton("Cerrar", QDialogButtonBox.ButtonRole.RejectRole)
    buttons.rejected.connect(dialog.reject)
    return buttons


def _read_only_text(text: str, object_name: str) -> QPlainTextEdit:
    editor = QPlainTextEdit(text)
    editor.setObjectName(object_name)
    editor.setReadOnly(True)
    editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
    editor.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
    return editor


class LogDetailDialog(QDialog):
    def __init__(
        self,
        record: LogRecord,
        context: tuple[tuple[int, str], ...],
        parent: QWidget,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("logDetailDialog")
        self.setWindowTitle("Detalle del evento")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(780, 540)

        layout = QVBoxLayout(self)
        start, end = record.line_number, record.end_line or record.line_number
        title = _plain_label(
            f"Línea {start}" if start == end else f"Líneas {start}–{end}"
        )
        title.setObjectName("panelTitle")
        layout.addWidget(title)
        if record.source:
            source = _plain_label(Path(record.source).name)
            source.setObjectName("detailSourceFile")
            source.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            source.setToolTip(f"<pre>{escape(record.source)}</pre>")
            layout.addWidget(source)
        if record.error:
            error = _plain_label(record.error)
            error.setObjectName("dialogError")
            error.setWordWrap(True)
            layout.addWidget(error)

        tabs = QTabWidget()
        raw = _read_only_text(record.raw, "eventRawText")
        tabs.addTab(raw, "Texto original")
        fields = (
            json.dumps(record.fields, ensure_ascii=False, indent=2)
            if record.fields
            else "Este evento no tiene campos parseados."
        )
        tabs.addTab(_read_only_text(fields, "eventFields"), "Campos")
        context_text = "\n".join(f"{line:>7}  {value}" for line, value in context)
        tabs.addTab(
            _read_only_text(
                context_text or "No hay líneas alrededor de este evento.",
                "eventContext",
            ),
            "Contexto (±10 líneas)",
        )
        layout.addWidget(tabs, stretch=1)

        buttons = _dialog_close_buttons(self)
        copy = buttons.addButton(
            "Copiar texto original", QDialogButtonBox.ButtonRole.ActionRole
        )
        if copy is not None:
            copy.clicked.connect(lambda: self._copy_raw(record.raw))
        layout.addWidget(buttons)
        apply_theme(self)

    @staticmethod
    def _copy_raw(text: str) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)


class TimelineDialog(QDialog):
    def __init__(self, viewmodel: LogViewModel, parent: QWidget) -> None:
        super().__init__(parent)
        self._viewmodel = viewmodel
        self.setObjectName("timelineDialog")
        self.setWindowTitle("Línea de tiempo")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(760, 545)

        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        self._time = ThemedComboBox()
        self._time.setObjectName("timelineTimeField")
        self._time.setAccessibleName("Campo de fecha u hora")
        self._time.addItem("Campo de fecha u hora", None)
        self._level = ThemedComboBox()
        self._level.setObjectName("timelineLevelField")
        self._level.setAccessibleName("Campo de severidad")
        self._level.addItem("Sin campo de severidad", None)
        for combo in (self._time, self._level):
            combo.setMinimumContentsLength(18)
            combo.setSizeAdjustPolicy(
                ThemedComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
            )
            for field in viewmodel.table.columns:
                combo.addItem(field or "(Nombre vacío)", field)
            controls.addWidget(combo, stretch=1)
        if viewmodel.time_field:
            self._time.setCurrentIndex(
                max(0, self._time.findData(viewmodel.time_field))
            )
        if viewmodel.level_field:
            self._level.setCurrentIndex(
                max(0, self._level.findData(viewmodel.level_field))
            )
        self._generate_button = QPushButton("Generar")
        self._generate_button.setObjectName("generateTimeline")
        self._generate_button.setProperty("variant", "primary")
        self._generate_button.clicked.connect(self._generate)
        controls.addWidget(self._generate_button)
        layout.addLayout(controls)
        self._summary = _plain_label("Selecciona el campo de fecha u hora.")
        self._summary.setWordWrap(True)
        self._summary.setObjectName("dialogHint")
        layout.addWidget(self._summary)
        self._chart = QScrollArea()
        self._chart.setObjectName("timelineChart")
        self._chart.setWidgetResizable(True)
        layout.addWidget(self._chart, stretch=1)
        layout.addWidget(_dialog_close_buttons(self))

        self._waiting = False
        self._time.currentIndexChanged.connect(self._sync_controls)
        viewmodel.timeline_ready.connect(self._show_timeline)
        viewmodel.error_occurred.connect(self._show_error)
        self._sync_controls()
        apply_theme(self)

    def _sync_controls(self) -> None:
        self._generate_button.setEnabled(
            not self._waiting and self._time.currentData() is not None
        )
        self._time.setEnabled(not self._waiting)
        self._level.setEnabled(not self._waiting)

    def _generate(self) -> None:
        if (field := self._time.currentData()) is None:
            return
        self._waiting = True
        self._sync_controls()
        self._summary.setText("Calculando la línea de tiempo…")
        self._chart.setEnabled(False)
        self._viewmodel.request_timeline(field, self._level.currentData())

    def _show_error(self, message: str) -> None:
        if self._waiting:
            self._waiting = False
            self._sync_controls()
            self._summary.setText(message)

    def _show_timeline(self, timeline: Timeline) -> None:
        self._waiting = False
        self._sync_controls()
        self._chart.setEnabled(True)
        chart = QWidget()
        chart.setObjectName("timelineCanvas")
        chart.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        grid = QGridLayout(chart)
        grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        grid.setColumnStretch(1, 3)
        self._chart.setWidget(chart)
        if not timeline.buckets:
            self._summary.setText(
                f"Sin fechas válidas. {timeline.invalid} eventos omitidos."
            )
            return

        summary = "Selecciona un intervalo para filtrar los registros."
        if timeline.invalid:
            summary += f" Se omitieron {timeline.invalid} eventos con fecha no válida."
        self._summary.setText(summary)
        grid.addWidget(_plain_label("Inicio (UTC)"), 0, 0)
        grid.addWidget(_plain_label("Eventos"), 0, 2)
        if timeline.level_field is not None:
            grid.setColumnStretch(3, 2)
            grid.addWidget(_plain_label("Severidad"), 0, 3)
        peak = max(bucket.total for bucket in timeline.buckets)
        for row, bucket in enumerate(timeline.buckets, start=1):
            self._add_bucket(grid, row, timeline, bucket, peak)

    def _add_bucket(
        self,
        grid: QGridLayout,
        row: int,
        timeline: Timeline,
        bucket: TimelineBucket,
        peak: int,
    ) -> None:
        interval = QPushButton(bucket.label)
        interval.setAccessibleName(
            f"Filtrar el intervalo {bucket.label} con {bucket.total} eventos"
        )
        interval.clicked.connect(
            lambda: self._select_range(timeline.time_field, bucket)
        )
        grid.addWidget(interval, row, 0)

        bar_button = QPushButton()
        bar_button.setObjectName("timelinePeak")
        bar_button.setProperty("variant", "quiet")
        bar_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        bar_button.setAccessibleName(interval.accessibleName())
        bar_button.clicked.connect(
            lambda: self._select_range(timeline.time_field, bucket)
        )
        bar_layout = QHBoxLayout(bar_button)
        bar_layout.setContentsMargins(6, 0, 6, 0)
        bar = QProgressBar()
        bar.setRange(0, max(1, peak))
        bar.setValue(bucket.total)
        bar.setTextVisible(False)
        bar.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        bar_layout.addWidget(bar)
        grid.addWidget(bar_button, row, 1)
        grid.addWidget(
            _plain_label(str(bucket.total)), row, 2, Qt.AlignmentFlag.AlignRight
        )
        if timeline.level_field is not None and bucket.counts:
            counts = " · ".join(f"{level} {count}" for level, count in bucket.counts)
            breakdown = _plain_label(counts)
            breakdown.setSizePolicy(
                QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
            )
            breakdown.setToolTip(f"<pre>{escape(counts)}</pre>")
            grid.addWidget(breakdown, row, 3)

    def _select_range(self, time_field: str, bucket: TimelineBucket) -> None:
        self._viewmodel.apply_time_range(time_field, bucket.start, bucket.end)
        self.accept()


class ProfilesDialog(QDialog):
    def __init__(
        self,
        viewmodel: LogViewModel,
        parser_settings: Callable[[], ParserSettings],
        apply_profile: Callable[[LogProfile], None],
        parent: QWidget,
    ) -> None:
        super().__init__(parent)
        self._viewmodel = viewmodel
        self._parser_settings = parser_settings
        self._apply_profile = apply_profile
        self.setObjectName("profilesDialog")
        self.setWindowTitle("Perfiles de lectura")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(490, 380)

        layout = QVBoxLayout(self)
        self._profiles_list = QListWidget()
        self._profiles_list.setObjectName("profilesList")
        self._profiles_list.setAccessibleName("Perfiles guardados")
        self._profiles_list.currentRowChanged.connect(self._sync_selection)
        self._profiles_list.itemDoubleClicked.connect(self._apply_selected)
        layout.addWidget(self._profiles_list, stretch=1)

        self._apply_button = QPushButton("Aplicar perfil")
        self._apply_button.setObjectName("applyProfile")
        self._apply_button.clicked.connect(self._apply_selected)
        self._delete_button = QPushButton("Eliminar perfil")
        self._delete_button.setObjectName("deleteProfile")
        self._delete_button.clicked.connect(self._delete_selected)
        actions = QHBoxLayout()
        actions.addWidget(self._apply_button)
        actions.addWidget(self._delete_button)
        actions.addStretch()
        layout.addLayout(actions)

        self._name = QLineEdit()
        self._name.setObjectName("profileName")
        self._name.setPlaceholderText("Nombre del perfil")
        self._name.returnPressed.connect(self._save_current)
        save = QPushButton("Guardar configuración actual")
        save.setObjectName("saveProfile")
        save.setProperty("variant", "primary")
        save.clicked.connect(self._save_current)
        name_row = QFormLayout()
        name_row.addRow("&Nombre", self._name)
        layout.addLayout(name_row)
        layout.addWidget(save)

        self._feedback = _plain_label()
        self._feedback.setWordWrap(True)
        self._feedback.setObjectName("dialogHint")
        layout.addWidget(self._feedback)
        layout.addWidget(_dialog_close_buttons(self))

        self._profiles: tuple[LogProfile, ...] = ()
        viewmodel.profiles_changed.connect(self._set_profiles)
        viewmodel.error_occurred.connect(self._feedback.setText)
        self._set_profiles(())
        if profiles := viewmodel.profiles:
            self._set_profiles(profiles)
        apply_theme(self)

    def _set_profiles(self, profiles: tuple[LogProfile, ...]) -> None:
        self._profiles = profiles
        self._profiles_list.clear()
        self._profiles_list.addItems([profile.name for profile in profiles])
        self._sync_selection(self._profiles_list.currentRow())
        self._feedback.setText(
            "Perfiles guardados." if profiles else "Todavía no hay perfiles guardados."
        )

    def _sync_selection(self, row: int) -> None:
        self._apply_button.setEnabled(row >= 0)
        self._delete_button.setEnabled(row >= 0)
        if row >= 0:
            self._name.setText(self._profiles[row].name)

    def _save_current(self) -> None:
        try:
            parser = self._parser_settings()
        except ValueError as error:
            self._feedback.setText(validation_message(error))
            return
        self._viewmodel.save_profile(self._name.text(), parser)

    def _apply_selected(self) -> None:
        row = self._profiles_list.currentRow()
        if row >= 0:
            self._apply_profile(self._profiles[row])
            self.accept()

    def _delete_selected(self) -> None:
        row = self._profiles_list.currentRow()
        if row >= 0:
            self._viewmodel.delete_profile(self._profiles[row].name)
