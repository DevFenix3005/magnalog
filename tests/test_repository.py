import sqlite3
from contextlib import closing

import pytest

from magnalog.database.models import LogFilters
from magnalog.database.repositories import LogRepository
from magnalog.models.operations import OperationCancelled
from magnalog.models.parsers import JsonLineParser
from magnalog.models.timeline import timestamp_seconds


@pytest.fixture
def repository():
    with closing(LogRepository()) as storage:
        yield storage


def test_imports_in_batches_and_paginates(repository, tmp_path):
    path = tmp_path / "large.ndjson"
    path.write_text('{"value": 1}\n' * 2501, encoding="utf-8")
    progress = []

    result = repository.import_file(path, JsonLineParser(), on_progress=progress.append)
    page = repository.query(offset=2499, limit=2)

    assert (result.total, result.malformed) == (2501, 0)
    assert progress == [1000, 2000, 2501]
    assert page.total == 2501
    assert page.columns == ("value",)
    assert [record.line_number for record in page.records] == [2500, 2501]
    assert page.records[0].fields == {"value": 1}


def test_retains_malformed_lines_and_tracks_new_columns(repository, tmp_path):
    path = tmp_path / "mixed.ndjson"
    path.write_bytes(b'\xef\xbb\xbf{"level":"INFO"}\r\nbad JSON \r\n{"user":null}')

    result = repository.import_file(path, JsonLineParser())
    malformed = repository.query(LogFilters(status="malformed"))
    parsed = repository.query(LogFilters(status="parsed"))

    assert (result.total, result.malformed) == (3, 1)
    assert malformed.columns == parsed.columns == ("level", "user")
    assert malformed.total == 1
    record = malformed.records[0]
    assert (record.line_number, record.raw, record.fields) == (2, "bad JSON ", {})
    assert record.error
    assert parsed.total == 2
    assert parsed.records[1].fields == {"user": None}


def test_filters_use_literal_unicode_substrings_and_exact_keys(repository, tmp_path):
    path = tmp_path / "filtered.ndjson"
    path.write_text(
        '{"a.b":"Straße 100%","A.B":"INFO","extra":{"válido":true}}\n'
        '{"a.b":"calle 1000","A.B":"STRASSE","extra":null}\n'
        '{"a":{"b":"STRASSE"}}\n'
        "texto sin parsear 100%\n",
        encoding="utf-8",
    )
    repository.import_file(path, JsonLineParser())

    assert repository.query(LogFilters(text="100%")).total == 2
    assert repository.query(LogFilters(text="STRASSE", status="parsed")).total == 3
    match = repository.query(LogFilters(field="a.b", value="STRASSE"))
    assert [record.line_number for record in match.records] == [1]
    assert repository.query(LogFilters(field="a.b")).total == 2
    assert repository.query(LogFilters(field="a.b'", value="%")).total == 0
    assert repository.query(LogFilters(field="extra", value="VÁLIDO")).total == 1
    assert repository.query(LogFilters(field="extra", value="null")).total == 1
    assert (
        repository.query(LogFilters(text="100%", field="a.b", value="100")).total == 1
    )


def test_cancelled_import_restores_previous_log(repository, tmp_path):
    path = tmp_path / "replace.ndjson"
    path.write_text('{"before":true}\n', encoding="utf-8")
    repository.import_file(path, JsonLineParser())
    path.write_text('{"after":true}\n' * 2000, encoding="utf-8")
    progress = []

    with pytest.raises(OperationCancelled):
        repository.import_file(
            path,
            JsonLineParser(),
            cancelled=lambda: bool(progress),
            on_progress=progress.append,
        )

    assert progress == [1000]
    page = repository.query()
    assert page.total == 1
    assert page.columns == ("before",)
    assert page.records[0].fields == {"before": True}


def test_decoding_failure_restores_previous_log(repository, tmp_path):
    path = tmp_path / "encoding.ndjson"
    path.write_text('{"before":true}\n', encoding="utf-8")
    repository.import_file(path, JsonLineParser())
    path.write_bytes(b'{"after":true}\n' * 6000 + b"\xff")
    progress = []

    with pytest.raises(UnicodeDecodeError):
        repository.import_file(path, JsonLineParser(), on_progress=progress.append)

    assert progress
    assert repository.query().columns == ("before",)


def test_cancelled_query_can_be_retried(repository, tmp_path):
    path = tmp_path / "query.ndjson"
    path.write_text('{"level":"INFO"}\n' * 2000, encoding="utf-8")
    repository.import_file(path, JsonLineParser())
    checks = iter([False, True])
    filters = LogFilters(text="info")

    with pytest.raises(OperationCancelled):
        repository.query(filters, cancelled=lambda: next(checks, True))

    assert repository.query(filters).total == 2000


def test_empty_successful_import_replaces_previous_records(repository, tmp_path):
    path = tmp_path / "empty.ndjson"
    path.write_text('{"field":true}\n', encoding="utf-8")
    repository.import_file(path, JsonLineParser())
    path.write_bytes(b"")
    progress = []

    result = repository.import_file(path, JsonLineParser(), on_progress=progress.append)
    page = repository.query()

    assert (result.total, result.malformed) == (0, 0)
    assert progress == [0]
    assert page.total == 0
    assert page.records == page.columns == ()


def test_file_database_reopens_with_records_and_columns(tmp_path):
    database = tmp_path / "log.sqlite"
    path = tmp_path / "log.ndjson"
    path.write_text('{"level":"INFO"}\n', encoding="utf-8")
    with closing(LogRepository(database)) as repository:
        repository.import_file(path, JsonLineParser())

    with closing(LogRepository(database)) as repository:
        page = repository.query(LogFilters(field="level", value="INFO"))

    assert page.total == 1
    assert page.columns == ("level",)
    assert page.records[0].fields == {"level": "INFO"}


def test_follow_parses_only_new_complete_lines(repository, tmp_path):
    path = tmp_path / "follow.ndjson"
    path.write_bytes(b'\xef\xbb\xbf{"value":1}\r')
    parsed = []

    class RecordingParser(JsonLineParser):
        def parse(self, line):
            parsed.append(line)
            return super().parse(line)

    repository.import_file(path, RecordingParser())
    assert repository.refresh_file() is None

    with path.open("ab") as output:
        output.write(b'\n{"value":2}\r\n{"letter":"\xc3')

    assert repository.refresh_file().total == 2
    assert repository.query().columns == ("value",)

    with path.open("ab") as output:
        output.write(b'\xa9"}')

    assert repository.refresh_file() is None
    assert repository.refresh_file() is None

    with path.open("ab") as output:
        output.write(b"\n")

    assert repository.refresh_file().total == 3
    assert parsed == ['{"value":1}', '{"value":2}', '{"letter":"é"}']
    assert repository.query().records[-1].fields == {"letter": "é"}


def test_follow_updates_a_previously_displayed_unterminated_line(repository, tmp_path):
    path = tmp_path / "partial.ndjson"
    path.write_bytes(b'{"retained":1}\n{"old":2}')
    repository.import_file(path, JsonLineParser())
    assert repository.query().columns == ("retained", "old")

    with path.open("ab") as output:
        output.write(b' trailing\n{"new":3}\n{"not_yet":4}')

    result = repository.refresh_file()
    page = repository.query()
    assert (result.total, result.malformed) == (3, 1)
    assert page.columns == ("retained", "new")
    assert [record.line_number for record in page.records] == [1, 2, 3]
    assert page.records[1].raw == '{"old":2} trailing'


def test_follow_reloads_truncated_replaced_and_rewritten_files(repository, tmp_path):
    path = tmp_path / "rotating.ndjson"
    path.write_bytes(b'{"first":1}\n' * 3)
    repository.import_file(path, JsonLineParser())

    path.write_bytes(b'{"second":2}\n')
    assert repository.refresh_file().total == 1
    assert repository.query().columns == ("second",)

    path.write_bytes(b'{"third":3}\n' * 4)
    assert repository.refresh_file().total == 4
    assert repository.query().columns == ("third",)

    rotated = tmp_path / "new.ndjson"
    rotated.write_bytes(b'{"fourth":4}\n' * 4)
    rotated.replace(path)
    assert repository.refresh_file().total == 4
    assert repository.query().columns == ("fourth",)


def test_follow_starts_after_growth_consumed_during_import(repository, tmp_path):
    path = tmp_path / "growing.ndjson"
    path.write_bytes(b'{"before":1}\n' * 2000)

    def append_during_import(total):
        if total == 1000:
            with path.open("ab") as output:
                output.write(b'{"during":2}\n')

    result = repository.import_file(
        path, JsonLineParser(), on_progress=append_during_import
    )
    assert result.total == 2001
    assert repository.refresh_file() is None
    assert repository.query(last_page=True).records[-1].fields == {"during": 2}


def test_import_previews_respect_filters_and_can_be_cancelled(repository, tmp_path):
    initial = tmp_path / "initial.ndjson"
    initial.write_bytes(b'{"previous":true}\n')
    repository.import_file(initial, JsonLineParser())

    path = tmp_path / "preview.ndjson"
    path.write_bytes(b'{"level":"info"}\n{"level":"error"}\n' * 1250)
    previews = []
    progress = []

    with pytest.raises(OperationCancelled):
        repository.import_file(
            path,
            JsonLineParser(),
            on_progress=progress.append,
            on_preview=previews.append,
            preview_enabled=lambda: len(progress) >= 2,
            preview_filters=LogFilters(field="level", value="error"),
            preview_limit=3,
            cancelled=lambda: bool(previews),
        )

    assert progress == [1000, 2000]
    assert len(previews) == 1
    assert previews[0].total == 1000
    assert [record.line_number for record in previews[0].records] == [2000]
    assert repository.query().columns == ("previous",)


def test_query_last_page_preserves_file_order_and_page_alignment(repository, tmp_path):
    path = tmp_path / "filtered-tail.ndjson"
    path.write_bytes(b'{"level":"info"}\n{"level":"error"}\n' * 8)
    repository.import_file(path, JsonLineParser())

    filters = LogFilters(text="error")
    page = repository.query(filters, last_page=True, limit=3)
    assert page.total == 8
    assert [record.line_number for record in page.records] == [14, 16]
    assert repository.query(filters, last_page=True, limit=2).records == page.records
    assert repository.query(LogFilters(text="absent"), last_page=True).records == ()


def test_multiline_events_preserve_physical_ranges_and_context(repository, tmp_path):
    path = tmp_path / "events.log"
    path.write_bytes(
        b'unattached\r\nother orphan\r\n{"level":"ERROR"}\r\ntrace detail\r\n'
        b'\r\n{"level":"INFO"}\r\nlast line without newline'
    )
    progress = []
    result = repository.import_file(
        path, JsonLineParser(), event_start=r"^\{", on_progress=progress.append
    )

    assert (result.total, result.malformed) == (3, 1)
    assert progress == [7]
    orphan, error, info = repository.query().records
    assert (orphan.line_number, orphan.end_line, orphan.raw) == (
        1,
        2,
        "unattached\nother orphan",
    )
    assert orphan.error
    assert error.fields == {"level": "ERROR"}
    assert (error.line_number, error.end_line, error.raw) == (
        3,
        5,
        '{"level":"ERROR"}\ntrace detail\n',
    )
    assert repository.query(LogFilters(text="trace detail")).records == (error,)
    assert repository.record_context(info, radius=2) == ((4, "trace detail"), (5, ""))
    assert repository.record_context(error, radius=1) == (
        (2, "other orphan"),
        (6, '{"level":"INFO"}'),
    )


def test_follow_updates_the_open_event_and_handles_an_unterminated_header(
    repository, tmp_path
):
    path = tmp_path / "stack.log"
    path.write_bytes(b'\xef\xbb\xbf{"level":"ERROR"}\r\ntrace\r\n{"level":"maybe"}')
    repository.import_file(path, JsonLineParser(), event_start=r"^\{.*\}$")

    with path.open("ab") as output:
        output.write(b' actually a continuation\r\n{"level":"INFO"}\n')

    assert repository.refresh_file().total == 2
    error, info = repository.query().records
    assert (error.line_number, error.end_line) == (1, 3)
    assert error.raw.endswith('{"level":"maybe"} actually a continuation')
    assert (info.line_number, info.end_line, info.fields) == (
        4,
        None,
        {"level": "INFO"},
    )

    with path.open("ab") as output:
        output.write(b"trailing byte \xc3")

    assert repository.refresh_file() is None
    assert repository.query().records[-1] == info
    with path.open("ab") as output:
        output.write(b'\xa9\n{"level":"next"}\n')

    assert repository.refresh_file().total == 3
    _, info, following = repository.query().records
    assert (info.line_number, info.end_line) == (4, 5)
    assert info.raw.endswith("trailing byte é")
    assert following.line_number == 6

    path.write_bytes(b'{"rotated":true}\ncontinued\n')
    assert repository.refresh_file().total == 1
    assert repository.query().records[0].end_line == 2


def test_time_filter_and_iterator_share_bounds_and_order(repository, tmp_path):
    path = tmp_path / "dated.log"
    path.write_bytes(
        b'{"ts":"2026-01-01T00:00:00Z","id":0}\n'
        b'{"ts":"2026-01-01T02:00:01+02:00","id":1}\n'
        b'{"ts":"2026-01-01T00:00:02Z","id":2}\n'
        b'{"ts":"2026-01-01T00:00:03Z","id":3}\n'
        b'{"ts":"malformed time","id":4}\n'
        b'{"id":5}\n'
    )
    repository.import_file(path, JsonLineParser())
    filters = LogFilters(
        time_field="ts",
        time_start=timestamp_seconds("2026-01-01T00:00:01Z"),
        time_end=timestamp_seconds("2026-01-01T00:00:03Z"),
    )

    page = repository.query(filters)
    assert page.total == 2
    assert repository.columns == ("ts", "id")
    assert [record.fields["id"] for record in page.records] == [1, 2]
    assert tuple(repository.iter_matching(filters)) == page.records
    with closing(repository.iter_matching(filters)) as limited:
        assert next(limited) == page.records[0]
    assert repository.query().total == 6


def test_cancelled_follow_restores_the_original_multiline_event(repository, tmp_path):
    path = tmp_path / "cancel-follow.log"
    path.write_bytes(b'{"level":"ERROR"}\ntrace\n')
    repository.import_file(path, JsonLineParser(), event_start=r"^\{")
    original = repository.query()
    with path.open("ab") as output:
        output.write(b'{"level":"INFO"}\n')

    checks = iter((False, False, False, True))
    with pytest.raises(OperationCancelled):
        repository.refresh_file(cancelled=lambda: next(checks, True))

    assert repository.query() == original
    assert repository.refresh_file().total == 2


def test_old_sqlite_database_reopens_without_losing_records(tmp_path):
    database = tmp_path / "old.sqlite"
    with closing(sqlite3.connect(database)) as connection:
        connection.executescript("""
            CREATE TABLE log_records (
                line_number INTEGER PRIMARY KEY,
                raw TEXT NOT NULL,
                fields TEXT NOT NULL,
                error TEXT
            );
            INSERT INTO log_records VALUES (1, 'previous log', '{}', NULL);
        """)

    with closing(LogRepository(database)) as repository:
        record = repository.query().records[0]
        assert (record.line_number, record.end_line, record.raw) == (
            1,
            None,
            "previous log",
        )
