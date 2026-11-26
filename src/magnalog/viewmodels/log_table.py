"""Qt table model for one page of log records."""

import json
from html import escape
from pathlib import Path

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, QObject, Qt
from PyQt6.QtGui import QBrush, QColor

from magnalog.database.models import LogPage, LogRecord
from magnalog.models.highlighting import HighlightRule, matching_rule

_TOOLTIP_LIMIT = 4096


def _highlight_brushes(color: str) -> tuple[QBrush, QBrush]:
    background = QColor(color)
    rgb = (background.redF(), background.greenF(), background.blueF())
    linear = tuple(
        channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4
        for channel in rgb
    )
    luminance = sum(
        channel * weight
        for channel, weight in zip(linear, (0.2126, 0.7152, 0.0722), strict=True)
    )
    foreground = Qt.GlobalColor.black if luminance >= 0.179 else Qt.GlobalColor.white
    return QBrush(background), QBrush(foreground)


class LogTableModel(QAbstractTableModel):
    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._page = LogPage((), (), 0)
        self._highlight_rules: tuple[HighlightRule, ...] = ()
        self._row_brushes: tuple[tuple[QBrush, QBrush] | None, ...] = ()
        self._bookmarked_records: set[tuple[str | None, int, str]] = set()

    @property
    def columns(self) -> tuple[str, ...]:
        return self._page.columns

    @property
    def has_source_column(self) -> bool:
        return len(self._page.sources) > 1

    def field_at(self, section: int) -> str | None:
        index = section - 1 - self.has_source_column
        if 0 <= index < len(self.columns):
            return self.columns[index]
        return None

    def record_at(self, row: int) -> LogRecord | None:
        if 0 <= row < len(self._page.records):
            return self._page.records[row]
        return None

    def set_page(self, page: LogPage) -> None:
        self.beginResetModel()
        self._page = page
        self._match_highlights()
        self.endResetModel()

    def set_bookmarked_records(self, records: tuple[LogRecord, ...]) -> None:
        self._bookmarked_records = {
            (item.source, item.line_number, item.raw) for item in records
        }
        if self._page.records:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(self.rowCount() - 1, 0),
                [Qt.ItemDataRole.DisplayRole],
            )

    def set_highlight_rules(self, rules: tuple[HighlightRule, ...]) -> None:
        if self._highlight_rules == rules:
            return
        self._highlight_rules = rules
        self._match_highlights()
        if self._page.records:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(self.rowCount() - 1, self.columnCount() - 1),
                [Qt.ItemDataRole.BackgroundRole, Qt.ItemDataRole.ForegroundRole],
            )

    def _match_highlights(self) -> None:
        if not self._highlight_rules:
            self._row_brushes = ()
            return
        brushes = {
            color: _highlight_brushes(color)
            for color in {rule.color for rule in self._highlight_rules}
        }
        matches = (
            matching_rule(record.raw, self._highlight_rules)
            for record in self._page.records
        )
        self._row_brushes = tuple(
            brushes[rule.color] if rule else None for rule in matches
        )

    def rowCount(self, parent: QModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self._page.records)

    def columnCount(self, parent: QModelIndex | None = None) -> int:
        if parent is not None and parent.isValid():
            return 0
        return len(self.columns) + 3 + self.has_source_column

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> str | None:
        if (
            orientation != Qt.Orientation.Horizontal
            or role != Qt.ItemDataRole.DisplayRole
        ):
            return None
        if section == 0:
            return "Línea"
        if section == 1 and self.has_source_column:
            return "Origen"
        if section == self.columnCount() - 2:
            return "Error de parseo"
        if section == self.columnCount() - 1:
            return "Texto original"
        return self.field_at(section)

    def data(
        self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole
    ) -> str | int | QBrush | None:
        if not index.isValid():
            return None
        record = self.record_at(index.row())
        if record is None:
            return None
        if role in (Qt.ItemDataRole.BackgroundRole, Qt.ItemDataRole.ForegroundRole):
            colors = self._row_brushes[index.row()] if self._row_brushes else None
            if colors is None:
                return None
            background, foreground = colors
            return background if role == Qt.ItemDataRole.BackgroundRole else foreground
        if role not in (
            Qt.ItemDataRole.DisplayRole,
            Qt.ItemDataRole.ToolTipRole,
        ):
            return None

        column = index.column()
        last_line = record.end_line or record.line_number
        if column == 0:
            value: str | int = (
                f"{record.line_number}–{last_line}"
                if last_line > record.line_number
                else record.line_number
            )
            if (
                role == Qt.ItemDataRole.DisplayRole
                and (record.source, record.line_number, record.raw)
                in self._bookmarked_records
            ):
                value = f"★ {value}"
        elif column == 1 and self.has_source_column:
            value = record.source or ""
            if value and role == Qt.ItemDataRole.DisplayRole:
                value = Path(value).name
        elif (field_name := self.field_at(column)) is not None:
            field = record.fields.get(field_name, "")
            value = (
                field
                if isinstance(field, str)
                else json.dumps(field, ensure_ascii=False)
            )
        elif column == self.columnCount() - 2:
            value = record.error or ""
        else:
            value = record.raw
            if role == Qt.ItemDataRole.DisplayRole and last_line > record.line_number:
                header = value.partition("\n")[0]
                value = f"{header}  (+{last_line - record.line_number})"

        if role == Qt.ItemDataRole.ToolTipRole and value != "":
            preview = str(value)
            if len(preview) > _TOOLTIP_LIMIT:
                preview = (
                    preview[:_TOOLTIP_LIMIT]
                    + "…\nAbre Detalle para ver el registro completo."
                )
            return f'<div style="white-space: pre-wrap">{escape(preview)}</div>'
        return value
