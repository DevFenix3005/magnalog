import csv
import json
from datetime import UTC, datetime

import pytest

from magnalog.database.models import LogRecord
from magnalog.models.export import export_records
from magnalog.models.operations import OperationCancelled
from magnalog.models.timeline import build_timeline, timestamp_seconds


def test_timestamp_normalizes_offsets_and_epoch_units():
    expected = int(datetime(2024, 1, 1, 10, tzinfo=UTC).timestamp())
    assert timestamp_seconds(" 2024-01-01T12:00:00.999+02:00 ") == expected
    assert timestamp_seconds("2024-01-01 10:00:00") == expected
    assert timestamp_seconds("20240101") == timestamp_seconds("2024-01-01")
    assert timestamp_seconds("2024-01-01T10:00:00Z") == expected
    assert timestamp_seconds(expected) == expected
    assert timestamp_seconds(str(expected * 1000 + 999)) == expected
    assert timestamp_seconds("12:30:23,424") == 45023
    assert timestamp_seconds(-0.2) == -1


@pytest.mark.parametrize(
    "value", [True, None, "malformed", "2024-02-30", "NaN", 10**1024]
)
def test_timestamp_rejects_invalid_values(value):
    assert timestamp_seconds(value) is None


def test_timeline_counts_levels_and_preserves_gaps():
    records = [
        LogRecord(1, "", {"at": "14:34:00", "level": "info"}, None),
        LogRecord(2, "", {"at": "14:32:08", "level": "ERROR"}, None),
        LogRecord(3, "", {"at": "14:32:59", "level": "error"}, None),
        LogRecord(4, "", {"at": "14:32:32"}, None),
        LogRecord(5, "", {}, "Error de parseo"),
    ]

    timeline = build_timeline(iter(records), "at", "level")

    assert timeline.invalid == 1
    assert [bucket.label for bucket in timeline.buckets] == ["14:32", "14:33", "14:34"]
    assert [bucket.total for bucket in timeline.buckets] == [3, 0, 1]
    first_bucket = timeline.buckets[0]
    assert first_bucket.counts == (("ERROR", 2), ("Sin nivel", 1))
    assert first_bucket.start == timestamp_seconds("14:32:00")
    assert first_bucket.end == timestamp_seconds("14:33:00")


def test_widened_timeline_keeps_out_of_order_events():
    records = (
        LogRecord(1, "", {"timestamp": "2030-01-01T00:00:00Z"}, None),
        LogRecord(2, "", {"timestamp": "2030-01-01T00:01:00Z"}, None),
        LogRecord(3, "", {"timestamp": "2000-01-01T00:00:00Z"}, None),
    )

    timeline = build_timeline(iter(records), "timestamp")

    assert 1 < len(timeline.buckets) <= 120
    assert sum(bucket.total for bucket in timeline.buckets) == 3
    assert timeline.buckets[0].total == 1
    assert timeline.buckets[-1].counts == (("Eventos", 2),)


def test_export_preserves_multiline_entries_and_disambiguates_column_names(tmp_path):
    raw = 'ERROR "falló"\n  Primera línea\n\nTimeoutError: sin respuesta'
    fields = {"detail": {"fuente": "conexión"}, "line_start": "3, 5", "missing": None}
    record = LogRecord(5, raw, fields, None, end_line=8)
    csv_path = tmp_path / "resultados.csv"
    json_path = tmp_path / "resultados.ndjson"
    columns = ("line_start", "detail", "missing", "absent")

    assert export_records(csv_path, "csv", columns, iter((record,))) == 1
    assert export_records(json_path, "ndjson", columns, iter((record,))) == 1

    with csv_path.open(encoding="utf-8", newline="") as stream:
        (row,) = csv.DictReader(stream)
        assert row == {
            "line_start": "5",
            "line_end": "8",
            "raw": raw,
            "error": "",
            "campo:line_start": "3, 5",
            "campo:detail": '{"fuente": "conexión"}',
            "campo:missing": "null",
            "campo:absent": "",
        }

    text = json_path.read_text(encoding="utf-8")
    assert len(text.splitlines()) == 1
    assert json.loads(text) == {
        "line_start": 5,
        "line_end": 8,
        "raw": raw,
        "error": None,
        "fields": fields,
    }


def test_cancelled_export_leaves_destination_intact(tmp_path):
    destination = tmp_path / "resultados.ndjson"
    destination.write_text("anterior", encoding="utf-8")
    cancelled = False

    def records():
        nonlocal cancelled
        yield LogRecord(1, "primero", {}, None)
        cancelled = True
        yield LogRecord(2, "segundo", {}, None)

    with pytest.raises(OperationCancelled):
        export_records(
            destination, "ndjson", (), records(), cancelled=lambda: cancelled
        )

    assert destination.read_text(encoding="utf-8") == "anterior"
    assert list(tmp_path.iterdir()) == [destination]


def test_failed_export_does_not_leave_a_partial_result(tmp_path):
    destination = tmp_path / "resultados.csv"

    def records():
        yield LogRecord(1, "primero", {}, None)
        raise OSError("error de lectura")

    with pytest.raises(OSError, match="error de lectura"):
        export_records(destination, "csv", (), records())

    assert list(tmp_path.iterdir()) == []
