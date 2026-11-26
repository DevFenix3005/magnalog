"""File and database operations executed on the ViewModel's worker thread."""

from collections.abc import Callable, Iterable
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from threading import Event
from typing import Literal

from PyQt6.QtCore import QObject, QThread, pyqtSignal, pyqtSlot

from magnalog.database.connection import SQLiteError
from magnalog.database.models import LogFilters, LogPage, LogRecord
from magnalog.database.repositories import LogRepository, LogWorkspace
from magnalog.models.export import export_records
from magnalog.models.investigation import Bookmark, group_exceptions
from magnalog.models.operations import OperationCancelled
from magnalog.models.profiles import ParserSettings
from magnalog.models.timeline import build_timeline

PAGE_SIZE = 200


@dataclass(frozen=True, slots=True)
class LogSource:
    paths: tuple[str, ...]
    settings: ParserSettings


@dataclass(frozen=True, slots=True)
class ImportRequest:
    source: LogSource
    filters: LogFilters
    cancelled: Event
    time_field: str | None = None


class LogWorker(QObject):
    imported = pyqtSignal(object, arguments=["result"])
    queried = pyqtSignal(
        object, object, int, bool, arguments=["page", "filters", "offset", "last_page"]
    )
    preview = pyqtSignal(object, arguments=["page"])
    refreshed = pyqtSignal(
        object, object, object, arguments=["result", "page", "filters"]
    )
    refresh_failed = pyqtSignal(str, arguments=["message"])
    failed = pyqtSignal(str, arguments=["message"])
    cancelled = pyqtSignal(arguments=[])
    progress = pyqtSignal(int, arguments=["count"])
    detail_ready = pyqtSignal(object, object, arguments=["record", "context"])
    timeline_ready = pyqtSignal(object, arguments=["timeline"])
    exception_groups_ready = pyqtSignal(object, arguments=["groups"])
    exported = pyqtSignal(int, str, arguments=["count", "path"])

    def __init__(
        self, following: Event, repository_factory: Callable[[], LogRepository]
    ) -> None:
        super().__init__()
        self._workspace = LogWorkspace(repository_factory)
        self._following = following

    @pyqtSlot(object)
    def load(self, request: ImportRequest) -> None:
        try:
            settings = request.source.settings
            result = self._workspace.import_files(
                request.source.paths,
                settings.build_parser(),
                time_field=request.time_field,
                event_start=settings.event_start,
                cancelled=request.cancelled.is_set,
                on_progress=self.progress.emit,
                on_preview=self.preview.emit,
                preview_enabled=self._following.is_set,
                preview_filters=request.filters,
                preview_limit=PAGE_SIZE,
            )
        except OperationCancelled:
            self.cancelled.emit()
        except UnicodeError:
            self.failed.emit("El archivo no está codificado en UTF-8.")
        except (OSError, SQLiteError, ValueError) as exc:
            self.failed.emit(f"No se pudo importar el archivo. {exc}")
        else:
            self.imported.emit(result)

    def _select_page(
        self, filters: LogFilters, offset: int, last_page: bool
    ) -> tuple[LogPage, LogFilters]:
        repository = self._workspace
        cancelled: Callable[[], bool] = QThread.currentThread().isInterruptionRequested
        page = repository.query(
            filters,
            offset=offset,
            limit=PAGE_SIZE,
            cancelled=cancelled,
            last_page=last_page,
        )
        current_filters = filters
        if filters.field is not None and filters.field not in page.columns:
            current_filters = replace(current_filters, field=None, value="")
        if filters.time_field is not None and filters.time_field not in page.columns:
            current_filters = replace(
                current_filters, time_field=None, time_start=None, time_end=None
            )
        if current_filters != filters:
            page = repository.query(
                current_filters,
                offset=offset,
                limit=PAGE_SIZE,
                cancelled=cancelled,
                last_page=last_page,
            )
        return page, current_filters

    @pyqtSlot(object, int, bool)
    def query(self, filters: LogFilters, offset: int, last_page: bool) -> None:
        try:
            page, filters = self._select_page(filters, offset, last_page)
        except OperationCancelled:
            self.cancelled.emit()
        except (SQLiteError, ValueError) as exc:
            self.failed.emit(f"No se pudieron consultar los registros. {exc}")
        else:
            self.queried.emit(page, filters, offset, last_page)

    @pyqtSlot(object)
    def refresh(self, filters: LogFilters) -> None:
        try:
            result = self._workspace.refresh_file(
                cancelled=QThread.currentThread().isInterruptionRequested,
            )
            if result is None:
                self.refreshed.emit(None, None, filters)
                return
            page, filters = self._select_page(filters, 0, last_page=True)
        except (OperationCancelled, FileNotFoundError):
            self.refreshed.emit(None, None, filters)
        except UnicodeError:
            self.refresh_failed.emit("El archivo no está codificado en UTF-8.")
        except (OSError, SQLiteError, ValueError) as exc:
            self.refresh_failed.emit(f"No se pudo seguir el archivo. {exc}")
        else:
            self.refreshed.emit(result, page, filters)

    @pyqtSlot(object)
    def detail(self, record: LogRecord) -> None:
        try:
            context = self._workspace.record_context(
                record, cancelled=QThread.currentThread().isInterruptionRequested
            )
        except OperationCancelled:
            self.cancelled.emit()
        except (SQLiteError, ValueError) as exc:
            self.failed.emit(f"No se pudo consultar el contexto del registro. {exc}")
        else:
            self.detail_ready.emit(record, context)

    @pyqtSlot(object, str, object)
    def timeline(
        self, filters: LogFilters, time_field: str, level_field: str | None
    ) -> None:
        try:
            cancelled: Callable[[], bool] = (
                QThread.currentThread().isInterruptionRequested
            )
            repository = self._workspace
            with closing(
                repository.iter_matching(filters, cancelled=cancelled)
            ) as records:
                result = build_timeline(
                    records, time_field, level_field, cancelled=cancelled
                )
        except OperationCancelled:
            self.cancelled.emit()
        except (SQLiteError, ValueError) as exc:
            self.failed.emit(f"No se pudo generar la línea de tiempo. {exc}")
        else:
            self.timeline_ready.emit(result)

    @pyqtSlot(object, object)
    def exception_groups(self, filters: LogFilters, time_field: str | None) -> None:
        try:
            cancelled: Callable[[], bool] = (
                QThread.currentThread().isInterruptionRequested
            )
            with closing(
                self._workspace.iter_matching(filters, cancelled=cancelled)
            ) as records:
                groups = group_exceptions(records, time_field, cancelled=cancelled)
        except OperationCancelled:
            self.cancelled.emit()
        except (SQLiteError, ValueError) as exc:
            self.failed.emit(f"No se pudieron agrupar las excepciones. {exc}")
        else:
            self.exception_groups_ready.emit(groups)

    @pyqtSlot(str, str, object, object)
    def export(
        self,
        path: str,
        format: Literal["csv", "ndjson"],
        filters: LogFilters | None,
        bookmarks: tuple[Bookmark, ...],
    ) -> None:
        try:
            cancelled: Callable[[], bool] = (
                QThread.currentThread().isInterruptionRequested
            )
            repository = self._workspace
            origins = (
                *repository.sources,
                *(item.record.source for item in bookmarks if item.record.source),
            )
            destination = _export_destination(path, origins)
            if filters is None:
                records = tuple(
                    replace(item.record, note=item.note) for item in bookmarks
                )
                columns = tuple(
                    dict.fromkeys(name for record in records for name in record.fields)
                )
                count = export_records(
                    destination,
                    format,
                    columns,
                    records,
                    include_source=True,
                    include_note=True,
                    cancelled=cancelled,
                )
            else:
                with closing(
                    repository.iter_matching(filters, cancelled=cancelled)
                ) as matches:
                    count = export_records(
                        destination,
                        format,
                        repository.columns,
                        matches,
                        include_source=len(repository.sources) > 1,
                        cancelled=cancelled,
                    )
        except OperationCancelled:
            self.cancelled.emit()
        except (OSError, RuntimeError, SQLiteError, ValueError) as exc:
            self.failed.emit(f"No se pudieron exportar los registros. {exc}")
        else:
            self.exported.emit(count, path)

    @pyqtSlot()
    def close(self) -> None:
        try:
            self._workspace.close()
        finally:
            QThread.currentThread().quit()


def _export_destination(path: str, sources: Iterable[str]) -> Path:
    destination = Path(path).resolve()
    for source in set(sources):
        origin = Path(source).resolve()
        if destination == origin or (
            destination.exists() and origin.exists() and destination.samefile(origin)
        ):
            raise ValueError(
                "Elige un destino distinto de los archivos de logs originales."
            )
    return destination
