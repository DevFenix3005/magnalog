import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from magnalog.models.highlighting import HighlightRule
from magnalog.models.profiles import LogProfile, ParserSettings, ProfileStore


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"strategy": "yaml"}, "Formato de log desconocido"),
        ({"strategy": "regex"}, "Escribe una expresión regular"),
        ({"strategy": "regex", "pattern": "["}, "Expresión regular inválida"),
        (
            {"strategy": "regex", "pattern": "(.+)", "fields": "nivel,texto"},
            "requiere 1 nombres",
        ),
        ({"delimiter": "||"}, "El delimitador debe ser un solo carácter"),
        ({"fields": "nivel,nivel"}, "Los nombres de los campos deben ser únicos"),
        ({"strategy": "json", "event_start": "["}, "inicio de evento no es válida"),
    ],
)
def test_parser_settings_reject_invalid_configurations(
    values: dict[str, str], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        ParserSettings(**values)


def test_parser_settings_validate_the_selected_strategy() -> None:
    settings = ParserSettings(
        "delimiter", pattern="[", delimiter="|", fields="nivel, texto"
    )
    assert settings.build_parser().parse("INFO|Conexión abierta") == {
        "nivel": "INFO",
        "texto": "Conexión abierta",
    }
    json_settings = ParserSettings(
        "json", pattern="[", delimiter="||", fields="nivel,nivel"
    )
    assert json_settings.build_parser().parse('{"nivel":"INFO"}') == {"nivel": "INFO"}


def test_profiles_read_legacy_data_and_keep_json_shape(tmp_path: Path) -> None:
    path = tmp_path / "profiles.json"
    path.write_text(
        json.dumps(
            [
                {
                    "name": " Inventario ",
                    "parser": {
                        "delimiter": "|",
                        "fields": "nivel,mensaje",
                        "extra": True,
                    },
                    "highlights": [
                        {"keyword": " ERROR ", "color": "#ff0011", "extra": True}
                    ],
                    "time_field": "hora",
                    "extra": True,
                },
                {"name": "Predeterminado"},
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    store = ProfileStore(path)
    profiles = store.load()
    assert profiles == (
        LogProfile(
            "Inventario",
            ParserSettings(delimiter="|", fields="nivel,mensaje"),
            (HighlightRule("ERROR", "#FF0011"),),
            time_field="hora",
        ),
        LogProfile("Predeterminado", ParserSettings()),
    )

    store.save(profiles)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved[0] == {
        "name": "Inventario",
        "parser": {
            "strategy": "delimiter",
            "pattern": "",
            "delimiter": "|",
            "fields": "nivel,mensaje",
            "event_start": "",
        },
        "highlights": [{"keyword": "ERROR", "color": "#FF0011"}],
        "time_field": "hora",
        "level_field": "",
    }
    assert store.load() == profiles


@pytest.mark.parametrize(
    ("data", "location"),
    [
        ('[{"name":12}]', (0, "name")),
        ('[{"name":"Perfil","parser":{"fields":false}}]', (0, "parser", "fields")),
        (
            '[{"name":"Perfil","highlights":[{"keyword":"ERROR","color":"rojo"}]}]',
            (0, "highlights", 0, "color"),
        ),
    ],
)
def test_profiles_reject_invalid_persisted_values(
    tmp_path: Path, data: str, location: tuple[str | int, ...]
) -> None:
    path = tmp_path / "profiles.json"
    path.write_text(data, encoding="utf-8")
    with pytest.raises(ValidationError) as exc:
        ProfileStore(path).load()
    assert exc.value.errors()[0]["loc"] == location


def test_profile_rejects_blank_name() -> None:
    with pytest.raises(ValidationError, match="Escribe un nombre para el perfil"):
        LogProfile(" \t ", ParserSettings())
