"""Combine records from multiple log repositories without buffering all events."""

from collections.abc import Callable, Generator, Iterator
from contextlib import ExitStack, closing
from dataclasses import dataclass, replace
from heapq import merge
from itertools import islice
from operator import itemgetter
from pathlib import Path

from magnalog.models.operations import check_cancelled
from magnalog.models.parsers import Parser
from magnalog.models.timeline import detect_time_field, timestamp_order_key

from ..connection import SQLiteError
from ..models import ImportResult, LogFilters, LogPage, LogRecord
from .logs import LogRepository

_DEFAULT_FILTERS = LogFilters()


@dataclass(frozen=True, slots=True)
class _Source:
    repository: LogRepository
    result: ImportResult


class LogWorkspace:
    """Own an independent repository for every file, on a single thread."""

    def __init__(self, repository_factory: Callable[[], LogRepository] = LogRepository):
        self._repository_factory = repository_factory
        self._storage = ExitStack()
        self._loaded: dict[str, _Source] = {}
        self._time_field: str | None = None
        self._refresh_pending = False

    @property
    def sources(self) -> tuple[str, ...]:
        return tuple(self._loaded)

    @property
    def columns(self) -> tuple[str, ...]:
        return tuple(
            dict.fromkeys(
                column
                for source in self._loaded.values()
                for column in source.repository.columns
            )
        )

    def close(self) -> None:
        self._storage.close()
        self._loaded.clear()

    def import_files(
        self,
        paths: tuple[str | Path, ...],
        parser: Parser,
        *,
        time_field: str | None = None,
        encoding: str = "utf-8-sig",
        cancelled: Callable[[], bool] | None = None,
        on_progress: Callable[[int], None] | None = None,
        on_preview: Callable[[LogPage], None] | None = None,
        preview_enabled: Callable[[], bool] | None = None,
        preview_filters: LogFilters = _DEFAULT_FILTERS,
        preview_limit: int = 200,
        event_start: str = "",
    ) -> ImportResult:
        """Replace the workspace only after every source imports successfully."""
        check_cancelled(cancelled)
        source_paths = tuple(
            dict.fromkeys(str(Path(path).absolute()) for path in paths)
        )
        if not source_paths:
            raise ValueError("Selecciona al menos un archivo de logs.")

        pending: dict[str, _Source] = {}
        completed_lines = current_lines = 0

        def report_progress(lines: int) -> None:
            nonlocal current_lines
            current_lines = lines
            if on_progress is not None:
                on_progress(completed_lines + lines)

        def report_preview(page: LogPage) -> None:
            if on_preview is not None:
                on_preview(_page_with_source(page, source_paths[0]))

        previous_storage = None
        with ExitStack() as storage:
            reuse_repository = len(source_paths) == len(self._loaded) == 1
            if reuse_repository:
                repositories = [next(iter(self._loaded.values())).repository]
            else:
                repositories = self._open_repositories(
                    len(source_paths), storage, cancelled
                )

            for path, repository in zip(source_paths, repositories, strict=True):
                result = repository.import_file(
                    path,
                    parser,
                    encoding=encoding,
                    cancelled=cancelled,
                    on_progress=report_progress if on_progress is not None else None,
                    on_preview=(
                        report_preview
                        if len(source_paths) == 1 and on_preview
                        else None
                    ),
                    preview_enabled=preview_enabled,
                    preview_filters=preview_filters,
                    preview_limit=preview_limit,
                    event_start=event_start,
                )
                pending[path] = _Source(repository, result)
                completed_lines += current_lines
                current_lines = 0
            if not reuse_repository:
                check_cancelled(cancelled)
                previous_storage = self._storage
                self._storage = storage.pop_all()

        self._loaded = pending
        self._time_field = time_field
        self._refresh_pending = False
        if previous_storage is not None:
            previous_storage.close()
        return self._totals()

    def _open_repositories(
        self,
        count: int,
        storage: ExitStack,
        cancelled: Callable[[], bool] | None,
    ) -> list[LogRepository]:
        repositories = []
        used_objects = {id(source.repository) for source in self._loaded.values()}
        used_files = {
            key
            for source in self._loaded.values()
            if (key := source.repository.storage_identity) is not None
        }
        error = (
            "Cada archivo del espacio de trabajo requiere "
            "una base de datos SQLite independiente."
        )
        for _ in range(count):
            check_cancelled(cancelled)
            repository = self._repository_factory()
            if id(repository) in used_objects:
                raise ValueError(error)
            used_objects.add(id(repository))
            storage.callback(repository.close)
            key = repository.storage_identity
            if key is not None:
                if key in used_files:
                    raise ValueError(error)
                used_files.add(key)
            repositories.append(repository)
        return repositories

    def query(
        self,
        filters: LogFilters = _DEFAULT_FILTERS,
        *,
        offset: int = 0,
        limit: int = 200,
        last_page: bool = False,
        cancelled: Callable[[], bool] | None = None,
    ) -> LogPage:
        if offset < 0 or limit < 1:
            raise ValueError(
                "La paginación requiere un desplazamiento válido y un límite positivo."
            )
        check_cancelled(cancelled)
        if len(self._loaded) == 1:
            path, source = next(iter(self._loaded.items()))
            page = source.repository.query(
                filters,
                offset=offset,
                limit=limit,
                last_page=last_page,
                cancelled=cancelled,
            )
            return _page_with_source(page, path)

        total = sum(
            source.repository.count_matching(filters, cancelled=cancelled)
            for source in self._loaded.values()
        )
        if last_page:
            offset = 0
            limit = (total - 1) % limit + 1 if total else 0
        stop = min(offset + limit, total)
        records: tuple[LogRecord, ...] = ()
        if offset < stop:
            with closing(
                self._merge_matching(
                    filters, reverse=last_page, limit=stop, cancelled=cancelled
                )
            ) as matching:
                records = tuple(islice(matching, offset, stop))
            if last_page:
                records = tuple(reversed(records))
        return LogPage(records, self.columns, total, self.sources)

    def iter_matching(
        self,
        filters: LogFilters,
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> Generator[LogRecord, None, None]:
        return self._merge_matching(filters, cancelled=cancelled)

    def _merge_matching(
        self,
        filters: LogFilters,
        *,
        reverse: bool = False,
        limit: int | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> Generator[LogRecord, None, None]:
        check_cancelled(cancelled)
        with ExitStack() as stack:
            streams = []
            for index, (path, source) in enumerate(self._loaded.items()):
                repository = source.repository
                time_field = None
                if len(self._loaded) > 1:
                    time_field = self._time_field
                    if time_field is None:
                        time_field = detect_time_field(repository.columns)
                records = stack.enter_context(
                    closing(
                        repository.iter_matching(
                            filters,
                            order_field=time_field,
                            reverse=reverse,
                            limit=limit,
                            cancelled=cancelled,
                        )
                    )
                )
                streams.append(_ordered_source(records, path, index, time_field))
            for _, record in merge(*streams, key=itemgetter(0), reverse=reverse):
                yield record

    def record_context(
        self,
        record: LogRecord,
        radius: int = 10,
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> tuple[tuple[int, str], ...]:
        check_cancelled(cancelled)
        source = self._loaded.get(record.source or "")
        if source is None and record.source is None and len(self._loaded) == 1:
            source = next(iter(self._loaded.values()))
        if source is None:
            return ()
        return source.repository.record_context(record, radius, cancelled=cancelled)

    def refresh_file(
        self, *, cancelled: Callable[[], bool] | None = None
    ) -> ImportResult | None:
        """Refresh every loaded source and preserve progress if another source fails."""
        check_cancelled(cancelled)
        first_error: OSError | SQLiteError | ValueError | None = None
        for path, source in self._loaded.items():
            try:
                result = source.repository.refresh_file(cancelled=cancelled)
            except FileNotFoundError:
                continue
            except (OSError, SQLiteError, ValueError) as exc:
                if first_error is None:
                    first_error = exc
                continue
            if result is not None:
                self._loaded[path] = replace(source, result=result)
                self._refresh_pending = True
        if self._refresh_pending:
            self._refresh_pending = False
            return self._totals()
        if first_error is not None:
            raise first_error
        return None

    def _totals(self) -> ImportResult:
        return ImportResult(
            sum(source.result.total for source in self._loaded.values()),
            sum(source.result.malformed for source in self._loaded.values()),
        )


def _page_with_source(page: LogPage, path: str) -> LogPage:
    return replace(
        page,
        records=tuple(replace(record, source=path) for record in page.records),
        sources=(path,),
    )


def _ordered_source(
    records: Iterator[LogRecord], path: str, index: int, time_field: str | None
) -> Iterator[tuple[tuple[bool, int, int, int], LogRecord]]:
    for record in records:
        timestamp = (
            timestamp_order_key(record.fields.get(time_field))
            if time_field is not None
            else None
        )
        key = (timestamp is None, timestamp or 0, index, record.line_number)
        yield key, replace(record, source=path)
