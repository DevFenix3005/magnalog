from contextlib import closing
from pathlib import Path

import pytest

from magnalog.database.models import ImportResult, LogFilters, LogPage
from magnalog.database.repositories import LogRepository, LogWorkspace
from magnalog.models.investigation import FilterCondition, FilterGroup, exception_key
from magnalog.models.operations import OperationCancelled
from magnalog.models.parsers import JsonLineParser


def test_workspace_merges_pages_with_stable_order_and_original_context(
    tmp_path: Path,
) -> None:
    first = tmp_path / "service-a.log"
    second = tmp_path / "service-b.log"
    first.write_text(
        '{"when":"2026-11-26T12:00:00.850Z","message":"A1"}\n'
        '{"when":"2026-11-26T12:00:00.100Z","message":"A2"}\n'
        '{"when":"2026-11-26T12:00:00.500Z","message":"A3"}\n',
        encoding="utf-8",
    )
    second.write_text(
        '{"when":"2026-11-26T07:00:00.500-05:00","message":"B1","port":80}\n'
        '{"when":"2026-11-26T07:00:00.250-05:00","message":"B2"}\n'
        '{"message":"B3"}\n',
        encoding="utf-8",
    )

    with closing(LogWorkspace()) as workspace:
        result = workspace.import_files(
            (first, second), JsonLineParser(), time_field="when"
        )
        page = workspace.query()
        middle = workspace.query(offset=2, limit=2)
        tail = workspace.query(limit=4, last_page=True)
        with closing(workspace.iter_matching(LogFilters())) as records:
            assert next(records) == page.records[0]
        assert workspace.query() == page
        context = workspace.record_context(middle.records[1], radius=1)

    assert result == ImportResult(6, 0)
    assert page.columns == ("when", "message", "port")
    assert page.sources == (str(first), str(second))
    assert [record.fields["message"] for record in page.records] == [
        "A2",
        "B2",
        "A3",
        "B1",
        "A1",
        "B3",
    ]
    assert [record.source for record in middle.records] == [str(first), str(second)]
    assert tail.records == page.records[4:]
    assert context == ((2, '{"when":"2026-11-26T07:00:00.250-05:00","message":"B2"}'),)


def test_workspace_detects_common_fields_per_source_and_refreshes_all(
    tmp_path: Path,
) -> None:
    first = tmp_path / "before.log"
    second = tmp_path / "after.log"
    first.write_text('{"TS":1795694401000,"message":"first"}\n', encoding="utf-8")
    second.write_text(
        '{"timestamp":1795694401500,"message":"second"}\ninvalid\n',
        encoding="utf-8",
    )

    with closing(LogWorkspace()) as workspace:
        assert workspace.import_files(
            (second, first), JsonLineParser()
        ) == ImportResult(3, 1)
        with first.open("a", encoding="utf-8") as file:
            file.write('{"TS":1795694401200,"message":"third"}\n')
        with second.open("a", encoding="utf-8") as file:
            file.write('{"timestamp":1795694400500,"message":"fourth"}\n')

        assert workspace.refresh_file() == ImportResult(5, 1)
        assert workspace.refresh_file() is None
        page = workspace.query()

    assert [record.fields.get("message") for record in page.records] == [
        "fourth",
        "first",
        "third",
        "second",
        None,
    ]
    assert page.records[-1].raw == "invalid"


def test_workspace_failed_and_cancelled_imports_keep_previous_data(
    tmp_path: Path,
) -> None:
    first = tmp_path / "first.log"
    second = tmp_path / "second.log"
    broken = tmp_path / "broken.log"
    first.write_text('{"message":"first"}\n', encoding="utf-8")
    second.write_text('{"message":"second"}\n', encoding="utf-8")
    broken.write_bytes(b"\xff")
    progress: list[int] = []

    with closing(LogWorkspace()) as workspace:
        workspace.import_files((first,), JsonLineParser())
        previous = workspace.query()
        with pytest.raises(UnicodeDecodeError):
            workspace.import_files((second, broken), JsonLineParser())
        assert workspace.query() == previous

        with pytest.raises(OperationCancelled):
            workspace.import_files(
                (second, first),
                JsonLineParser(),
                on_progress=progress.append,
                cancelled=lambda: bool(progress),
            )
        assert workspace.query() == previous
    assert progress == [1]


def test_workspace_keeps_single_file_preview_and_reports_combined_progress(
    tmp_path: Path,
) -> None:
    first = tmp_path / "first.log"
    second = tmp_path / "second.log"
    first.write_text(
        '{"time":10,"message":"first"}\n{"time":5,"message":"second"}\n',
        encoding="utf-8",
    )
    second.write_text('{"time":1,"message":"third"}\n', encoding="utf-8")
    progress: list[int] = []
    preview: list[LogPage] = []

    with closing(LogWorkspace()) as workspace:
        workspace.import_files(
            (first,),
            JsonLineParser(),
            on_progress=progress.append,
            on_preview=preview.append,
        )
        assert progress == [2]
        assert preview == [workspace.query()]
        assert [row.fields["time"] for row in preview[0].records] == [10, 5]

        progress.clear()
        workspace.import_files(
            (first, second), JsonLineParser(), on_progress=progress.append
        )
        assert progress == [2, 3]


def test_workspace_rejects_shared_database_before_import(tmp_path: Path) -> None:
    first = tmp_path / "service-a.log"
    second = tmp_path / "service-b.log"
    database = tmp_path / "shared.sqlite"
    first.write_text('{"message":"first"}\n', encoding="utf-8")
    second.write_text('{"message":"second"}\n', encoding="utf-8")
    with closing(LogRepository(database)) as repository:
        repository.import_file(first, JsonLineParser())

    with closing(LogWorkspace(lambda: LogRepository(database))) as workspace:
        with pytest.raises(ValueError, match="SQLite independiente"):
            workspace.import_files((second, first), JsonLineParser())
        assert workspace.sources == ()
        with closing(LogRepository(database)) as repository:
            assert repository.query().records[0].fields == {"message": "first"}

        workspace.import_files((first,), JsonLineParser())
        workspace.import_files((second,), JsonLineParser())
        page = workspace.query()
        assert page.sources == (str(second),)
        assert page.records[0].fields == {"message": "second"}
        with pytest.raises(ValueError, match="SQLite independiente"):
            workspace.import_files((second, first), JsonLineParser())
        assert workspace.query() == page


def test_advanced_filters_are_literal_and_combine_by_group(tmp_path: Path) -> None:
    path = tmp_path / "app.ndjson"
    path.write_text(
        '{"a.b":"INFO","message":"Straße 100%","role":"frontend"}\n'
        '{"a.b":"error","message":"1000","role":"backend"}\n'
        '{"a.b":"INFO","message":"100%","role":"backend"}\n'
        '{"a.b":"info","message":"100%"}\n',
        encoding="utf-8",
    )
    filters = LogFilters(
        groups=(
            FilterGroup(
                (
                    FilterCondition("a.b", "equals", "info"),
                    FilterCondition(None, "contains", "1000"),
                ),
                mode="any",
            ),
            FilterGroup(
                (
                    FilterCondition("role", "not_contains", "back"),
                    FilterCondition("message", "contains", "STRASSE 100%"),
                )
            ),
        )
    )
    with closing(LogRepository()) as repository:
        repository.import_file(path, JsonLineParser())
        page = repository.query(filters)
        assert [record.line_number for record in page.records] == [1]
        assert tuple(repository.iter_matching(filters)) == page.records
        literal = LogFilters(
            groups=(FilterGroup((FilterCondition("a.b' OR 1=1", "contains", ""),)),)
        )
        assert repository.query(literal).total == 0


def test_advanced_filters_can_select_a_normalized_exception(tmp_path: Path) -> None:
    path = tmp_path / "app.log"
    path.write_text(
        '{"message":"failed"}\n'
        "Traceback (most recent call last):\n"
        '  File "/srv/agent.py", line 8, in run\n'
        "ValueError: bad value\n"
        '{"message":"unrelated"}\n',
        encoding="utf-8",
    )
    with closing(LogRepository()) as repository:
        repository.import_file(path, JsonLineParser(), event_start=r"^\{")
        first, _ = repository.query().records
        key = exception_key(first.raw)
        assert key is not None
        assert repository.query(LogFilters(exception_key=key)).records == (first,)
        assert repository.query(LogFilters(exception_key=key + "%")).records == ()
