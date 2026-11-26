"""Reusable log formats and highlight rules stored in a local JSON file."""

import re
from dataclasses import field
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Self

from pydantic import ConfigDict, TypeAdapter, field_validator, model_validator
from pydantic.dataclasses import dataclass

from .highlighting import HighlightRule
from .parsers import DelimiterParser, JsonLineParser, Parser, RegexParser


@dataclass(frozen=True, slots=True, config=ConfigDict(strict=True, extra="ignore"))
class ParserSettings:
    strategy: str = "delimiter"
    pattern: str = ""
    delimiter: str = " "
    fields: str = ""
    event_start: str = ""

    @field_validator("strategy")
    @classmethod
    def _validate_strategy(cls, strategy: str) -> str:
        if strategy not in ("delimiter", "regex", "json"):
            raise ValueError("Formato de log desconocido.")
        return strategy

    @field_validator("event_start")
    @classmethod
    def _validate_event_start(cls, pattern: str) -> str:
        if pattern:
            try:
                re.compile(pattern)
            except (re.error, OverflowError, RecursionError) as error:
                raise ValueError(
                    f"La expresión de inicio de evento no es válida. {error}"
                ) from error
        return pattern

    @model_validator(mode="after")
    def _validate_configuration(self) -> Self:
        self.build_parser()
        return self

    def build_parser(self) -> Parser:
        if self.strategy == "json":
            return JsonLineParser()

        names = (
            tuple(name.strip() for name in self.fields.split(","))
            if self.fields.strip()
            else ()
        )
        if self.strategy == "delimiter":
            return DelimiterParser(self.delimiter, names)
        if self.strategy == "regex":
            if not self.pattern:
                raise ValueError(
                    "Escribe una expresión regular para importar el archivo."
                )
            return RegexParser(self.pattern, names)
        raise ValueError("Formato de log desconocido.")


@dataclass(frozen=True, slots=True, config=ConfigDict(strict=True, extra="ignore"))
class LogProfile:
    name: str
    parser: ParserSettings = field(default_factory=ParserSettings)
    highlights: tuple[HighlightRule, ...] = ()
    time_field: str = ""
    level_field: str = ""

    @field_validator("name")
    @classmethod
    def _normalize_name(cls, name: str) -> str:
        name = name.strip()
        if not name:
            raise ValueError("Escribe un nombre para el perfil.")
        return name


_PROFILES = TypeAdapter(tuple[LogProfile, ...])


class ProfileStore:
    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        return self._path

    def load(self) -> tuple[LogProfile, ...]:
        try:
            data = self._path.read_bytes()
        except FileNotFoundError:
            return ()
        return _PROFILES.validate_json(data)

    def save(self, profiles: tuple[LogProfile, ...]) -> None:
        data = _PROFILES.dump_json(profiles, indent=2)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(dir=self._path.parent, delete=False) as output:
                temporary = Path(output.name)
                output.write(data + b"\n")
            temporary.replace(self._path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
