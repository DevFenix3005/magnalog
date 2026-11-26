import pytest

from magnalog.models.parsers import DelimiterParser, JsonLineParser, RegexParser


def test_regex_extracts_named_groups():
    parser = RegexParser(r"(?P<level>\w+) (?P<message>.+)")

    assert parser.parse("INFO conexión lista") == {
        "level": "INFO",
        "message": "conexión lista",
    }


def test_regex_extracts_positional_and_optional_groups():
    parser = RegexParser(r"(\d+)(?: (\w+))?")

    assert parser.parse("42 INFO") == {"field_1": "42", "field_2": "INFO"}
    assert parser.parse("42") == {"field_1": "42", "field_2": None}


def test_regex_uses_supplied_names_for_positional_groups():
    parser = RegexParser(r"(\w+): (.+)", ("level", "message"))

    assert parser.parse("WARN: capacidad baja") == {
        "level": "WARN",
        "message": "capacidad baja",
    }


def test_regex_keeps_named_groups_when_automatic_name_collides():
    parser = RegexParser(r"(\w+) (?P<field_1>\w+)")

    assert parser.parse("INFO ready") == {"_field_1": "INFO", "field_1": "ready"}


def test_regex_can_return_full_line_when_pattern_has_no_captures():
    assert RegexParser(r"INFO.*").parse("INFO ready") == {"field_1": "INFO ready"}


def test_regex_requires_whole_line_match():
    with pytest.raises(ValueError, match="no coincide"):
        RegexParser(r"(\d+)").parse("42 INFO")


@pytest.mark.parametrize("pattern, fields", [("(", ()), (r"(\w+)", ("a", "b"))])
def test_regex_rejects_invalid_configuration(pattern, fields):
    with pytest.raises(ValueError):
        RegexParser(pattern, fields)


@pytest.mark.parametrize(
    "delimiter, line, expected",
    [
        (" ", "  INFO   start\t123 ", ("INFO", "start", "123")),
        ("\t", "WARN\t\tretry", ("WARN", "", "retry")),
        ("|", 'WARN|"retry | timeout"|', ("WARN", "retry | timeout", "")),
        (",", 'INFO,"say ""hello""",100', ("INFO", 'say "hello"', "100")),
        ("§", "INFO§conexión§1", ("INFO", "conexión", "1")),
    ],
)
def test_delimiters_extract_fields(delimiter, line, expected):
    parser = DelimiterParser(delimiter)

    assert parser.parse(line) == dict(zip(("field_1", "field_2", "field_3"), expected))


def test_delimiter_accepts_explicit_fields_and_checks_column_count():
    parser = DelimiterParser("|", ("level", "message"))

    assert parser.parse("INFO|listo") == {"level": "INFO", "message": "listo"}
    for line in ("INFO", "INFO|listo|extra"):
        with pytest.raises(ValueError, match="Se esperaban 2 campos"):
            parser.parse(line)


@pytest.mark.parametrize("line", ["", 'INFO,"sin cierre'])
def test_delimiter_rejects_malformed_line(line):
    with pytest.raises(ValueError):
        DelimiterParser(",").parse(line)


@pytest.mark.parametrize(
    "delimiter, fields",
    [("", ()), ("::", ()), ("\n", ()), (",", ("X", "X")), (",", (" ",))],
)
def test_delimiter_rejects_invalid_configuration(delimiter, fields):
    with pytest.raises(ValueError):
        DelimiterParser(delimiter, fields)


def test_json_line_extracts_unicode_and_nested_fields():
    parser = JsonLineParser()

    assert parser.parse(
        r'{"mensaje":"conexión \ud83d\ude00", "details":{"ok":true}, "ids":[1,2.5,null]}'
    ) == {"mensaje": "conexión 😀", "details": {"ok": True}, "ids": [1, 2.5, None]}
    assert parser.parse("{}") == {}


@pytest.mark.parametrize(
    "line",
    [
        "",
        '{"missing_value":}',
        "[]",
        "null",
        '{"num": NaN}',
        '{"num": Infinity}',
        '{"num": 1e9999}',
        r'{"\ud800": "message"}',
        r'{"msg": ["\udc00"]}',
    ],
)
def test_json_line_rejects_malformed_data(line):
    with pytest.raises(ValueError):
        JsonLineParser().parse(line)
