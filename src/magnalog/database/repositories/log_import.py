"""Read batches of log records and track the physical position of a source file."""

import json
import os
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from io import BufferedReader

from magnalog.database.models import ImportResult, StoredRecord
from magnalog.models.operations import check_cancelled
from magnalog.models.parsers import Parser

_BATCH_SIZE = 1000
_FILE_SAMPLE_SIZE = 256
_ORPHAN_ERROR = "La línea no tiene un encabezado que coincida con el patrón."


@dataclass(frozen=True, slots=True)
class FileStamp:
    stat: os.stat_result
    size: int
    prefix: bytes
    suffix: bytes

    @classmethod
    def read(cls, source: BufferedReader, stat: os.stat_result) -> "FileStamp":
        size = source.tell()
        sample_size = min(size, _FILE_SAMPLE_SIZE)
        source.seek(0)
        prefix = source.read(sample_size)
        source.seek(size - sample_size)
        suffix = source.read(sample_size)
        if size > stat.st_size:
            # This read already consumed growth since the opening snapshot.
            stat = os.fstat(source.fileno())
        return cls(stat, size, prefix, suffix)

    def matches(self, source: BufferedReader, stat: os.stat_result) -> bool:
        if (stat.st_dev, stat.st_ino) != (self.stat.st_dev, self.stat.st_ino):
            return False
        if stat.st_size < self.size or (
            stat.st_size == self.size and stat.st_mtime_ns != self.stat.st_mtime_ns
        ):
            return False
        if source.read(len(self.prefix)) != self.prefix:
            return False
        source.seek(self.size - len(self.suffix))
        return source.read(len(self.suffix)) == self.suffix


@dataclass(frozen=True, slots=True)
class _TailRecord:
    line_number: int
    prior_columns: int
    malformed: int
    replacement_count: int = 1
    byte_length: int = 0


@dataclass(frozen=True, slots=True)
class LogCursor:
    stamp: FileStamp
    offset: int
    ended_with_cr: bool
    tail: _TailRecord | None
    rewind_offset: int | None = None

    @classmethod
    def after_read(
        cls,
        stamp: FileStamp,
        last_line: str,
        tail: _TailRecord | None,
        *,
        include_partial: bool = True,
    ) -> "LogCursor":
        trailing = (
            0
            if has_line_ending(last_line)
            else len(last_line.encode("utf-8", errors="surrogateescape"))
        )
        offset = stamp.size - trailing
        rewind_offset = None
        if tail is not None and tail.byte_length:
            visible_end = stamp.size if include_partial else offset
            rewind_offset = visible_end - tail.byte_length
        return cls(stamp, offset, last_line.endswith("\r"), tail, rewind_offset)


@dataclass(frozen=True, slots=True)
class _StreamResult:
    result: ImportResult
    last_line: str
    physical_total: int
    tail: _TailRecord | None


def has_line_ending(line: str) -> bool:
    return line.endswith(("\n", "\r"))


def stream_records(
    lines: Iterable[str],
    parser: Parser,
    columns: dict[str, None],
    *,
    write_batch: Callable[[list[StoredRecord]], None],
    base: ImportResult,
    physical_total: int,
    include_partial: bool,
    cancelled: Callable[[], bool] | None,
    on_batch: Callable[[int], None] | None = None,
    event_start: re.Pattern[str] | None = None,
) -> _StreamResult:
    """Parse physical lines and hand the stored records to the batch writer."""
    batch: list[StoredRecord] = []
    total, malformed = base.total, base.malformed

    tail: _TailRecord | None = None
    prior_tail: _TailRecord | None = None

    def store_record(
        raw: str,
        header: str | None,
        start: int,
        end: int,
        *,
        byte_length: int = 0,
        complete: bool = True,
    ) -> None:
        nonlocal total, malformed, prior_tail, tail
        total += 1
        prior_columns = len(columns)
        error: str | None
        try:
            if header is None:
                raise ValueError(_ORPHAN_ERROR)
            fields = parser.parse(header)
            encoded_fields = json.dumps(fields, allow_nan=False)
        except (TypeError, ValueError) as exc:
            malformed += 1
            encoded_fields = "{}"
            error = str(exc) or "No se pudo parsear la línea."
        else:
            error = None
            for name in fields:
                columns.setdefault(name, None)
        if event_start is not None or not complete:
            prior_tail, tail = (
                tail,
                _TailRecord(
                    start,
                    prior_columns,
                    int(error is not None),
                    byte_length=byte_length,
                ),
            )
        batch.append((start, raw, encoded_fields, error, end if end != start else None))

    group: list[str] = []
    group_start = physical_total + 1
    group_header = None
    group_bytes = 0
    last_line = ""
    last_visible_complete = True
    previous_progress = physical_total
    for last_line in lines:
        check_cancelled(cancelled)
        complete = has_line_ending(last_line)
        if not complete and not include_partial:
            break
        last_visible_complete = complete
        encoded = b""
        if event_start is not None or not include_partial:
            encoded = last_line.encode("utf-8", errors="surrogateescape")
        if not include_partial:
            # Validate completed lines while retaining unfinished UTF-8 bytes on disk.
            encoded.decode("utf-8")
        physical_total += 1
        raw = last_line.rstrip("\r\n")
        if event_start is None:
            store_record(raw, raw, physical_total, physical_total, complete=complete)
        else:
            is_header = event_start.search(raw) is not None
            if is_header and group:
                store_record(
                    "\n".join(group),
                    group_header,
                    group_start,
                    physical_total - 1,
                    byte_length=group_bytes,
                )
                group.clear()
                group_bytes = 0
            if not group:
                group_start = physical_total
                group_header = raw if is_header else None
            group.append(raw)
            group_bytes += len(encoded)

        if physical_total - previous_progress == _BATCH_SIZE:
            write_batch(batch)
            batch.clear()
            if on_batch is not None:
                on_batch(physical_total)
            previous_progress = physical_total

    if group:
        store_record(
            "\n".join(group),
            group_header,
            group_start,
            physical_total,
            byte_length=group_bytes,
        )
    if batch:
        write_batch(batch)
        batch.clear()
    if on_batch is not None and (
        physical_total != previous_progress or physical_total == 0
    ):
        on_batch(physical_total)
    # An unfinished one-line header can become a continuation when finished.
    # Keep the preceding event inside the rewind range in that case.
    if (
        tail is not None
        and prior_tail is not None
        and not last_visible_complete
        and tail.line_number == physical_total
    ):
        tail = replace(
            prior_tail,
            malformed=prior_tail.malformed + tail.malformed,
            replacement_count=2,
            byte_length=prior_tail.byte_length + tail.byte_length,
        )
    return _StreamResult(
        ImportResult(total, malformed), last_line, physical_total, tail
    )
