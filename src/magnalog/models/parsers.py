import csv
import json
import math
import re
from typing import Protocol


class Parser(Protocol):
    def parse(self, line: str) -> dict[str, object]:
        """Extract fields from one line or raise ValueError."""
        ...


def _validate_fields(fields: tuple[str, ...]) -> None:
    if any(not field.strip() for field in fields):
        raise ValueError("Los nombres de los campos no pueden estar vacíos.")
    if len(set(fields)) != len(fields):
        raise ValueError("Los nombres de los campos deben ser únicos.")


class RegexParser:
    def __init__(self, pattern: str, fields: tuple[str, ...] = ()) -> None:
        if not pattern:
            raise ValueError("Escribe una expresión regular para parsear el archivo.")
        try:
            self._pattern = re.compile(pattern)
        except (re.error, OverflowError, RecursionError) as error:
            raise ValueError(f"Expresión regular inválida: {error}") from error

        _validate_fields(fields)
        field_count = max(1, self._pattern.groups)
        if fields and len(fields) != field_count:
            raise ValueError(f"La expresión regular requiere {field_count} nombres.")

        self._fields = fields or self._default_fields(field_count)

    def _default_fields(self, field_count: int) -> tuple[str, ...]:
        names_by_group = {
            index: name for name, index in self._pattern.groupindex.items()
        }
        names = []
        for group in range(1, field_count + 1):
            name = names_by_group.get(group)
            if name is None:
                name = f"field_{group}"
                while name in self._pattern.groupindex:
                    name = f"_{name}"
            names.append(name)
        return tuple(names)

    def parse(self, line: str) -> dict[str, object]:
        match = self._pattern.fullmatch(line)
        if match is None:
            raise ValueError("La línea no coincide con la expresión regular.")

        values = match.groups() if self._pattern.groups else (match.group(0),)
        return dict(zip(self._fields, values, strict=True))


class DelimiterParser:
    def __init__(self, delimiter: str, fields: tuple[str, ...] = ()) -> None:
        if len(delimiter) != 1 or delimiter in "\r\n":
            raise ValueError(
                "El delimitador debe ser un solo carácter en la misma línea."
            )

        _validate_fields(fields)
        self._delimiter = delimiter
        self._fields = fields
        self._quote = None if delimiter == '"' else '"'

    def parse(self, line: str) -> dict[str, object]:
        if self._delimiter == " ":
            values = line.split()
        else:
            try:
                values = next(
                    csv.reader(
                        [line],
                        delimiter=self._delimiter,
                        quotechar=self._quote,
                        strict=True,
                    )
                )
            except csv.Error as error:
                raise ValueError(f"Línea delimitada inválida: {error}") from error

        if not values:
            raise ValueError("La línea no contiene campos.")
        if self._fields and len(values) != len(self._fields):
            raise ValueError(
                f"Se esperaban {len(self._fields)} campos y se encontraron {len(values)}."
            )

        fields = self._fields or tuple(f"field_{n}" for n in range(1, len(values) + 1))
        return dict(zip(fields, values, strict=True))


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"{value} no es un valor JSON válido.")


def _parse_json_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("El número JSON excede el rango admitido.")
    return number


class JsonLineParser:
    def parse(self, line: str) -> dict[str, object]:
        try:
            data = json.loads(
                line,
                parse_constant=_reject_json_constant,
                parse_float=_parse_json_float,
            )
            if "\\u" in line:
                # Escapes can decode to lone surrogates, which SQLite cannot store as text.
                json.dumps(data, ensure_ascii=False).encode("utf-8")
        except (ValueError, RecursionError) as error:
            raise ValueError(f"JSON inválido: {error}") from error

        if isinstance(data, dict):
            return data
        raise ValueError("Cada línea JSON debe contener un objeto.")
