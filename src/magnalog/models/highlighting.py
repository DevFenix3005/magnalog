"""Literal highlighting rules for log lines."""

from string import hexdigits

from pydantic import ConfigDict, StrictStr, field_validator
from pydantic.dataclasses import dataclass


@dataclass(frozen=True, slots=True, config=ConfigDict(extra="ignore"))
class HighlightRule:
    keyword: StrictStr
    color: StrictStr

    @field_validator("keyword")
    @classmethod
    def _normalize_keyword(cls, value: str) -> str:
        keyword = value.strip()
        if not keyword:
            raise ValueError("Escribe una palabra o texto para la regla.")
        return keyword

    @field_validator("color")
    @classmethod
    def _normalize_color(cls, value: str) -> str:
        color = value.strip()
        if (
            len(color) != 7
            or color[0] != "#"
            or any(ch not in hexdigits for ch in color[1:])
        ):
            raise ValueError("El color debe tener el formato #RRGGBB.")
        return color.upper()


def matching_rule(line: str, rules: tuple[HighlightRule, ...]) -> HighlightRule | None:
    """Return the first rule that matches the original line."""
    folded_line = line.casefold()
    return next(
        (rule for rule in rules if rule.keyword.casefold() in folded_line), None
    )
