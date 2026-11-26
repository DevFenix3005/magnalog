"""Coordinate imports and queries without doing file or database work on the GUI thread."""

from collections.abc import Callable
from dataclasses import replace
from threading import Event
from typing import Literal

from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSignal, pyqtSlot

from magnalog.database.models import ImportResult, LogFilters, LogPage, LogRecord
from magnalog.database.repositories import LogRepository
from magnalog.models.highlighting import HighlightRule
from magnalog.models.investigation import (
    Bookmark,
    FilterGroup,
    SavedSearch,
    SavedSearchStore,
    correlation_term,
)
from magnalog.models.investigation import (
    ExceptionGroup as LogExceptionGroup,
)
from magnalog.models.profiles import LogProfile, ParserSettings, ProfileStore
from magnalog.models.timeline import Timeline
from magnalog.models.validation import validation_message

from .log_table import LogTableModel
from .log_worker import PAGE_SIZE, ImportRequest, LogSource, LogWorker

_FOLLOW_INTERVAL_MS = 650


class LogViewModel(QObject):
    busy_changed = pyqtSignal(bool, arguments=["busy"])
    importing_changed = pyqtSignal(bool, arguments=["importing"])
    progress_changed = pyqtSignal(int, arguments=["count"])
    import_finished = pyqtSignal(int, int, arguments=["total", "malformed"])
    error_occurred = pyqtSignal(str, arguments=["message"])
    import_cancelled = pyqtSignal(arguments=[])
    columns_changed = pyqtSignal(object, arguments=["columns"])
    page_changed = pyqtSignal(int, int, int, arguments=["first", "last", "total"])
    following_changed = pyqtSignal(bool, arguments=["enabled"])
    follow_view_requested = pyqtSignal(arguments=[])
    follow_refreshed = pyqtSignal(int, int, arguments=["total", "malformed"])
    detail_ready = pyqtSignal(object, object, arguments=["record", "context"])
    timeline_ready = pyqtSignal(object, arguments=["timeline"])
    time_range_changed = pyqtSignal(object, arguments=["range"])
    export_finished = pyqtSignal(int, str, arguments=["count", "path"])
    profiles_changed = pyqtSignal(object, arguments=["profiles"])
    sources_changed = pyqtSignal(object, arguments=["sources"])
    exception_groups_ready = pyqtSignal(object, arguments=["groups"])
    investigation_filters_changed = pyqtSignal(
        object, object, arguments=["groups", "exception_key"]
    )
    correlation_applied = pyqtSignal(str, arguments=["term"])
    saved_searches_changed = pyqtSignal(object, arguments=["searches"])
    bookmarks_changed = pyqtSignal(object, arguments=["bookmarks"])

    _load_requested = pyqtSignal(object, arguments=["request"])
    _query_requested = pyqtSignal(
        object, int, bool, arguments=["filters", "offset", "last_page"]
    )
    _refresh_requested = pyqtSignal(object, arguments=["filters"])
    _detail_requested = pyqtSignal(object, arguments=["record"])
    _timeline_requested = pyqtSignal(
        object, str, object, arguments=["filters", "time_field", "level_field"]
    )
    _export_requested = pyqtSignal(
        str, str, object, object, arguments=["path", "format", "filters", "bookmarks"]
    )
    _exception_groups_requested = pyqtSignal(
        object, object, arguments=["filters", "time_field"]
    )
    _close_requested = pyqtSignal(arguments=[])

    def __init__(
        self,
        profile_store: ProfileStore,
        *,
        repository_factory: Callable[[], LogRepository] = LogRepository,
        saved_search_store: SavedSearchStore | None = None,
    ) -> None:
        super().__init__()
        self.table = LogTableModel(self)
        self._busy = False
        self._closed = False
        self._source: LogSource | None = None
        self._pending_import: ImportRequest | None = None
        self._filters = LogFilters()
        self._offset = 0
        self._page = LogPage((), (), 0)
        self._previewing = False
        self._highlight_rules: tuple[HighlightRule, ...] = ()
        self._following = Event()
        self._refreshing = False
        self._jump_pending = False
        self._last_follow_error = ""
        self._time_field = ""
        self._level_field = ""
        self._profile_store = profile_store
        self._search_store = saved_search_store or SavedSearchStore(
            profile_store.path.with_name("searches.json")
        )
        self._bookmarks: list[Bookmark] = []

        self._follow_timer = QTimer(self)
        self._follow_timer.setInterval(_FOLLOW_INTERVAL_MS)
        self._follow_timer.timeout.connect(self._poll_file)

        self._thread = QThread(self)
        self._worker = LogWorker(self._following, repository_factory)
        self._worker.moveToThread(self._thread)
        self._thread.finished.connect(self._worker.deleteLater)
        self._load_requested.connect(self._worker.load)
        self._query_requested.connect(self._worker.query)
        self._refresh_requested.connect(self._worker.refresh)
        self._detail_requested.connect(self._worker.detail)
        self._timeline_requested.connect(self._worker.timeline)
        self._export_requested.connect(self._worker.export)
        self._exception_groups_requested.connect(self._worker.exception_groups)
        self._close_requested.connect(self._worker.close)
        self._worker.progress.connect(self._report_progress)
        self._worker.imported.connect(self._on_imported)
        self._worker.queried.connect(self._on_queried)
        self._worker.preview.connect(self._on_preview)
        self._worker.refreshed.connect(self._on_refreshed)
        self._worker.refresh_failed.connect(self._on_refresh_error)
        self._worker.detail_ready.connect(self._on_detail)
        self._worker.timeline_ready.connect(self._on_timeline)
        self._worker.exception_groups_ready.connect(self._on_exception_groups)
        self._worker.exported.connect(self._on_export)
        self._worker.failed.connect(self._on_error)
        self._worker.cancelled.connect(self._on_cancelled)
        self._thread.start()

    def load_file(
        self,
        path: str,
        *,
        settings: ParserSettings | None = None,
        strategy: str = "delimiter",
        pattern: str = "",
        delimiter: str = " ",
        fields: str = "",
        event_start: str = "",
    ) -> None:
        if self._busy or self._closed:
            return
        if settings is None:
            try:
                settings = ParserSettings(
                    strategy, pattern, delimiter, fields, event_start
                )
            except ValueError as error:
                self.error_occurred.emit(
                    f"No se pudo importar el archivo. {validation_message(error)}"
                )
                return
        self.load_files((path,), settings=settings)

    def load_files(self, paths: tuple[str, ...], *, settings: ParserSettings) -> None:
        if paths and not self._busy and not self._closed:
            self._start_import(LogSource(paths, settings), LogFilters())

    @property
    def sources(self) -> tuple[str, ...]:
        return self._page.sources

    def reload_file(
        self,
        *,
        settings: ParserSettings | None = None,
        strategy: str | None = None,
        pattern: str = "",
        delimiter: str = " ",
        fields: str = "",
        event_start: str = "",
    ) -> None:
        if self._source is None or self._busy or self._closed:
            return
        source = self._source
        if settings is None and strategy is not None:
            try:
                settings = ParserSettings(
                    strategy, pattern, delimiter, fields, event_start
                )
            except ValueError as error:
                self.error_occurred.emit(
                    f"No se pudo recargar el archivo. {validation_message(error)}"
                )
                return
        if settings is not None:
            source = replace(source, settings=settings)
        self._start_import(source, self._filters)

    def _start_import(self, source: LogSource, filters: LogFilters) -> None:
        request = ImportRequest(source, filters, Event(), self._time_field or None)
        self._pending_import = request
        self._set_busy(True)
        self.importing_changed.emit(True)
        self._load_requested.emit(request)

    def cancel_import(self) -> None:
        if self._pending_import is not None:
            self._pending_import.cancelled.set()

    @property
    def following(self) -> bool:
        return self._following.is_set()

    def set_following(self, enabled: bool) -> None:
        if self._closed or self.following == enabled:
            return
        self._last_follow_error = ""
        if enabled:
            self._following.set()
            self._jump_pending = True
            self._follow_timer.start()
            self._poll_file()
        else:
            self._following.clear()
            self._jump_pending = False
            self._follow_timer.stop()
            self._restore_preview()
        self.following_changed.emit(enabled)

    @property
    def highlight_rules(self) -> tuple[HighlightRule, ...]:
        return self._highlight_rules

    def set_highlight_rules(self, rules: tuple[HighlightRule, ...]) -> None:
        self._highlight_rules = rules
        self.table.set_highlight_rules(rules)

    @property
    def time_field(self) -> str:
        return self._time_field

    @property
    def level_field(self) -> str:
        return self._level_field

    @property
    def profiles(self) -> tuple[LogProfile, ...]:
        try:
            return self._profile_store.load()
        except (OSError, TypeError, ValueError) as error:
            self.error_occurred.emit(
                f"No se pudieron leer los perfiles. {validation_message(error)}"
            )
            return ()

    def save_profile(self, name: str, parser: ParserSettings) -> None:
        try:
            profile = LogProfile(
                name, parser, self.highlight_rules, self.time_field, self.level_field
            )
            profiles = tuple(
                item
                for item in self._profile_store.load()
                if item.name.casefold() != profile.name.casefold()
            )
            profiles = tuple(
                sorted((*profiles, profile), key=lambda item: item.name.casefold())
            )
            self._profile_store.save(profiles)
        except (OSError, TypeError, ValueError) as error:
            self.error_occurred.emit(
                f"No se pudo guardar el perfil. {validation_message(error)}"
            )
        else:
            self.profiles_changed.emit(profiles)

    def delete_profile(self, name: str) -> None:
        try:
            profiles = tuple(
                item
                for item in self._profile_store.load()
                if item.name.casefold() != name.casefold()
            )
            self._profile_store.save(profiles)
        except (OSError, TypeError, ValueError) as error:
            self.error_occurred.emit(
                f"No se pudo eliminar el perfil. {validation_message(error)}"
            )
        else:
            self.profiles_changed.emit(profiles)

    def apply_profile(self, profile: LogProfile) -> None:
        self.set_highlight_rules(profile.highlights)
        self._time_field, self._level_field = profile.time_field, profile.level_field

    def set_filters(
        self,
        text: str,
        field: str | None,
        value: str,
        status: Literal["all", "parsed", "malformed"],
    ) -> None:
        self._request_page(
            replace(
                self._filters,
                text=text,
                field=field,
                value=value,
                status=status,
                correlation=self._filters.correlation
                if text == self._filters.text
                else None,
            ),
            0,
            last_page=self.following,
        )

    def clear_filters(self) -> None:
        self._request_page(LogFilters(), 0, last_page=self.following)

    @property
    def filter_groups(self) -> tuple[FilterGroup, ...]:
        return self._filters.groups

    def set_filter_groups(self, groups: tuple[FilterGroup, ...]) -> None:
        self._request_page(
            replace(self._filters, groups=groups), 0, last_page=self.following
        )

    @property
    def saved_searches(self) -> tuple[SavedSearch, ...]:
        try:
            return self._search_store.load()
        except (OSError, ValueError) as error:
            self.error_occurred.emit(
                f"No se pudieron leer las búsquedas. {validation_message(error)}"
            )
            return ()

    def save_search(self, name: str, groups: tuple[FilterGroup, ...]) -> None:
        try:
            search = SavedSearch(name, groups)
        except ValueError as error:
            self.error_occurred.emit(validation_message(error))
            return
        self._update_saved_searches(search.name, search)

    def delete_search(self, name: str) -> None:
        self._update_saved_searches(name, None)

    def _update_saved_searches(self, name: str, search: SavedSearch | None) -> None:
        try:
            searches = [
                item
                for item in self._search_store.load()
                if item.name.casefold() != name.casefold()
            ]
            if search is not None:
                searches.append(search)
            result = tuple(sorted(searches, key=lambda item: item.name.casefold()))
            self._search_store.save(result)
        except (OSError, ValueError) as error:
            self.error_occurred.emit(
                f"No se pudieron guardar las búsquedas. {validation_message(error)}"
            )
        else:
            self.saved_searches_changed.emit(result)

    def request_exception_groups(self) -> None:
        if self._busy or self._closed or self._source is None:
            return
        self._set_busy(True)
        self._exception_groups_requested.emit(
            replace(self._filters, exception_key=None), self._time_field or None
        )

    def apply_exception_group(self, key: str) -> None:
        self._request_page(
            replace(self._filters, exception_key=key), 0, last_page=self.following
        )

    def clear_exception_group(self) -> None:
        self._request_page(
            replace(self._filters, exception_key=None), 0, last_page=self.following
        )

    def correlate(self, row: int, column: int) -> None:
        record = self.table.record_at(row)
        if record is None or self._busy or self._closed:
            return
        term = correlation_term(record, self.table.field_at(column))
        if term is None:
            self.error_occurred.emit(
                "No encontré un ID de solicitud, traza o pedido en el evento."
            )
            return
        self.correlation_applied.emit(term)
        self._request_page(LogFilters(text=term, correlation=term), 0)

    @property
    def bookmarks(self) -> tuple[Bookmark, ...]:
        return tuple(self._bookmarks)

    def bookmark_note(self, row: int) -> str | None:
        record = self.table.record_at(row)
        return next(
            (item.note for item in self._bookmarks if item.record == record), None
        )

    def set_bookmark(self, row: int, note: str) -> None:
        record = self.table.record_at(row)
        if record is not None:
            self.save_bookmark(record, note)

    def save_bookmark(self, record: LogRecord, note: str) -> None:
        if self._closed:
            return
        for index, item in enumerate(self._bookmarks):
            if item.record == record:
                self.edit_bookmark(index, note)
                return
        self._bookmarks.append(Bookmark(record, note.strip()))
        self._publish_bookmarks()

    def edit_bookmark(self, index: int, note: str) -> None:
        if 0 <= index < len(self._bookmarks):
            self._bookmarks[index] = replace(self._bookmarks[index], note=note.strip())
            self._publish_bookmarks()

    def remove_bookmark(self, index: int) -> None:
        if 0 <= index < len(self._bookmarks):
            self._bookmarks.pop(index)
            self._publish_bookmarks()

    def _publish_bookmarks(self) -> None:
        self.table.set_bookmarked_records(
            tuple(item.record for item in self._bookmarks)
        )
        self.bookmarks_changed.emit(self.bookmarks)

    def open_bookmark(self, index: int) -> None:
        if 0 <= index < len(self._bookmarks) and not self._busy and not self._closed:
            self._set_busy(True)
            self._detail_requested.emit(self._bookmarks[index].record)

    def apply_time_range(self, time_field: str, start: int, end: int) -> None:
        filters = replace(
            self._filters, time_field=time_field, time_start=start, time_end=end
        )
        self._request_page(filters, 0, last_page=self.following)

    def clear_time_range(self) -> None:
        self._request_page(_without_time(self._filters), 0, last_page=self.following)

    def request_detail(self, row: int) -> None:
        record = self.table.record_at(row)
        if record is None or self._busy or self._closed or self._source is None:
            return
        self._set_busy(True)
        self._detail_requested.emit(record)

    def request_timeline(self, time_field: str, level_field: str | None) -> None:
        if self._busy or self._closed or self._source is None:
            return
        self._set_busy(True)
        self._timeline_requested.emit(
            _without_time(self._filters), time_field, level_field
        )

    def export_results(self, path: str, format: Literal["csv", "ndjson"]) -> None:
        if self._busy or self._closed or self._source is None:
            return
        self._set_busy(True)
        self._export_requested.emit(path, format, self._filters, ())

    def export_bookmarks(self, path: str, format: Literal["csv", "ndjson"]) -> None:
        if self._busy or self._closed or not self._bookmarks:
            return
        self._set_busy(True)
        self._export_requested.emit(path, format, None, self.bookmarks)

    def next_page(self) -> None:
        offset = self._offset + PAGE_SIZE
        if offset < self._page.total:
            self._request_page(self._filters, offset)

    def previous_page(self) -> None:
        if self._offset:
            self._request_page(self._filters, self._offset - PAGE_SIZE)

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._follow_timer.stop()
        self.cancel_import()
        self._thread.requestInterruption()
        self._close_requested.emit()
        self._thread.wait()

    def _request_page(
        self, filters: LogFilters, offset: int, *, last_page: bool = False
    ) -> None:
        if self._busy or self._closed:
            return
        self._set_busy(True)
        self._query_requested.emit(filters, offset, last_page)

    @pyqtSlot()
    def _poll_file(self) -> None:
        if not self.following or self._busy or self._refreshing or self._source is None:
            return
        if self._jump_pending:
            self._jump_pending = False
            self._request_page(self._filters, 0, last_page=True)
            return
        self._refreshing = True
        self._refresh_requested.emit(self._filters)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.busy_changed.emit(busy)

    def _end_import(self) -> None:
        if self._pending_import is not None:
            self._pending_import = None
            self.importing_changed.emit(False)

    def _restore_preview(self) -> None:
        if self._previewing:
            self._previewing = False
            self._render_page(self._page, self._offset)

    @pyqtSlot(int)
    def _report_progress(self, count: int) -> None:
        if not self._closed:
            self.progress_changed.emit(count)

    @pyqtSlot(object)
    def _on_imported(self, result: ImportResult) -> None:
        if self._closed or self._pending_import is None:
            return
        self._source = self._pending_import.source
        filters = self._pending_import.filters
        self._end_import()
        self._jump_pending = False
        self._show_page(LogPage((), self._page.columns, 0, self.sources), filters, 0)
        self._query_requested.emit(filters, 0, self.following)
        self.import_finished.emit(result.total, result.malformed)

    @pyqtSlot(object, object, int, bool)
    def _on_queried(
        self, page: LogPage, filters: LogFilters, offset: int, last_page: bool
    ) -> None:
        if not self._closed:
            if last_page:
                offset = _last_offset(page)
            self._show_page(page, filters, offset)
            if last_page and self.following:
                self._jump_pending = False
                self.follow_view_requested.emit()
            self._set_busy(False)

    @pyqtSlot(object)
    def _on_preview(self, page: LogPage) -> None:
        request = self._pending_import
        if (
            not self._closed
            and self.following
            and request is not None
            and not request.cancelled.is_set()
        ):
            self._previewing = True
            self._render_page(page, _last_offset(page))
            self.follow_view_requested.emit()

    @pyqtSlot(object, object, object)
    def _on_refreshed(
        self, result: ImportResult | None, page: LogPage | None, filters: LogFilters
    ) -> None:
        self._refreshing = False
        self._last_follow_error = ""
        if self._closed or not self.following or result is None or page is None:
            return
        self._show_page(page, filters, _last_offset(page))
        self.follow_view_requested.emit()
        self.follow_refreshed.emit(result.total, result.malformed)

    @pyqtSlot(str)
    def _on_refresh_error(self, message: str) -> None:
        self._refreshing = False
        if (
            not self._closed
            and not self._busy
            and self.following
            and message != self._last_follow_error
        ):
            self._last_follow_error = message
            self.error_occurred.emit(message)

    def _show_page(self, page: LogPage, filters: LogFilters, offset: int) -> None:
        columns_changed = page.columns != self._page.columns
        sources_changed = page.sources != self._page.sources
        range_changed = _time_range(filters) != _time_range(self._filters)
        investigation_changed = (filters.groups, filters.exception_key) != (
            self._filters.groups,
            self._filters.exception_key,
        )
        self._filters, self._offset, self._page = filters, offset, page
        self._previewing = False
        if columns_changed:
            self.columns_changed.emit(page.columns)
        if sources_changed:
            self.sources_changed.emit(page.sources)
        if range_changed:
            self.time_range_changed.emit(_time_range(filters))
        if investigation_changed:
            self.investigation_filters_changed.emit(
                filters.groups, filters.exception_key
            )
        self._render_page(page, offset)

    def _render_page(self, page: LogPage, offset: int) -> None:
        self.table.set_page(page)
        first = offset + 1 if page.records else 0
        last = offset + len(page.records) if page.records else 0
        self.page_changed.emit(first, last, page.total)

    @pyqtSlot(object, object)
    def _on_detail(
        self, record: LogRecord, context: tuple[tuple[int, str], ...]
    ) -> None:
        if not self._closed:
            self._set_busy(False)
            self.detail_ready.emit(record, context)

    @pyqtSlot(object)
    def _on_timeline(self, timeline: Timeline) -> None:
        if not self._closed:
            self._time_field = timeline.time_field
            self._level_field = timeline.level_field or ""
            self._set_busy(False)
            self.timeline_ready.emit(timeline)

    @pyqtSlot(object)
    def _on_exception_groups(self, groups: tuple[LogExceptionGroup, ...]) -> None:
        if not self._closed:
            self._set_busy(False)
            self.exception_groups_ready.emit(groups)

    @pyqtSlot(int, str)
    def _on_export(self, count: int, path: str) -> None:
        if not self._closed:
            self._set_busy(False)
            self.export_finished.emit(count, path)

    @pyqtSlot(str)
    def _on_error(self, message: str) -> None:
        if not self._closed:
            self._end_import()
            self._restore_preview()
            self.error_occurred.emit(message)
            self._set_busy(False)

    @pyqtSlot()
    def _on_cancelled(self) -> None:
        if not self._closed:
            self._end_import()
            self._restore_preview()
            self.import_cancelled.emit()
            self._set_busy(False)


def _last_offset(page: LogPage) -> int:
    return (max(0, page.total - 1) // PAGE_SIZE) * PAGE_SIZE


def _without_time(filters: LogFilters) -> LogFilters:
    return replace(filters, time_field=None, time_start=None, time_end=None)


def _time_range(filters: LogFilters) -> tuple[str, int, int] | None:
    if (
        filters.time_field is None
        or filters.time_start is None
        or filters.time_end is None
    ):
        return None
    return filters.time_field, filters.time_start, filters.time_end
