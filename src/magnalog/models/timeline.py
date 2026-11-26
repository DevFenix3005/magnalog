"""Convert log timestamps and aggregate them into chronological buckets."""

import math
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import TYPE_CHECKING

from .operations import check_cancelled

if TYPE_CHECKING:
    from magnalog.database.models import LogRecord

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_SECONDS_PER_DAY = 24 * 60 * 60
_MICROSECONDS_PER_SECOND = 1_000_000
_MIN_SECONDS = (datetime.min.date() - _EPOCH.date()).days * _SECONDS_PER_DAY
_MAX_SECONDS = (datetime.max.date() - _EPOCH.date()).days * _SECONDS_PER_DAY + 86399
_MILLISECOND_THRESHOLD = 100_000_000_000
_MAX_BUCKETS = 120
_MAX_LEVELS = 16
_TIME_FIELDS = (
    "timestamp",
    "@timestamp",
    "ts",
    "datetime",
    "date_time",
    "event_time",
    "time",
    "hora",
    "fecha",
    "date",
)


@dataclass(frozen=True, slots=True)
class TimelineBucket:
    start: int
    end: int
    label: str
    counts: tuple[tuple[str, int], ...]

    @property
    def total(self) -> int:
        return sum(count for _, count in self.counts)


@dataclass(frozen=True, slots=True)
class Timeline:
    buckets: tuple[TimelineBucket, ...]
    time_field: str
    level_field: str | None
    invalid: int


def detect_time_field(columns: Iterable[str]) -> str | None:
    """Choose a conventional timestamp field while retaining its original spelling."""
    names = {column.casefold(): column for column in columns}
    return next((names[name] for name in _TIME_FIELDS if name in names), None)


def timestamp_seconds(value: object) -> int | None:
    """Normalize ISO timestamps, time of day and Unix timestamps to UTC seconds."""
    timestamp = timestamp_order_key(value)
    return timestamp // _MICROSECONDS_PER_SECOND if timestamp is not None else None


def timestamp_order_key(value: object) -> int | None:
    """Normalize a supported timestamp to UTC microseconds for event ordering."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return _epoch_microseconds(value)
    if not isinstance(value, str):
        return None

    text = value.strip()
    try:
        timestamp = datetime.fromisoformat(text)
    except ValueError:
        try:
            number = float(text)
        except ValueError:
            try:
                clock = time.fromisoformat(text)
            except ValueError:
                return None
            timestamp = datetime.combine(_EPOCH.date(), clock)
        else:
            return _epoch_microseconds(number)

    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=UTC)
    elapsed = timestamp - _EPOCH
    seconds = elapsed.days * _SECONDS_PER_DAY + elapsed.seconds
    if not _MIN_SECONDS <= seconds <= _MAX_SECONDS:
        return None
    return seconds * _MICROSECONDS_PER_SECOND + elapsed.microseconds


def _epoch_microseconds(value: float) -> int | None:
    if isinstance(value, int):
        scale = (
            1000 if abs(value) >= _MILLISECOND_THRESHOLD else _MICROSECONDS_PER_SECOND
        )
        microseconds = value * scale
        seconds = microseconds // _MICROSECONDS_PER_SECOND
        return microseconds if _MIN_SECONDS <= seconds <= _MAX_SECONDS else None
    if not math.isfinite(value):
        return None
    if abs(value) >= _MILLISECOND_THRESHOLD:
        value /= 1000
    seconds = math.floor(value)
    if not _MIN_SECONDS <= seconds <= _MAX_SECONDS:
        return None
    fraction = math.floor((value - seconds) * _MICROSECONDS_PER_SECOND)
    return seconds * _MICROSECONDS_PER_SECOND + min(
        fraction, _MICROSECONDS_PER_SECOND - 1
    )


def build_timeline(
    records: Iterable["LogRecord"],
    time_field: str,
    level_field: str | None = None,
    *,
    cancelled: Callable[[], bool] | None = None,
) -> Timeline:
    """Count records in one-minute UTC buckets, widening over large gaps."""
    check_cancelled(cancelled)
    width = 60
    earliest: int | None = None
    latest: int | None = None
    invalid = 0
    counts: dict[int, Counter[str]] = {}
    levels: set[str] = set()

    for record in records:
        check_cancelled(cancelled)
        seconds = timestamp_seconds(record.fields.get(time_field))
        if seconds is None:
            invalid += 1
            continue

        earliest = seconds if earliest is None else min(earliest, seconds)
        latest = seconds if latest is None else max(latest, seconds)
        old_width = width
        while latest // width - earliest // width >= _MAX_BUCKETS:
            width *= 2
        if old_width != width:
            rebinned: dict[int, Counter[str]] = {}
            for previous, levels_in_bucket in counts.items():
                index = previous * old_width // width
                rebinned.setdefault(index, Counter()).update(levels_in_bucket)
            counts = rebinned

        level = (
            _level_name(record.fields.get(level_field))
            if level_field is not None
            else "Eventos"
        )
        if len(levels) < _MAX_LEVELS or level in levels:
            levels.add(level)
        else:
            level = "Otros"
        counts.setdefault(seconds // width, Counter())[level] += 1

    check_cancelled(cancelled)
    if earliest is None or latest is None:
        return Timeline((), time_field, level_field, invalid)

    same_day = earliest // _SECONDS_PER_DAY == latest // _SECONDS_PER_DAY
    buckets = []
    for index in range(earliest // width, latest // width + 1):
        start = max(index * width, _MIN_SECONDS)
        end = min((index + 1) * width, _MAX_SECONDS + 1)
        date = _EPOCH + timedelta(seconds=start)
        clock = f"{date.hour:02d}:{date.minute:02d}"
        label = clock if same_day else f"{date.date().isoformat()} {clock}"
        by_level = counts.get(index)
        buckets.append(
            TimelineBucket(
                start, end, label, tuple(sorted(by_level.items())) if by_level else ()
            )
        )

    return Timeline(tuple(buckets), time_field, level_field, invalid)


def _level_name(value: object) -> str:
    if isinstance(value, str):
        return value.strip().upper() or "Sin nivel"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return "Sin nivel"
