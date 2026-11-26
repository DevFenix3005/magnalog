"""Wire MagnaLog's desktop components and storage dependencies."""

from pathlib import Path

from dependency_injector import containers, providers
from PyQt6.QtCore import QStandardPaths

from magnalog.database.repositories import LogRepository
from magnalog.models.investigation import SavedSearchStore
from magnalog.models.profiles import ProfileStore
from magnalog.viewmodels.log_viewmodel import LogViewModel
from magnalog.views.main_window import MainWindow


def _default_profiles_path() -> Path:
    location = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.AppConfigLocation
    )
    directory = Path(location) if location else Path.home() / ".magnalog"
    print(directory)
    return directory / "profiles.json"


def _saved_searches_path(profiles_path: Path) -> Path:
    return profiles_path.with_name("searches.json")


class ApplicationContainer(containers.DeclarativeContainer):
    profiles_path = providers.Dependency(
        instance_of=Path, default=providers.Singleton(_default_profiles_path)
    )
    profile_store = providers.Factory(ProfileStore, path=profiles_path)
    saved_search_store = providers.Factory(
        SavedSearchStore, path=providers.Callable(_saved_searches_path, profiles_path)
    )
    repository = providers.Factory(LogRepository)
    viewmodel = providers.Singleton(
        LogViewModel,
        profile_store=profile_store,
        saved_search_store=saved_search_store,
        # The worker calls this factory on its own thread to open SQLite.
        repository_factory=repository.provider,
    )
    window = providers.Singleton(MainWindow, viewmodel=viewmodel)
