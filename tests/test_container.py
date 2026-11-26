from pathlib import Path
from threading import get_ident

from dependency_injector import providers
from PyQt6.QtWidgets import QTableView
from pytestqt.qtbot import QtBot

from magnalog.container import ApplicationContainer
from magnalog.database.repositories import LogRepository
from magnalog.models.profiles import LogProfile, ParserSettings, ProfileStore


def test_container_assembles_window_and_opens_repository_on_worker_thread(
    qtbot: QtBot, tmp_path: Path
) -> None:
    profiles_path = tmp_path / "profiles.json"
    profiles = (LogProfile("Servicio", ParserSettings(strategy="json")),)
    ProfileStore(profiles_path).save(profiles)
    log = tmp_path / "service.ndjson"
    log.write_text('{"message": "inicio"}\n', encoding="utf-8")
    gui_thread = get_ident()
    opened_on: list[int] = []
    closed_on: list[int] = []

    class RecordingRepository(LogRepository):
        def close(self) -> None:
            closed_on.append(get_ident())
            super().close()

    def create_repository() -> LogRepository:
        opened_on.append(get_ident())
        return RecordingRepository()

    container = ApplicationContainer(profiles_path=profiles_path)
    with container.repository.override(providers.Factory(create_repository)):
        viewmodel = container.viewmodel()
        try:
            window = container.window()
            qtbot.addWidget(window)
            table = window.findChild(QTableView, "logTable")
            assert table is not None and table.model() is viewmodel.table
            assert container.profile_store().load() == viewmodel.profiles == profiles
            assert opened_on == []

            with qtbot.waitSignal(
                viewmodel.page_changed,
                check_params_cb=lambda *page: page == (1, 1, 1),
            ):
                viewmodel.load_file(str(log), strategy="json")

            assert viewmodel.table.rowCount() == 1
            assert len(opened_on) == 1 and opened_on[0] != gui_thread
        finally:
            viewmodel.shutdown()

    assert closed_on == opened_on
