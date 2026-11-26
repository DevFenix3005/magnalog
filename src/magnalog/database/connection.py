"""Open and configure SQLite connections for log storage."""

import json
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from sqlite3 import Error as SQLiteError

from magnalog.models.investigation import exception_key, matches_correlation
from magnalog.models.operations import OperationCancelled, check_cancelled
from magnalog.models.timeline import timestamp_order_key, timestamp_seconds


def open_connection(database: str | Path = ":memory:") -> sqlite3.Connection:
    connection = sqlite3.connect(database)
    try:
        connection.executescript("""
            CREATE TABLE IF NOT EXISTS log_records (
                line_number INTEGER PRIMARY KEY,
                raw TEXT NOT NULL,
                fields TEXT NOT NULL,
                error TEXT,
                end_line INTEGER
            );
            CREATE TABLE IF NOT EXISTS log_columns (
                ordinal INTEGER PRIMARY KEY,
                name TEXT NOT NULL UNIQUE
            );
        """)
        existing_columns = connection.execute(
            "PRAGMA table_info(log_records)"
        ).fetchall()
        if all(column[1] != "end_line" for column in existing_columns):
            connection.execute("ALTER TABLE log_records ADD COLUMN end_line INTEGER")
        connection.create_function("casefold", 1, str.casefold, deterministic=True)
        connection.create_function(
            "field_matches", 3, _field_matches, deterministic=True
        )
        connection.create_function(
            "field_matches", 4, _field_matches, deterministic=True
        )
        connection.create_function("time_matches", 4, _time_matches, deterministic=True)
        connection.create_function("time_order", 2, _time_order, deterministic=True)
        connection.create_function(
            "exception_key", 1, exception_key, deterministic=True
        )
        connection.create_function(
            "correlation_matches", 3, _correlation_matches, deterministic=True
        )
    except SQLiteError:
        connection.close()
        raise
    return connection


@contextmanager
def query_cancellation(
    connection: sqlite3.Connection, cancelled: Callable[[], bool] | None
) -> Iterator[None]:
    if cancelled is None:
        yield
        return
    check_cancelled(cancelled)
    interrupted = False

    def check_query_progress() -> bool:
        nonlocal interrupted
        interrupted = cancelled()
        return interrupted

    connection.set_progress_handler(check_query_progress, 1000)
    try:
        yield
    except sqlite3.OperationalError as exc:
        if interrupted:
            raise OperationCancelled from exc
        raise
    finally:
        connection.set_progress_handler(None, 0)


def _field_matches(
    fields_json: str, field: str, folded_value: str, operator: str = "contains"
) -> bool:
    fields = json.loads(fields_json)
    if field not in fields:
        return False
    if not folded_value and operator == "contains":
        return True
    value = fields[field]
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False)
    actual = value.casefold()
    if operator == "equals":
        return actual == folded_value
    if operator == "not_contains":
        return folded_value not in actual
    return folded_value in actual


def _time_order(fields_json: str, field: str) -> int | None:
    return timestamp_order_key(json.loads(fields_json).get(field))


def _correlation_matches(raw: str, fields_json: str, term: str) -> bool:
    return matches_correlation(raw, json.loads(fields_json), term)


def _time_matches(
    fields_json: str, field: str, start: int | None, end: int | None
) -> bool:
    timestamp = timestamp_seconds(json.loads(fields_json).get(field))
    return (
        timestamp is not None
        and (start is None or timestamp >= start)
        and (end is None or timestamp < end)
    )
