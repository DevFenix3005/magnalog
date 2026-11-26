"""Saved filters, bookmarks and signatures for an investigation."""

import json
import re
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Literal

from pydantic import ConfigDict, TypeAdapter, field_validator
from pydantic.dataclasses import dataclass as validated_dataclass

from .operations import check_cancelled
from .timeline import detect_time_field, timestamp_seconds

if TYPE_CHECKING:
    from magnalog.database.models import LogRecord


@validated_dataclass(frozen=True, slots=True, config=ConfigDict(strict=True))
class FilterCondition:
    field: str | None
    operator: Literal["contains", "equals", "not_contains"]
    value: str


@validated_dataclass(frozen=True, slots=True, config=ConfigDict(strict=True))
class FilterGroup:
    conditions: tuple[FilterCondition, ...]
    mode: Literal["all", "any"] = "all"


@validated_dataclass(frozen=True, slots=True, config=ConfigDict(strict=True))
class SavedSearch:
    name: str
    groups: tuple[FilterGroup, ...]

    @field_validator("name")
    @classmethod
    def _normalize_name(cls, name: str) -> str:
        name = name.strip()
        if not name:
            raise ValueError("Escribe un nombre para la búsqueda.")
        return name


_SEARCHES = TypeAdapter(tuple[SavedSearch, ...])


class SavedSearchStore:
    def __init__(self, path: Path) -> None:
        self._path = path

    def load(self) -> tuple[SavedSearch, ...]:
        try:
            data = self._path.read_bytes()
        except FileNotFoundError:
            return ()
        return _SEARCHES.validate_json(data)

    def save(self, searches: tuple[SavedSearch, ...]) -> None:
        data = _SEARCHES.dump_json(searches, indent=2)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(dir=self._path.parent, delete=False) as output:
                temporary = Path(output.name)
                output.write(data + b"\n")
            temporary.replace(self._path)
            temporary = None
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


@dataclass(frozen=True, slots=True)
class Bookmark:
    record: "LogRecord"
    note: str = ""


@dataclass(frozen=True, slots=True)
class ExceptionGroup:
    key: str
    exception_type: str
    location: str
    count: int
    first: str
    last: str


_FRAME_COUNT = 2
_PYTHON_FRAME = re.compile(
    r'^File "(?P<path>[^"]+)",\s+line \d+(?:,\s+in (?P<function>.+))?'
)
_NATIVE_FRAME = re.compile(r"^at\s+(?P<function>[\w.$<>`+/@-]+)\s*\(")
_EXCEPTION_TYPE = (
    r"(?P<kind>(?:[A-Za-z_][\w$]*\.)*"
    r"(?:[\w$]*(?:Error|Exception(?:Group)?|Fault|Throwable|Panic|Failure)"
    r"|KeyboardInterrupt|SystemExit|GeneratorExit|StopIteration))"
)
_EXCEPTION_LINE = re.compile(
    rf'^(?P<cause>Caused by:\s*|--->\s*|Exception in thread "[^"]+"\s*)?'
    rf"{_EXCEPTION_TYPE}(?::|\s*$)"
)
_INLINE_EXCEPTION = re.compile(rf"\b{_EXCEPTION_TYPE}:")


def _basename(path: str) -> str:
    return path.replace("\\", "/").rsplit("/", 1)[-1]


def _exception_signature(raw: str) -> tuple[str, tuple[str, ...]] | None:
    inline = None
    for text in _json_trace_texts(raw):
        signature = _text_exception_signature(text)
        if signature is not None and signature[1]:
            return signature
        if signature is not None:
            inline = signature
    return inline or _text_exception_signature(raw)


def _json_trace_texts(raw: str) -> Iterator[str]:
    if not raw.lstrip().startswith("{") or "\\n" not in raw:
        return
    try:
        document = json.loads(raw)
    except (ValueError, RecursionError):
        return

    pending: list[object] = [document]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            pending.extend(reversed(value.values()))
        elif isinstance(value, list):
            pending.extend(reversed(value))
        elif isinstance(value, str) and "\n" in value:
            yield value


def _text_exception_signature(raw: str) -> tuple[str, tuple[str, ...]] | None:
    kind = None
    frames: tuple[str, ...] = ()
    python_frames: deque[str] = deque(maxlen=_FRAME_COUNT)
    trace_style: Literal["python", "native", "inline"] | None = None

    for index, source_line in enumerate(raw.split("\n")):
        line = source_line.lstrip(" \t|").rstrip("\r")
        if "Traceback (most recent call last):" in line:
            trace_style = "python"
            python_frames.clear()
            continue

        python_frame = _PYTHON_FRAME.match(line)
        if python_frame:
            filename = _basename(python_frame["path"])
            function = python_frame["function"]
            python_frames.append(
                f"{filename}:{function.strip()}" if function else filename
            )
            trace_style = "python"
            continue

        declaration = _EXCEPTION_LINE.match(line)
        if declaration:
            if trace_style == "python":
                kind = declaration["kind"]
                frames = tuple(reversed(python_frames))
                python_frames.clear()
                trace_style = None
            elif declaration["cause"] or kind is None or trace_style == "inline":
                kind = declaration["kind"]
                frames = ()
                trace_style = "native"
            continue

        if index == 0:
            inline = _INLINE_EXCEPTION.search(line)
            if inline:
                kind = inline["kind"]
                trace_style = "inline"
        elif trace_style in ("native", "inline") and len(frames) < _FRAME_COUNT:
            native_frame = _NATIVE_FRAME.match(line)
            if native_frame:
                frames = (*frames, _basename(native_frame["function"]))

    return (kind, frames) if kind is not None else None


def _signature_key(kind: str, frames: tuple[str, ...]) -> str:
    return "\n".join((kind, *frames))


def exception_key(raw: str) -> str | None:
    """Identify the exception by its type and calling frames."""
    signature = _exception_signature(raw)
    return _signature_key(*signature) if signature is not None else None


_CLOCK = re.compile(r"^T?\d{2}:\d{2}")
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(slots=True)
class _Occurrences:
    exception_type: str
    location: str
    count: int = 0
    first: str = ""
    last: str = ""
    earliest: int | None = None
    latest: int | None = None

    def add(self, display: str, timestamp: int | None) -> None:
        self.count += 1
        if timestamp is None:
            if self.earliest is None:
                if not self.first:
                    self.first = display
                self.last = display
            return
        if self.earliest is None or timestamp < self.earliest:
            self.first = display
            self.earliest = timestamp
        if self.latest is None or timestamp >= self.latest:
            self.last = display
            self.latest = timestamp


def _occurrence_position(
    record: "LogRecord", time_field: str | None
) -> tuple[str, int | None]:
    if time_field is None:
        time_field = detect_time_field(record.fields)
    value = record.fields.get(time_field) if time_field is not None else None
    seconds = timestamp_seconds(value)
    if seconds is None:
        line = f"Línea {record.line_number}"
        return (f"{_basename(record.source)} · {line}" if record.source else line), None

    instant = _EPOCH + timedelta(seconds=seconds)
    if isinstance(value, str) and _CLOCK.match(value.strip()):
        formatted = instant.time().isoformat()
    else:
        formatted = instant.replace(tzinfo=None).isoformat(sep=" ")
    return f"{formatted} UTC", seconds


def group_exceptions(
    records: Iterable["LogRecord"],
    time_field: str | None = None,
    *,
    cancelled: Callable[[], bool] | None = None,
) -> tuple[ExceptionGroup, ...]:
    """Aggregate matching events by exception signature and occurrence range."""
    check_cancelled(cancelled)
    groups: dict[str, _Occurrences] = {}
    for record in records:
        check_cancelled(cancelled)
        signature = _exception_signature(record.raw)
        if signature is None:
            continue
        kind, frames = signature
        key = _signature_key(kind, frames)
        if key not in groups:
            groups[key] = _Occurrences(kind, frames[0] if frames else "—")
        groups[key].add(*_occurrence_position(record, time_field))

    check_cancelled(cancelled)
    return tuple(
        sorted(
            (
                ExceptionGroup(
                    key,
                    group.exception_type,
                    group.location,
                    group.count,
                    group.first,
                    group.last,
                )
                for key, group in groups.items()
            ),
            key=lambda group: (-group.count, group.key.casefold(), group.key),
        )
    )


_IDENTIFIER_FIELDS = (
    "requestid",
    "xrequestid",
    "traceid",
    "xtraceid",
    "correlationid",
    "xcorrelationid",
    "orderid",
    "idpedido",
    "pedidoid",
    "transactionid",
    "spanid",
)
_FIELD_CHARACTERS = re.compile(r"[^\w]+|_", flags=re.ASCII)
_MARKED_VALUE = re.compile(
    r"""\b(?:x[-_.\s]?)?(?:request|trace|correlation|order|pedido|transaction|span)"""
    r"""[-_.\s]?id["']?\s*[:=]\s*["']?(?P<value>[\w-][\w.:/\-]*)""",
    flags=re.IGNORECASE,
)
_ORDER_NUMBER = re.compile(r"\bORD-[a-z0-9]+(?:[-_][a-z0-9]+)*\b", flags=re.IGNORECASE)


def _identifier(value: object) -> str | None:
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return None


def correlation_term(record: "LogRecord", field: str | None = None) -> str | None:
    """Find an identifier suitable for locating related log events."""
    if (
        field is not None
        and (chosen := _identifier(record.fields.get(field))) is not None
    ):
        name = _FIELD_CHARACTERS.sub("", field).casefold()
        if name in _IDENTIFIER_FIELDS or name.endswith("id"):
            return chosen
        if embedded := _inline_identifier(chosen):
            return embedded

    identifiers = {
        _FIELD_CHARACTERS.sub("", name).casefold(): _identifier(value)
        for name, value in record.fields.items()
    }
    for name in _IDENTIFIER_FIELDS:
        if (identifier := identifiers.get(name)) is not None:
            return identifier
    return _inline_identifier(record.raw)


def _inline_identifier(text: str) -> str | None:
    marked = _MARKED_VALUE.search(text)
    if marked:
        return marked["value"].rstrip(".")
    order = _ORDER_NUMBER.search(text)
    return order.group() if order else None


def matches_correlation(raw: str, fields: dict[str, object], term: str) -> bool:
    """Match a complete identifier, even when it also prefixes a different one."""
    target = term.casefold()
    if not target:
        return False
    for name, value in fields.items():
        field = _FIELD_CHARACTERS.sub("", name).casefold()
        if (
            (field in _IDENTIFIER_FIELDS or field.endswith("id"))
            and (identifier := _identifier(value)) is not None
            and identifier.casefold() == target
        ):
            return True
    return (
        re.search(rf"(?<![\w-]){re.escape(target)}(?![\w-])", raw.casefold())
        is not None
    )
