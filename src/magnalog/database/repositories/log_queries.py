"""Read queries for stored logs."""

import json
import sqlite3
from collections.abc import Callable, Generator
from contextlib import closing

from magnalog.database.connection import query_cancellation
from magnalog.database.models import LogFilters, LogPage, LogRecord, StoredRecord
from magnalog.models.operations import check_cancelled

_RECORD_FIELDS = "line_number, raw, fields, error, end_line"
_DEFAULT_FILTERS = LogFilters()
_RAW_COMPARISONS = {
    "contains": "instr(casefold(raw), ?) > 0",
    "equals": "casefold(raw) = ?",
    "not_contains": "instr(casefold(raw), ?) = 0",
}


def get_columns(connection: sqlite3.Connection) -> tuple[str, ...]:
    return tuple(
        name
        for (name,) in connection.execute(
            "SELECT name FROM log_columns ORDER BY ordinal"
        )
    )


def query(
    connection: sqlite3.Connection,
    filters: LogFilters = _DEFAULT_FILTERS,
    *,
    offset: int = 0,
    limit: int = 200,
    last_page: bool = False,
    cancelled: Callable[[], bool] | None = None,
) -> LogPage:
    """Return a page in file order and the total count for the same filters."""
    if offset < 0 or limit < 1:
        raise ValueError(
            "La paginación requiere un desplazamiento válido y un límite positivo."
        )
    with connection:
        connection.execute("BEGIN")
        return select_page(
            connection,
            filters,
            offset=offset,
            limit=limit,
            last_page=last_page,
            cancelled=cancelled,
        )


def iter_matching(
    connection: sqlite3.Connection,
    filters: LogFilters,
    *,
    cancelled: Callable[[], bool] | None = None,
    order_field: str | None = None,
    reverse: bool = False,
    limit: int | None = None,
) -> Generator[LogRecord, None, None]:
    """Stream matching records in file order or chronological order."""
    where, parameters = _where(filters)
    direction = "DESC" if reverse else "ASC"
    ordering = f" ORDER BY line_number {direction}"
    if order_field is not None:
        nulls = "FIRST" if reverse else "LAST"
        ordering = (
            f" ORDER BY time_order(fields, ?) {direction} NULLS {nulls},"
            f" line_number {direction}"
        )
        parameters.append(order_field)
    select = f"SELECT {_RECORD_FIELDS} FROM log_records" + where + ordering
    if limit is not None:
        select += " LIMIT ?"
        parameters.append(limit)
    with connection, query_cancellation(connection, cancelled):
        connection.execute("BEGIN")
        with closing(connection.execute(select, parameters)) as cursor:
            for row in cursor:
                check_cancelled(cancelled)
                yield _record_from_row(row)
            check_cancelled(cancelled)


def count_matching(
    connection: sqlite3.Connection,
    filters: LogFilters,
    *,
    cancelled: Callable[[], bool] | None = None,
) -> int:
    where, parameters = _where(filters)
    with query_cancellation(connection, cancelled):
        total = _count(connection, where, parameters)
    check_cancelled(cancelled)
    return total


def _count(
    connection: sqlite3.Connection, where: str, parameters: list[str | int | None]
) -> int:
    return connection.execute(
        "SELECT COUNT(*) FROM log_records" + where, parameters
    ).fetchone()[0]


def record_context(
    connection: sqlite3.Connection,
    record: LogRecord,
    radius: int = 10,
    *,
    cancelled: Callable[[], bool] | None = None,
) -> tuple[tuple[int, str], ...]:
    """Return physical lines on either side of the selected event."""
    if radius < 0:
        raise ValueError("El contexto requiere un radio válido.")
    check_cancelled(cancelled)
    if radius == 0:
        return ()
    neighbors_before: list[tuple[int, str]] = []
    neighbors_after: list[tuple[int, str]] = []
    with connection, query_cancellation(connection, cancelled):
        connection.execute("BEGIN")
        with closing(
            connection.execute(
                "SELECT line_number, end_line, raw FROM log_records "
                "WHERE line_number < ? ORDER BY line_number DESC LIMIT ?",
                (record.line_number, radius),
            )
        ) as before:
            for start, end, raw in before:
                check_cancelled(cancelled)
                remaining = radius - len(neighbors_before)
                lines = raw.rsplit("\n", remaining)[-remaining:]
                neighbors_before.extend(
                    ((end or start) - offset, text)
                    for offset, text in enumerate(reversed(lines))
                )
                if len(neighbors_before) == radius:
                    break
        with closing(
            connection.execute(
                "SELECT line_number, raw FROM log_records "
                "WHERE line_number > ? ORDER BY line_number LIMIT ?",
                (record.end_line or record.line_number, radius),
            )
        ) as after:
            for start, raw in after:
                check_cancelled(cancelled)
                remaining = radius - len(neighbors_after)
                lines = raw.split("\n", remaining)[:remaining]
                neighbors_after.extend(enumerate(lines, start=start))
                if len(neighbors_after) == radius:
                    break
    check_cancelled(cancelled)
    return (*reversed(neighbors_before), *neighbors_after)


def select_page(
    connection: sqlite3.Connection,
    filters: LogFilters,
    *,
    offset: int,
    limit: int,
    last_page: bool,
    cancelled: Callable[[], bool] | None,
    columns: tuple[str, ...] | None = None,
) -> LogPage:
    """Read a page within an existing transaction."""
    where, parameters = _where(filters)
    with query_cancellation(connection, cancelled):
        total = _count(connection, where, parameters)
        select = f"SELECT {_RECORD_FIELDS} FROM log_records" + where
        if last_page:
            rows = connection.execute(
                select + " ORDER BY line_number DESC LIMIT ?",
                (*parameters, (total - 1) % limit + 1 if total else 0),
            ).fetchall()
            rows.reverse()
        else:
            rows = connection.execute(
                select + " ORDER BY line_number LIMIT ? OFFSET ?",
                (*parameters, limit, offset),
            ).fetchall()
        if columns is None:
            columns = get_columns(connection)

    records = []
    for row in rows:
        check_cancelled(cancelled)
        records.append(_record_from_row(row))
    check_cancelled(cancelled)
    return LogPage(records=tuple(records), columns=columns, total=total)


def _where(filters: LogFilters) -> tuple[str, list[str | int | None]]:
    conditions: list[str] = []
    parameters: list[str | int | None] = []
    if filters.correlation is not None:
        conditions.append("correlation_matches(raw, fields, ?)")
        parameters.append(filters.correlation)
    elif filters.text:
        conditions.append("instr(casefold(raw), ?) > 0")
        parameters.append(filters.text.casefold())
    if filters.field is not None:
        conditions.append("field_matches(fields, ?, ?)")
        parameters.extend((filters.field, filters.value.casefold()))
    if filters.status == "parsed":
        conditions.append("error IS NULL")
    elif filters.status == "malformed":
        conditions.append("error IS NOT NULL")
    elif filters.status != "all":
        raise ValueError("Estado de parseo desconocido.")
    if filters.time_field is not None and (
        filters.time_start is not None or filters.time_end is not None
    ):
        conditions.append("time_matches(fields, ?, ?, ?)")
        parameters.extend((filters.time_field, filters.time_start, filters.time_end))
    for group in filters.groups:
        if not group.conditions:
            continue
        comparisons = []
        for condition in group.conditions:
            comparison = _RAW_COMPARISONS.get(condition.operator)
            if comparison is None:
                raise ValueError("Operador de filtro desconocido.")
            value = condition.value.casefold()
            if condition.field is None:
                comparisons.append(comparison)
                parameters.append(value)
            else:
                comparisons.append("field_matches(fields, ?, ?, ?)")
                parameters.extend((condition.field, value, condition.operator))
        if group.mode not in ("all", "any"):
            raise ValueError("Modo de grupo de filtros desconocido.")
        separator = " OR " if group.mode == "any" else " AND "
        conditions.append("(" + separator.join(comparisons) + ")")
    if filters.exception_key is not None:
        conditions.append("exception_key(raw) = ?")
        parameters.append(filters.exception_key)
    return (" WHERE " + " AND ".join(conditions) if conditions else ""), parameters


def _record_from_row(row: StoredRecord) -> LogRecord:
    line_number, raw, fields, error, end_line = row
    return LogRecord(line_number, raw, json.loads(fields), error, end_line)
