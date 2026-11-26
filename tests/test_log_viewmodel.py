import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QBrush
from pytestqt.qtbot import QtBot

from magnalog.models.highlighting import HighlightRule
from magnalog.models.investigation import FilterCondition, FilterGroup
from magnalog.models.profiles import ParserSettings, ProfileStore
from magnalog.viewmodels.log_viewmodel import LogViewModel


@pytest.fixture
def viewmodel(tmp_path: Path) -> Iterator[LogViewModel]:
    model = LogViewModel(ProfileStore(tmp_path / "profiles.json"))
    try:
        yield model
    finally:
        model.shutdown()


def test_import_and_navigate_pages(
    qtbot: QtBot, viewmodel: LogViewModel, tmp_path: Path
) -> None:
    path = tmp_path / "access.jsonl"
    path.write_text('{"status": 200}\n' * 201 + "incomplete\n", encoding="utf-8")

    with (
        qtbot.waitSignal(viewmodel.busy_changed, check_params_cb=lambda busy: not busy),
        qtbot.waitSignal(viewmodel.import_finished) as imported,
    ):
        viewmodel.load_file(str(path), strategy="json")

    assert imported.args == [202, 1]
    assert viewmodel.table.rowCount() == 200
    assert viewmodel.table.columns == ("status",)

    with qtbot.waitSignal(viewmodel.page_changed) as page:
        viewmodel.next_page()

    assert page.args == [201, 202, 202]
    assert viewmodel.table.rowCount() == 2
    assert viewmodel.table.data(viewmodel.table.index(1, 0)) == 202

    with qtbot.waitSignal(viewmodel.page_changed) as page:
        viewmodel.previous_page()

    assert page.args == [1, 200, 202]


def test_cancelled_or_failed_import_preserves_the_current_page(
    qtbot: QtBot, viewmodel: LogViewModel, tmp_path: Path
) -> None:
    path = tmp_path / "service.log"
    path.write_text("INFO|Mensaje original\n", encoding="utf-8")
    with qtbot.waitSignal(
        viewmodel.busy_changed, check_params_cb=lambda busy: not busy
    ):
        viewmodel.load_file(str(path), strategy="delimiter", delimiter="|")

    with qtbot.waitSignal(viewmodel.error_occurred):
        viewmodel.load_file(str(path), strategy="regex", pattern="[")

    def cancel_on_start(importing: bool) -> None:
        if importing:
            viewmodel.cancel_import()

    viewmodel.importing_changed.connect(cancel_on_start)
    with qtbot.waitSignal(viewmodel.import_cancelled):
        viewmodel.load_file(str(path), strategy="json")

    assert viewmodel.table.rowCount() == 1
    assert viewmodel.table.data(viewmodel.table.index(0, 2)) == "Mensaje original"


def test_reload_uses_the_same_parser_and_preserves_filters(
    qtbot: QtBot, viewmodel: LogViewModel, tmp_path: Path
) -> None:
    path = tmp_path / "service.log"
    path.write_text("INFO|Inicio\nERROR|Anterior\n", encoding="utf-8")
    with qtbot.waitSignal(
        viewmodel.busy_changed, check_params_cb=lambda busy: not busy
    ):
        viewmodel.load_file(
            str(path), strategy="delimiter", delimiter="|", fields="nivel, mensaje"
        )

    with qtbot.waitSignal(viewmodel.page_changed):
        viewmodel.set_filters("", "nivel", "error", "all")

    path.write_text("INFO|Nueva sesión\nERROR|Nuevo mensaje\n", encoding="utf-8")
    with qtbot.waitSignal(
        viewmodel.busy_changed, check_params_cb=lambda busy: not busy
    ):
        viewmodel.reload_file()

    assert viewmodel.table.rowCount() == 1
    assert viewmodel.table.columns == ("nivel", "mensaje")
    assert viewmodel.table.data(viewmodel.table.index(0, 2)) == "Nuevo mensaje"


def test_follow_shows_the_latest_matching_lines_as_the_file_grows(
    qtbot: QtBot, viewmodel: LogViewModel, tmp_path: Path
) -> None:
    path = tmp_path / "stream.log"
    path.write_text("ERROR|Anterior\n" * 203, encoding="utf-8")
    viewmodel.set_following(True)
    with qtbot.waitSignal(
        viewmodel.busy_changed, check_params_cb=lambda busy: not busy
    ):
        viewmodel.load_file(str(path), strategy="delimiter", delimiter="|")

    assert viewmodel.table.rowCount() == 3
    assert viewmodel.table.data(viewmodel.table.index(0, 0)) == 201

    with qtbot.waitSignal(viewmodel.page_changed):
        viewmodel.set_filters("error", None, "", "all")

    with (
        qtbot.waitSignals(
            [viewmodel.follow_refreshed, viewmodel.follow_view_requested], timeout=5000
        ),
        path.open("a", encoding="utf-8") as stream,
    ):
        stream.write("INFO|Ocultar\nERROR|Actual\n")

    assert viewmodel.table.rowCount() == 4
    assert viewmodel.table.data(viewmodel.table.index(3, 0)) == 205
    assert viewmodel.table.data(viewmodel.table.index(3, 2)) == "Actual"

    viewmodel.set_following(False)
    with (
        qtbot.waitSignal(
            viewmodel.follow_refreshed, raising=False, timeout=900
        ) as follow,
        path.open("a", encoding="utf-8") as stream,
    ):
        stream.write("ERROR|En pausa\n")

    assert not follow.signal_triggered
    assert viewmodel.table.rowCount() == 4


def test_follow_shows_a_preview_before_import_finishes(
    qtbot: QtBot, viewmodel: LogViewModel, tmp_path: Path
) -> None:
    path = tmp_path / "large.log"
    path.write_text("INFO Inicio\n" * 1201, encoding="utf-8")
    events: list[tuple[str, int]] = []

    def record_visible_page() -> None:
        last_row = viewmodel.table.rowCount() - 1
        line = viewmodel.table.data(viewmodel.table.index(last_row, 0))
        if isinstance(line, int):
            events.append(("visible", line))

    viewmodel.follow_view_requested.connect(record_visible_page)
    viewmodel.import_finished.connect(
        lambda total, _: events.append(("imported", total))
    )
    viewmodel.set_following(True)
    with qtbot.waitSignal(
        viewmodel.busy_changed, check_params_cb=lambda busy: not busy
    ):
        viewmodel.load_file(str(path), strategy="delimiter")

    assert events[0] == ("visible", 1000)
    assert events[-2:] == [("imported", 1201), ("visible", 1201)]


def test_reload_reparses_the_same_file_with_updated_settings(
    qtbot: QtBot, viewmodel: LogViewModel, tmp_path: Path
) -> None:
    path = tmp_path / "mixed.log"
    path.write_text('{"level":"INFO","message":"Inicio"}\n', encoding="utf-8")
    with qtbot.waitSignal(
        viewmodel.busy_changed, check_params_cb=lambda busy: not busy
    ):
        viewmodel.load_file(str(path), strategy="delimiter", delimiter="|")
    assert viewmodel.table.columns == ("field_1",)

    with qtbot.waitSignal(
        viewmodel.busy_changed, check_params_cb=lambda busy: not busy
    ):
        viewmodel.reload_file(strategy="json")
    assert viewmodel.table.columns == ("level", "message")
    assert viewmodel.table.data(viewmodel.table.index(0, 1)) == "INFO"

    with qtbot.waitSignal(viewmodel.error_occurred):
        viewmodel.reload_file(strategy="regex", pattern="[")
    assert viewmodel.table.columns == ("level", "message")


def test_multiline_search_highlight_and_original_context(
    qtbot: QtBot, viewmodel: LogViewModel, tmp_path: Path
) -> None:
    path = tmp_path / "service.log"
    before = "14:31:00|INFO|Inicio"
    error = "14:32:00|ERROR|Falló la petición"
    after = "14:33:00|INFO|Reintentando"
    trace = "Traceback\n  consultar()\nTimeoutError: inventario"
    path.write_text(f"{before}\n{error}\n{trace}\n{after}\n", encoding="utf-8")
    viewmodel.set_highlight_rules((HighlightRule("TimeoutError", "#FFE25C"),))
    with qtbot.waitSignal(
        viewmodel.busy_changed, check_params_cb=lambda busy: not busy
    ):
        viewmodel.load_file(
            str(path),
            strategy="delimiter",
            delimiter="|",
            fields="hora,nivel,mensaje",
            event_start=r"^\d{2}:\d{2}:\d{2}\|",
        )
    assert viewmodel.table.rowCount() == 3

    with qtbot.waitSignal(viewmodel.page_changed):
        viewmodel.set_filters("timeouterror", None, "", "all")
    assert viewmodel.table.rowCount() == 1
    index = viewmodel.table.index(0, 0)
    assert viewmodel.table.data(index) == "2–5"
    brush = viewmodel.table.data(index, Qt.ItemDataRole.BackgroundRole)
    assert isinstance(brush, QBrush) and brush.color().name() == "#ffe25c"

    with qtbot.waitSignal(viewmodel.detail_ready) as detail:
        viewmodel.request_detail(0)
    assert detail.args is not None
    record, context = detail.args
    assert record.raw == f"{error}\n{trace}"
    assert record.fields["nivel"] == "ERROR"
    assert context == ((1, before), (6, after))


def test_live_trace_updates_the_existing_event_and_current_search(
    qtbot: QtBot, viewmodel: LogViewModel, tmp_path: Path
) -> None:
    path = tmp_path / "live.log"
    path.write_text("ERROR|Fallo de inventario\n", encoding="utf-8")
    viewmodel.set_following(True)
    with qtbot.waitSignal(
        viewmodel.busy_changed, check_params_cb=lambda busy: not busy
    ):
        viewmodel.load_file(
            str(path),
            strategy="delimiter",
            delimiter="|",
            event_start=r"^(ERROR|INFO)\|",
        )
    assert viewmodel.table.rowCount() == 1

    with qtbot.waitSignal(viewmodel.page_changed):
        viewmodel.set_filters("TimeoutError", None, "", "all")
    assert viewmodel.table.rowCount() == 0

    with (
        qtbot.waitSignal(viewmodel.follow_refreshed, timeout=5000) as refreshed,
        path.open("a", encoding="utf-8") as stream,
    ):
        stream.write("Traceback\n  consultar()\nTimeoutError\n")
    assert refreshed.args == [1, 0]
    assert viewmodel.table.rowCount() == 1
    record = viewmodel.table.record_at(0)
    assert record is not None and record.line_number == 1 and record.end_line == 4


def test_timeline_filter_and_export_include_all_pages(
    qtbot: QtBot, viewmodel: LogViewModel, tmp_path: Path
) -> None:
    path = tmp_path / "timeline.ndjson"
    path.write_text(
        '{"time":"14:32:09","level":"ERROR"}\n' * 203
        + '{"time":"14:34:00","level":"INFO"}\n',
        encoding="utf-8",
    )
    with qtbot.waitSignal(
        viewmodel.busy_changed, check_params_cb=lambda busy: not busy
    ):
        viewmodel.load_file(str(path), strategy="json")

    with qtbot.waitSignal(viewmodel.timeline_ready) as chart:
        viewmodel.request_timeline("time", "level")
    assert chart.args is not None
    timeline = chart.args[0]
    first = timeline.buckets[0]
    assert first.counts == (("ERROR", 203),)
    with qtbot.waitSignal(viewmodel.page_changed) as page:
        viewmodel.apply_time_range("time", first.start, first.end)
    assert page.args == [1, 200, 203]

    result = tmp_path / "filtered.ndjson"
    with qtbot.waitSignal(viewmodel.export_finished) as exported:
        viewmodel.export_results(str(result), "ndjson")
    assert exported.args == [203, str(result)]
    rows = [
        json.loads(line) for line in result.read_text(encoding="utf-8").splitlines()
    ]
    assert len(rows) == 203
    assert rows[-1]["line_start"] == 203
    assert all(row["fields"]["level"] == "ERROR" for row in rows)

    original = path.read_bytes()
    with qtbot.waitSignal(viewmodel.error_occurred):
        viewmodel.export_results(str(path), "ndjson")
    assert path.read_bytes() == original


def test_profiles_persist_formats_and_rules(viewmodel: LogViewModel) -> None:
    settings = ParserSettings(
        "delimiter", delimiter="|", fields="level,message", event_start=r"^\d+"
    )
    rules = (HighlightRule("WARN", "#FFD158"),)
    viewmodel.set_highlight_rules(rules)
    viewmodel.save_profile("Servicio API", settings)
    [profile] = viewmodel.profiles
    assert profile.parser == settings
    assert profile.highlights == rules

    viewmodel.set_highlight_rules(())
    viewmodel.apply_profile(profile)
    assert viewmodel.highlight_rules == rules
    viewmodel.delete_profile(profile.name)
    assert viewmodel.profiles == ()


def test_invalid_profile_file_reports_the_error_and_is_preserved(
    qtbot: QtBot, viewmodel: LogViewModel, tmp_path: Path
) -> None:
    path = tmp_path / "profiles.json"
    original = b'{"profiles": invalid}'
    path.write_bytes(original)

    with qtbot.waitSignal(viewmodel.error_occurred) as failed:
        viewmodel.save_profile("Servicio API", ParserSettings())

    assert failed.args == [
        "No se pudo guardar el perfil. El archivo de perfiles no contiene JSON válido."
    ]
    assert path.read_bytes() == original


def test_combining_files_supports_saved_filters_correlation_and_bookmarks(
    qtbot: QtBot, viewmodel: LogViewModel, tmp_path: Path
) -> None:
    gateway = tmp_path / "gateway.ndjson"
    pagos = tmp_path / "pagos.ndjson"
    gateway.write_text(
        '{"timestamp":"2026-11-25T14:32:01.900Z","request_id":"REQ-1051","level":"INFO","message":"Pedido recibido"}\n',
        encoding="utf-8",
    )
    pagos.write_text(
        '{"timestamp":"2026-11-25T14:32:01.100Z","request_id":"REQ-1051","level":"ERROR","message":"TimeoutError"}\n'
        '{"timestamp":"2026-11-25T14:32:02.000Z","request_id":"REQ-1020","level":"WARN","message":"Otro pedido"}\n'
        '{"timestamp":"2026-11-25T14:32:04.500Z","request_id":"REQ-10510","level":"INFO","message":"Identificador parecido"}\n',
        encoding="utf-8",
    )
    with qtbot.waitSignal(
        viewmodel.busy_changed, check_params_cb=lambda busy: not busy
    ):
        viewmodel.load_files(
            (str(gateway), str(pagos)), settings=ParserSettings(strategy="json")
        )

    assert viewmodel.table.rowCount() == 4
    assert viewmodel.table.data(viewmodel.table.index(0, 1)) == "pagos.ndjson"
    assert viewmodel.table.data(viewmodel.table.index(1, 1)) == "gateway.ndjson"

    groups = (
        FilterGroup(
            (
                FilterCondition("level", "equals", "ERROR"),
                FilterCondition("level", "equals", "WARN"),
            ),
            "any",
        ),
        FilterGroup((FilterCondition("message", "contains", "timeout"),)),
    )
    viewmodel.save_search("Errores de pagos", groups)
    assert viewmodel.saved_searches[0].groups == groups

    with qtbot.waitSignal(viewmodel.page_changed):
        viewmodel.set_filter_groups(groups)
    assert viewmodel.table.rowCount() == 1
    viewmodel.set_bookmark(0, "primer fallo")
    assert viewmodel.table.data(viewmodel.table.index(0, 0)) == "★ 1"
    assert viewmodel.bookmark_note(0) == "primer fallo"

    with qtbot.waitSignal(viewmodel.page_changed):
        viewmodel.correlate(0, 3)
    assert viewmodel.table.rowCount() == 2
    assert viewmodel.filter_groups == ()

    output = tmp_path / "evidencia.ndjson"
    with qtbot.waitSignal(viewmodel.export_finished):
        viewmodel.export_bookmarks(str(output), "ndjson")
    exported = json.loads(output.read_text(encoding="utf-8"))
    assert exported["source"] == str(pagos.resolve())
    assert exported["note"] == "primer fallo"
    assert exported["fields"]["request_id"] == "REQ-1051"


def test_repeated_exception_group_filters_the_table(
    qtbot: QtBot, viewmodel: LogViewModel, tmp_path: Path
) -> None:
    path = tmp_path / "trace.log"
    path.write_text(
        "14:32:00|ERROR|Reserva fallida\n"
        "Traceback (most recent call last):\n"
        '  File "/app/inventory.py", line 14, in reserve\nTimeoutError: ORD-1001\n'
        "14:33:00|INFO|Nuevo intento\n"
        "14:34:00|ERROR|Reserva fallida\n"
        "Traceback (most recent call last):\n"
        '  File "/app/inventory.py", line 17, in reserve\nTimeoutError: ORD-1002\n',
        encoding="utf-8",
    )
    with qtbot.waitSignal(
        viewmodel.busy_changed, check_params_cb=lambda busy: not busy
    ):
        viewmodel.load_file(
            str(path),
            strategy="delimiter",
            delimiter="|",
            fields="time,level,message",
            event_start=r"^\d{2}:\d{2}:\d{2}\|",
        )

    with qtbot.waitSignal(viewmodel.exception_groups_ready) as ready:
        viewmodel.request_exception_groups()
    assert ready.args is not None
    [group] = ready.args[0]
    assert group.exception_type == "TimeoutError"
    assert group.count == 2
    with qtbot.waitSignal(viewmodel.page_changed):
        viewmodel.apply_exception_group(group.key)
    assert viewmodel.table.rowCount() == 2
