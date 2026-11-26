"""Stream filtered log records to an atomic CSV or NDJSON export."""

import csv
import json
from collections.abc import Callable, Iterable
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

from magnalog.database.models import LogRecord

from .operations import check_cancelled


def export_records(
    destination: str | Path,
    format: Literal["csv", "ndjson"],
    columns: tuple[str, ...],
    records: Iterable[LogRecord],
    *,
    cancelled: Callable[[], bool] | None = None,
    include_source: bool = False,
    include_note: bool = False,
) -> int:
    """Write all supplied records and replace the destination only on success."""
    if format not in ("csv", "ndjson"):
        raise ValueError("El formato de exportación debe ser CSV o NDJSON.")
    destination = Path(destination)
    check_cancelled(cancelled)
    temporary = None
    count = 0

    try:
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="",
            dir=destination.parent,
            prefix=".magnalog-",
            suffix=".tmp",
            delete=False,
        ) as output:
            temporary = Path(output.name)
            writer = csv.writer(output) if format == "csv" else None
            if writer is not None:
                metadata_columns = ["line_start", "line_end", "raw", "error"]
                if include_source:
                    metadata_columns.append("source")
                if include_note:
                    metadata_columns.append("note")
                writer.writerow(
                    (*metadata_columns, *(f"campo:{name}" for name in columns))
                )

            for record in records:
                check_cancelled(cancelled)
                start = record.line_number
                end = record.end_line if record.end_line is not None else start
                if writer is None:
                    row: dict[str, object] = {
                        "line_start": start,
                        "line_end": end,
                        "raw": record.raw,
                        "error": record.error,
                        "fields": record.fields,
                    }
                    if include_source:
                        row["source"] = record.source
                    if include_note:
                        row["note"] = record.note
                    output.write(_encode(row) + "\n")
                else:
                    metadata: list[int | str | None] = [
                        start,
                        end,
                        record.raw,
                        record.error,
                    ]
                    if include_source:
                        metadata.append(record.source)
                    if include_note:
                        metadata.append(record.note)
                    values = (
                        _csv_value(record.fields[name]) if name in record.fields else ""
                        for name in columns
                    )
                    writer.writerow((*metadata, *values))
                count += 1

        check_cancelled(cancelled)
        temporary.replace(destination)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)

    return count


def _encode(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def _csv_value(value: object) -> str:
    return value if isinstance(value, str) else _encode(value)
