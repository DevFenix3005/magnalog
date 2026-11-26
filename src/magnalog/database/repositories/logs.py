"""Transactional log storage and incremental file imports."""

import codecs
import os
import re
import time
from collections.abc import Callable, Generator, Iterable
from dataclasses import dataclass, replace
from io import BufferedReader, TextIOWrapper
from itertools import chain, islice
from pathlib import Path

from magnalog.models.operations import check_cancelled
from magnalog.models.parsers import Parser

from ..connection import open_connection
from ..models import ImportResult, LogFilters, LogPage, LogRecord, StoredRecord
from . import log_queries
from .log_import import FileStamp, LogCursor, has_line_ending, stream_records

_DEFAULT_FILTERS = LogFilters()
_PREVIEW_INTERVAL = 0.2


@dataclass(frozen=True, slots=True)
class _Source:
    path: Path
    parser: Parser
    encoding: str
    result: ImportResult
    physical_total: int
    cursor: LogCursor
    event_start: re.Pattern[str] | None


class LogRepository:
    """Store and query logs through a connection owned by one thread."""

    def __init__(self, database: str | Path = ":memory:") -> None:
        self._source: _Source | None = None
        self._connection = open_connection(database)

    def close(self) -> None:
        self._connection.close()

    @property
    def storage_identity(self) -> tuple[int, int] | None:
        """Identify the backing file, with None for independent in-memory storage."""
        _, _, filename = self._connection.execute("PRAGMA database_list").fetchone()
        if not filename:
            return None
        stat = Path(filename).stat()
        return (stat.st_dev, stat.st_ino)

    def import_file(
        self,
        path: str | Path,
        parser: Parser,
        *,
        encoding: str = "utf-8-sig",
        cancelled: Callable[[], bool] | None = None,
        on_progress: Callable[[int], None] | None = None,
        on_preview: Callable[[LogPage], None] | None = None,
        preview_enabled: Callable[[], bool] | None = None,
        preview_filters: LogFilters = _DEFAULT_FILTERS,
        preview_limit: int = 200,
        event_start: str = "",
    ) -> ImportResult:
        """Replace the previous log file in a single transaction."""
        check_cancelled(cancelled)
        if preview_limit < 1:
            raise ValueError("La vista previa requiere un límite positivo.")
        path = Path(path).absolute()
        encoding = codecs.lookup(encoding).name
        try:
            event_pattern = re.compile(event_start) if event_start else None
        except re.error as exc:
            raise ValueError(
                f"El patrón de inicio de evento no es válido. {exc}"
            ) from exc
        columns: dict[str, None] = {}
        next_preview = 0.0

        def report_batch(total: int) -> None:
            nonlocal next_preview
            if on_progress is not None:
                on_progress(total)
            if on_preview is None or (
                preview_enabled is not None and not preview_enabled()
            ):
                return
            now = time.monotonic()
            if now >= next_preview:
                on_preview(
                    log_queries.select_page(
                        self._connection,
                        preview_filters,
                        offset=0,
                        limit=preview_limit,
                        last_page=True,
                        cancelled=cancelled,
                        columns=tuple(columns),
                    )
                )
                finished = time.monotonic()
                next_preview = finished + max(_PREVIEW_INTERVAL, (finished - now) * 4)

        with (
            path.open("rb") as binary,
            TextIOWrapper(binary, encoding=encoding, newline="") as source,
            self._connection,
        ):
            stat = os.fstat(binary.fileno())
            self._connection.execute("DELETE FROM log_records")
            self._connection.execute("DELETE FROM log_columns")
            loaded = stream_records(
                source,
                parser,
                columns,
                write_batch=self._insert_batch,
                base=ImportResult(0, 0),
                physical_total=0,
                include_partial=True,
                cancelled=cancelled,
                on_batch=report_batch,
                event_start=event_pattern,
            )
            self._add_columns(columns)
            stamp = FileStamp.read(binary, stat)
            check_cancelled(cancelled)

        cursor = (
            LogCursor.after_read(stamp, loaded.last_line, loaded.tail)
            if encoding in ("utf-8", "utf-8-sig")
            else LogCursor(stamp, 0, False, None)
        )
        self._source = _Source(
            path,
            parser,
            encoding,
            loaded.result,
            loaded.physical_total,
            cursor,
            event_pattern,
        )
        return loaded.result

    def refresh_file(
        self, *, cancelled: Callable[[], bool] | None = None
    ) -> ImportResult | None:
        """Import complete new lines or reload a truncated or replaced file."""
        source = self._source
        if source is None:
            return None
        check_cancelled(cancelled)

        with source.path.open("rb") as binary:
            stat = os.fstat(binary.fileno())
            stamp = source.cursor.stamp
            if stamp.matches(binary, stat):
                if stat.st_size == stamp.size:
                    return None
                if source.encoding in ("utf-8", "utf-8-sig"):
                    return self._append_file(binary, source, stat, cancelled)

        return self.import_file(
            source.path,
            source.parser,
            encoding=source.encoding,
            cancelled=cancelled,
            event_start=source.event_start.pattern
            if source.event_start is not None
            else "",
        )

    def _append_file(
        self,
        binary: BufferedReader,
        source: _Source,
        stat: os.stat_result,
        cancelled: Callable[[], bool] | None,
    ) -> ImportResult | None:
        cursor = source.cursor
        binary.seek(cursor.offset)
        # A writer may finish writing a CRLF pair in two separate writes.
        if cursor.ended_with_cr and binary.peek(1).startswith(b"\n"):
            binary.read(1)
        encoding = source.encoding if cursor.offset == 0 else "utf-8"
        with TextIOWrapper(
            binary, encoding=encoding, newline="", errors="surrogateescape"
        ) as text:
            first_line = text.readline()
            check_cancelled(cancelled)
            if not has_line_ending(first_line):
                stamp = FileStamp.read(binary, stat)
                updated_cursor = LogCursor.after_read(stamp, first_line, None)
                self._source = replace(
                    source,
                    cursor=replace(
                        updated_cursor,
                        tail=cursor.tail,
                        rewind_offset=cursor.rewind_offset,
                    ),
                )
                return None

            lines: Iterable[str] = chain((first_line,), text)
            if cursor.rewind_offset is not None:
                # Reprocess the open event so any continuation joins its original row.
                text.seek(cursor.rewind_offset)
                lines = text
            with self._connection:
                base, prior_columns = self._resume_after(source)
                columns = dict.fromkeys(prior_columns)
                loaded = stream_records(
                    lines,
                    source.parser,
                    columns,
                    write_batch=self._insert_batch,
                    base=base,
                    physical_total=(
                        cursor.tail.line_number - 1
                        if cursor.tail is not None
                        else source.physical_total
                    ),
                    include_partial=False,
                    cancelled=cancelled,
                    event_start=source.event_start,
                )
                self._add_columns(columns, len(prior_columns))
                stamp = FileStamp.read(binary, stat)
                check_cancelled(cancelled)

        self._source = replace(
            source,
            result=loaded.result,
            physical_total=loaded.physical_total,
            cursor=LogCursor.after_read(
                stamp, loaded.last_line, loaded.tail, include_partial=False
            ),
        )
        return loaded.result

    def _resume_after(self, source: _Source) -> tuple[ImportResult, tuple[str, ...]]:
        result = source.result
        tail = source.cursor.tail
        if tail is None:
            return result, self.columns

        self._connection.execute(
            "DELETE FROM log_records WHERE line_number >= ?", (tail.line_number,)
        )
        self._connection.execute(
            "DELETE FROM log_columns WHERE ordinal >= ?", (tail.prior_columns,)
        )
        return (
            ImportResult(
                result.total - tail.replacement_count, result.malformed - tail.malformed
            ),
            self.columns,
        )

    @property
    def columns(self) -> tuple[str, ...]:
        return log_queries.get_columns(self._connection)

    def _add_columns(self, columns: dict[str, None], prior_count: int = 0) -> None:
        self._connection.executemany(
            "INSERT INTO log_columns (ordinal, name) VALUES (?, ?)",
            enumerate(islice(columns, prior_count, None), start=prior_count),
        )

    def _insert_batch(self, batch: list[StoredRecord]) -> None:
        self._connection.executemany(
            "INSERT INTO log_records (line_number, raw, fields, error, end_line) VALUES (?, ?, ?, ?, ?)",
            batch,
        )

    def query(
        self,
        filters: LogFilters = _DEFAULT_FILTERS,
        *,
        offset: int = 0,
        limit: int = 200,
        last_page: bool = False,
        cancelled: Callable[[], bool] | None = None,
    ) -> LogPage:
        return log_queries.query(
            self._connection,
            filters,
            offset=offset,
            limit=limit,
            last_page=last_page,
            cancelled=cancelled,
        )

    def iter_matching(
        self,
        filters: LogFilters,
        *,
        cancelled: Callable[[], bool] | None = None,
        order_field: str | None = None,
        reverse: bool = False,
        limit: int | None = None,
    ) -> Generator[LogRecord, None, None]:
        return log_queries.iter_matching(
            self._connection,
            filters,
            cancelled=cancelled,
            order_field=order_field,
            reverse=reverse,
            limit=limit,
        )

    def count_matching(
        self, filters: LogFilters, *, cancelled: Callable[[], bool] | None = None
    ) -> int:
        return log_queries.count_matching(
            self._connection, filters, cancelled=cancelled
        )

    def record_context(
        self,
        record: LogRecord,
        radius: int = 10,
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> tuple[tuple[int, str], ...]:
        return log_queries.record_context(
            self._connection, record, radius, cancelled=cancelled
        )
