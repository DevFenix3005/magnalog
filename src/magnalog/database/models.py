"""Records, filters, and results exchanged with the log repository."""

from dataclasses import dataclass
from typing import Literal

from magnalog.models.investigation import FilterGroup

StoredRecord = tuple[int, str, str, str | None, int | None]


@dataclass(frozen=True, slots=True)
class ImportResult:
    total: int
    malformed: int


@dataclass(frozen=True, slots=True)
class LogFilters:
    text: str = ""
    field: str | None = None
    value: str = ""
    status: Literal["all", "parsed", "malformed"] = "all"
    time_field: str | None = None
    time_start: int | None = None
    time_end: int | None = None
    groups: tuple[FilterGroup, ...] = ()
    exception_key: str | None = None
    correlation: str | None = None


@dataclass(frozen=True, slots=True)
class LogRecord:
    line_number: int
    raw: str
    fields: dict[str, object]
    error: str | None
    end_line: int | None = None
    source: str | None = None
    note: str | None = None


@dataclass(frozen=True, slots=True)
class LogPage:
    records: tuple[LogRecord, ...]
    columns: tuple[str, ...]
    total: int
    sources: tuple[str, ...] = ()
