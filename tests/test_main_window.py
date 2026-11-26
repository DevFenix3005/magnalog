from collections.abc import Iterator
from json import dumps
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction, QKeySequence
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableView,
    QTreeWidget,
    QWidget,
)
from pytest import MonkeyPatch, fixture
from pytestqt.qtbot import QtBot

from magnalog.models.profiles import ProfileStore
from magnalog.viewmodels.log_viewmodel import LogViewModel
from magnalog.views.analysis_dialogs import (
    LogDetailDialog,
    ProfilesDialog,
    TimelineDialog,
)
from magnalog.views.highlight_dialog import HighlightDialog
from magnalog.views.investigation_dialogs import (
    AdvancedFiltersDialog,
    BookmarksDialog,
    ExceptionGroupsDialog,
)
from magnalog.views.main_window import MainWindow


@fixture
def log_window(
    qtbot: QtBot, tmp_path: Path
) -> Iterator[tuple[MainWindow, LogViewModel]]:
    viewmodel = LogViewModel(ProfileStore(tmp_path / "profiles.json"))
    try:
        window = MainWindow(viewmodel)
        qtbot.addWidget(window)
        window.show()
        yield window, viewmodel
    finally:
        viewmodel.shutdown()


def test_open_filter_and_reload_from_the_window(
    qtbot: QtBot,
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    log_window: tuple[MainWindow, LogViewModel],
) -> None:
    log = tmp_path / "servicio.log"
    log.write_text(
        "INFO|Inició el servicio\nWARN|Reintentando\nSin separador\n", encoding="utf-8"
    )
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(log), ""))

    window, viewmodel = log_window
    separator = window.findChild(QComboBox, "separator")
    separator.setCurrentIndex(separator.findData("|"))
    window.findChild(QLineEdit, "fieldNames").setText("nivel, mensaje")
    open_button = window.findChild(QPushButton, "openFile")
    reload_button = window.findChild(QPushButton, "reloadFile")
    assert not reload_button.isEnabled()
    with qtbot.waitSignal(
        viewmodel.page_changed,
        timeout=5000,
        check_params_cb=lambda *page: page == (1, 3, 3),
    ):
        qtbot.mouseClick(open_button, Qt.MouseButton.LeftButton)

    table = window.findChild(QTableView, "logTable")
    assert table.model() is viewmodel.table
    assert table.model().rowCount() == 3
    file_label = window.findChild(QLabel, "sourceFile")
    qtbot.waitUntil(lambda: file_label.text() == "servicio.log")

    filter_field = window.findChild(QComboBox, "filterField")
    filter_field.setCurrentIndex(filter_field.findData("nivel"))
    filter_value = window.findChild(QLineEdit, "filterValue")
    filter_value.setText("warn")
    apply_button = window.findChild(QPushButton, "applyFilters")
    qtbot.waitUntil(apply_button.isEnabled)
    with qtbot.waitSignal(
        viewmodel.page_changed,
        timeout=5000,
        check_params_cb=lambda *page: page == (1, 1, 1),
    ):
        qtbot.mouseClick(apply_button, Qt.MouseButton.LeftButton)

    model = table.model()
    visible_values = [
        model.data(model.index(0, column)) for column in range(model.columnCount())
    ]
    assert "WARN" in visible_values
    assert "Reintentando" in visible_values

    with log.open("a", encoding="utf-8") as stream:
        stream.write("WARN|Conexión agotada\n")
    qtbot.waitUntil(reload_button.isEnabled)
    with qtbot.waitSignal(
        viewmodel.page_changed,
        timeout=5000,
        check_params_cb=lambda *page: page == (1, 2, 2),
    ):
        qtbot.mouseClick(reload_button, Qt.MouseButton.LeftButton)

    assert filter_field.currentData() == "nivel"
    assert filter_value.text() == "warn"
    assert file_label.text() == "servicio.log"


def test_reload_reparses_using_visible_settings_and_shows_detail(
    qtbot: QtBot,
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    log_window: tuple[MainWindow, LogViewModel],
) -> None:
    log = tmp_path / "trace.log"
    log.write_text("INFO inicio\n  traza\nERROR detenido\n", encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(log), ""))
    window, viewmodel = log_window
    with qtbot.waitSignal(
        viewmodel.page_changed, check_params_cb=lambda *page: page == (1, 3, 3)
    ):
        window.findChild(QPushButton, "openFile").click()

    strategy = window.findChild(QComboBox, "strategy")
    strategy.setCurrentIndex(strategy.findData("regex"))
    pattern = window.findChild(QLineEdit, "parsePattern")
    reload_button = window.findChild(QPushButton, "reloadFile")
    pattern.setText("[")
    reload_button.click()
    assert window.statusBar().currentMessage().startswith("Expresión regular inválida")
    assert viewmodel.table.rowCount() == 3

    pattern.setText(r"(?P<nivel>\w+) (?P<mensaje>.+)")
    window.findChild(QCheckBox, "groupLines").setChecked(True)
    reload_button.click()
    assert "inicio de cada evento" in window.statusBar().currentMessage()
    assert viewmodel.table.rowCount() == 3

    window.findChild(QLineEdit, "eventStartPattern").setText(r"^(?:INFO|ERROR)\b")
    with qtbot.waitSignal(
        viewmodel.page_changed, check_params_cb=lambda *page: page == (1, 2, 2)
    ):
        reload_button.click()
    assert viewmodel.table.columns == ("nivel", "mensaje")

    table = window.findChild(QTableView, "logTable")
    table.setCurrentIndex(viewmodel.table.index(0, 0))
    with qtbot.waitSignal(viewmodel.detail_ready):
        window.findChild(QPushButton, "openDetail").click()
    dialog = window.findChild(LogDetailDialog)
    assert (
        dialog.findChild(QPlainTextEdit, "eventRawText").toPlainText()
        == "INFO inicio\n  traza"
    )
    assert (
        "ERROR detenido"
        in dialog.findChild(QPlainTextEdit, "eventContext").toPlainText()
    )
    dialog.close()


def test_timeline_range_can_be_exported_and_cleared(
    qtbot: QtBot,
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    log_window: tuple[MainWindow, LogViewModel],
) -> None:
    log = tmp_path / "timeline.log"
    log.write_text(
        "14:32:00 INFO inicio\n14:33:00 WARN aviso\n14:33:09 ERROR fallo\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(log), ""))
    target = tmp_path / "filtrado"
    destination = target.with_suffix(".ndjson")
    destination.write_text("contenido existente", encoding="utf-8")
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", lambda *_: (str(target), "NDJSON (*.ndjson)")
    )
    prompts: list[str] = []

    def confirm_overwrite(prompt: QMessageBox) -> int:
        prompts.append(prompt.text())
        return (
            QMessageBox.StandardButton.No
            if len(prompts) == 1
            else QMessageBox.StandardButton.Yes
        )

    monkeypatch.setattr(QMessageBox, "exec", confirm_overwrite)
    window, viewmodel = log_window
    window.findChild(QLineEdit, "fieldNames").setText("hora, nivel, mensaje")
    with qtbot.waitSignal(
        viewmodel.page_changed, check_params_cb=lambda *page: page == (1, 3, 3)
    ):
        window.findChild(QPushButton, "openFile").click()

    window.findChild(QPushButton, "openTimeline").click()
    dialog = window.findChild(TimelineDialog)
    time = dialog.findChild(QComboBox, "timelineTimeField")
    time.setCurrentIndex(time.findData("hora"))
    level = dialog.findChild(QComboBox, "timelineLevelField")
    level.setCurrentIndex(level.findData("nivel"))
    with qtbot.waitSignal(viewmodel.timeline_ready):
        dialog.findChild(QPushButton, "generateTimeline").click()

    peak = next(
        button
        for button in dialog.findChildren(QPushButton, "timelinePeak")
        if "14:33" in button.accessibleName()
    )
    with qtbot.waitSignal(
        viewmodel.page_changed, check_params_cb=lambda *page: page == (1, 2, 2)
    ):
        qtbot.mouseClick(peak, Qt.MouseButton.LeftButton)
    assert window.findChild(QLabel, "activeTimeRange").isVisible()

    export = window.findChild(QPushButton, "exportResults")
    export.click()
    assert "filtrado.ndjson" in prompts[0]
    assert destination.read_text(encoding="utf-8") == "contenido existente"
    with qtbot.waitSignal(viewmodel.export_finished) as exported:
        export.click()
    assert exported.args == [2, str(destination)]
    assert len(destination.read_text(encoding="utf-8").splitlines()) == 2

    with qtbot.waitSignal(
        viewmodel.page_changed, check_params_cb=lambda *page: page == (1, 3, 3)
    ):
        window.findChild(QPushButton, "clearTimeRange").click()
    assert not window.findChild(QLabel, "activeTimeRange").isVisible()


def test_profiles_restore_saved_reading_controls(
    qtbot: QtBot,
    tmp_path: Path,
    log_window: tuple[MainWindow, LogViewModel],
) -> None:
    window, viewmodel = log_window
    strategy = window.findChild(QComboBox, "strategy")
    strategy.setCurrentIndex(strategy.findData("regex"))
    pattern = window.findChild(QLineEdit, "parsePattern")
    pattern.setText(r"(?P<nivel>\w+): (?P<mensaje>.+)")
    multiline = window.findChild(QCheckBox, "groupLines")
    multiline.setChecked(True)
    event_start = window.findChild(QLineEdit, "eventStartPattern")
    event_start.setText(r"^\w+:")

    profiles_button = window.findChild(QPushButton, "editProfiles")
    profiles_button.click()
    dialog = window.findChild(ProfilesDialog)
    dialog.findChild(QLineEdit, "profileName").setText("Servidor")
    with qtbot.waitSignal(viewmodel.profiles_changed):
        dialog.findChild(QPushButton, "saveProfile").click()
    assert ProfileStore(tmp_path / "profiles.json").load()[0].name == "Servidor"
    dialog.close()
    qtbot.waitUntil(lambda: window.findChild(ProfilesDialog) is None)

    strategy.setCurrentIndex(strategy.findData("json"))
    pattern.clear()
    multiline.setChecked(False)
    event_start.clear()
    profiles_button.click()
    dialog = window.findChild(ProfilesDialog)
    dialog.findChild(QListWidget, "profilesList").setCurrentRow(0)
    dialog.findChild(QPushButton, "applyProfile").click()

    assert strategy.currentData() == "regex"
    assert pattern.text() == r"(?P<nivel>\w+): (?P<mensaje>.+)"
    assert multiline.isChecked()
    assert event_start.text() == r"^\w+:"


def test_result_empty_states_and_find_shortcut(
    qtbot: QtBot,
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    log_window: tuple[MainWindow, LogViewModel],
) -> None:
    log = tmp_path / "servicio.log"
    log.write_text("INFO iniciado\n", encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(log), ""))

    window, viewmodel = log_window
    empty_state = window.findChild(QWidget, "resultEmptyState")
    empty_title = empty_state.findChild(QLabel, "emptyTitle")
    table = window.findChild(QTableView, "logTable")
    assert empty_state.isVisible()
    assert empty_title.text() == "Abre un archivo para empezar"
    assert not table.isVisible()

    with qtbot.waitSignal(
        viewmodel.page_changed, check_params_cb=lambda *page: page == (1, 1, 1)
    ):
        window.findChild(QPushButton, "openFile").click()

    assert table.isVisible()
    assert not empty_state.isVisible()
    search = window.findChild(QLineEdit, "searchText")
    search.setText("no existe")
    window.activateWindow()
    table.setFocus()
    qtbot.waitUntil(table.hasFocus)
    QTest.keySequence(table, QKeySequence(QKeySequence.StandardKey.Find))
    assert search.hasFocus()
    assert search.selectedText() == "no existe"

    with qtbot.waitSignal(
        viewmodel.page_changed, check_params_cb=lambda *page: page == (0, 0, 0)
    ):
        qtbot.keyClick(search, Qt.Key.Key_Return)

    assert empty_state.isVisible()
    assert empty_title.text() == "Sin coincidencias"
    assert not table.isVisible()

    with qtbot.waitSignal(
        viewmodel.page_changed, check_params_cb=lambda *page: page == (1, 1, 1)
    ):
        window.findChild(QPushButton, "clearFilters").click()

    assert search.text() == ""
    assert table.isVisible()
    assert not empty_state.isVisible()


def test_follow_button_tracks_the_viewmodel_before_import(
    log_window: tuple[MainWindow, LogViewModel],
) -> None:
    window, viewmodel = log_window
    follow = window.findChild(QCheckBox, "followFile")
    assert follow.isEnabled()
    assert not follow.isChecked()

    follow.click()
    assert viewmodel.following
    assert follow.isChecked()

    viewmodel.set_following(False)
    assert not follow.isChecked()


def test_combined_sources_scroll_and_open_a_bookmark(
    qtbot: QtBot,
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    log_window: tuple[MainWindow, LogViewModel],
) -> None:
    early = tmp_path / "primero.jsonl"
    late = tmp_path / "segundo.jsonl"
    early.write_text(
        dumps(
            {
                "timestamp": "14:00:00",
                "request_id": "req-321",
                "mensaje": "texto " * 100,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    late.write_text(
        dumps({"timestamp": "14:00:02", "request_id": "req-321", "mensaje": "fin"})
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        QFileDialog, "getOpenFileNames", lambda *_: ([str(late), str(early)], "")
    )
    monkeypatch.setattr(QInputDialog, "getMultiLineText", lambda *_: ("Revisar", True))
    window, viewmodel = log_window
    strategy = window.findChild(QComboBox, "strategy")
    strategy.setCurrentIndex(strategy.findData("json"))
    with qtbot.waitSignal(
        viewmodel.page_changed, check_params_cb=lambda *page: page == (1, 2, 2)
    ):
        window.findChild(QPushButton, "combineFiles").click()

    assert window.findChild(QLabel, "sourceCaption").text() == "2 archivos"
    assert "primero.jsonl" in window.findChild(QLabel, "sourceFile").text()
    assert viewmodel.table.headerData(1, Qt.Orientation.Horizontal) == "Origen"
    assert viewmodel.table.data(viewmodel.table.index(0, 1)) == "primero.jsonl"
    table = window.findChild(QTableView, "logTable")
    scroll = table.horizontalScrollBar()
    qtbot.waitUntil(lambda: scroll.maximum() > 0)
    scroll.setValue(scroll.maximum() // 2)
    position = scroll.value()
    assert position > 0
    with qtbot.waitSignal(viewmodel.follow_view_requested):
        viewmodel.set_following(True)
    assert scroll.value() == position
    viewmodel.set_following(False)

    table.setCurrentIndex(viewmodel.table.index(0, 0))
    with qtbot.waitSignal(viewmodel.bookmarks_changed):
        window.findChild(QAction, "bookmarkEvent").trigger()
    window.findChild(QAction, "openBookmarks").trigger()
    bookmarks = window.findChild(BookmarksDialog)
    note = bookmarks.findChild(QPlainTextEdit, "bookmarkNote")
    assert note.toPlainText() == "Revisar"
    note.setPlainText("Revisado")
    with qtbot.waitSignal(viewmodel.bookmarks_changed):
        bookmarks.findChild(QPushButton, "saveBookmarkNote").click()
    assert viewmodel.bookmarks[0].note == "Revisado"
    with qtbot.waitSignal(viewmodel.detail_ready):
        bookmarks.findChild(QPushButton, "openMarkedEvent").click()
    detail = window.findChild(LogDetailDialog)
    assert detail.findChild(QLabel, "detailSourceFile").text() == "primero.jsonl"
    detail.close()

    search = window.findChild(QLineEdit, "searchText")
    search.setText("texto")
    with qtbot.waitSignal(
        viewmodel.page_changed, check_params_cb=lambda *page: page == (1, 1, 1)
    ):
        window.findChild(QPushButton, "applyFilters").click()
    request_col = next(
        column
        for column in range(viewmodel.table.columnCount())
        if viewmodel.table.headerData(column, Qt.Orientation.Horizontal) == "request_id"
    )
    table.setCurrentIndex(viewmodel.table.index(0, request_col))
    with qtbot.waitSignal(
        viewmodel.page_changed, check_params_cb=lambda *page: page == (1, 2, 2)
    ):
        window.findChild(QAction, "correlateCell").trigger()
    assert search.text() == "req-321"


def test_investigation_filters_find_repeated_errors_and_save_a_search(
    qtbot: QtBot,
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    log_window: tuple[MainWindow, LogViewModel],
) -> None:
    log = tmp_path / "errores.log"
    log.write_text(
        "ERROR ValueError: primero\nINFO inicio\nERROR ValueError: segundo\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(log), ""))
    window, viewmodel = log_window
    with qtbot.waitSignal(
        viewmodel.page_changed, check_params_cb=lambda *page: page == (1, 3, 3)
    ):
        window.findChild(QPushButton, "openFile").click()

    with qtbot.waitSignal(viewmodel.exception_groups_ready):
        window.findChild(QAction, "openExceptionGroups").trigger()
    exceptions = window.findChild(ExceptionGroupsDialog)
    tree = exceptions.findChild(QTreeWidget, "exceptionGroups")
    item = tree.topLevelItem(0)
    assert item.text(0) == "ValueError"
    tree.setCurrentItem(item)
    with qtbot.waitSignal(
        viewmodel.page_changed, check_params_cb=lambda *page: page == (1, 2, 2)
    ):
        exceptions.findChild(QPushButton, "applyExceptionGroup").click()
    clear_group = window.findChild(QPushButton, "clearExceptionGroup")
    assert clear_group.isVisible()
    with qtbot.waitSignal(
        viewmodel.page_changed, check_params_cb=lambda *page: page == (1, 3, 3)
    ):
        clear_group.click()
    assert not clear_group.isVisible()

    window.findChild(QAction, "openAdvancedFilters").trigger()
    advanced = window.findChild(AdvancedFiltersDialog)
    advanced.findChild(QPushButton, "addAdvancedGroup").click()
    mode = advanced.findChild(QComboBox, "advancedGroupMode")
    mode.setCurrentIndex(mode.findData("any"))
    advanced.findChild(QPushButton, "addAdvancedCondition").click()
    fields = advanced.findChildren(QLineEdit, "advancedConditionValue")
    fields[0].setText("segundo")
    fields[1].setText("inicio")
    advanced.findChild(QPushButton, "addAdvancedGroup").click()
    advanced.findChildren(QLineEdit, "advancedConditionValue")[-1].setText("ERROR")
    advanced.findChild(QLineEdit, "savedSearchName").setText("Seguir errores")
    with qtbot.waitSignal(viewmodel.saved_searches_changed):
        advanced.findChild(QPushButton, "saveAdvancedSearch").click()
    assert viewmodel.saved_searches[0].name == "Seguir errores"
    with qtbot.waitSignal(
        viewmodel.page_changed, check_params_cb=lambda *page: page == (1, 1, 1)
    ):
        advanced.findChild(QPushButton, "applyAdvancedFilters").click()
    assert viewmodel.table.record_at(0).raw == "ERROR ValueError: segundo"
    assert window.findChild(QPushButton, "clearAdvancedFilters").isVisible()


def test_highlight_button_applies_saved_rules(
    qtbot: QtBot,
    monkeypatch: MonkeyPatch,
    log_window: tuple[MainWindow, LogViewModel],
) -> None:
    def edit_and_save(dialog: HighlightDialog) -> int:
        dialog.findChild(QPushButton, "addHighlightRule").click()
        qtbot.keyClicks(dialog.findChild(QLineEdit, "highlightKeyword"), "WARN")
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(HighlightDialog, "exec", edit_and_save)
    window, viewmodel = log_window
    window.findChild(QPushButton, "editHighlightRules").click()
    assert [rule.keyword for rule in viewmodel.highlight_rules] == ["WARN"]
