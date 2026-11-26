import csv
import json

import pytest
from pydantic import ValidationError

from magnalog.database.models import LogRecord
from magnalog.models.export import export_records
from magnalog.models.investigation import (
    Bookmark,
    FilterCondition,
    FilterGroup,
    SavedSearch,
    SavedSearchStore,
    correlation_term,
    exception_key,
    group_exceptions,
)
from magnalog.models.operations import OperationCancelled


def test_saved_search_roundtrip_and_validation(tmp_path):
    store = SavedSearchStore(tmp_path / "config" / "searches.json")
    assert store.load() == ()

    search = SavedSearch(
        "  Pedidos débiles  ",
        (
            FilterGroup((FilterCondition("nivel", "equals", "ERROR"),)),
            FilterGroup(
                (
                    FilterCondition(None, "contains", "ORD-"),
                    FilterCondition("tipo", "not_contains", "prueba"),
                ),
                mode="any",
            ),
        ),
    )
    store.save((search,))

    assert search.name == "Pedidos débiles"
    assert store.load() == (search,)
    with pytest.raises(ValidationError):
        FilterCondition("nivel", "contains", 42)
    with pytest.raises(ValidationError):
        FilterGroup((), "none")
    with pytest.raises(ValidationError):
        SavedSearch(" \t ", ())


def test_python_exception_signature_uses_final_type_and_frames():
    before = (
        'Traceback (most recent call last):\n  File "initial.py", line 3, in start\n'
        "ValueError: causes a conversion\n\n"
        "The above exception was the direct cause of the following exception:\n\n"
    )
    middle = (
        'Traceback (most recent call last):\n  File "checkout.py", line 91, in place\n'
        '  File "C:\\release\\v42\\service\\orders.py", line 412, in send\n'
        "    connect()\n"
    )
    original = (
        "12:04:01 ERROR ORD-123\n" + before + middle + "TimeoutError: ORD-123 expired"
    )
    retry = (
        "12:07:33 ERROR ORD-981\n"
        + middle.replace(
            "C:\\release\\v42\\service\\orders.py", "/app/orders.py"
        ).replace("412", "725")
        + "TimeoutError: customer ORD-981 expired"
    )

    assert exception_key(original) == "TimeoutError\norders.py:send\ncheckout.py:place"
    assert exception_key(original) == exception_key(retry)
    assert exception_key(original.replace("in send", "in compare")) != exception_key(
        original
    )
    assert exception_key("12:07:33 INFO Inicia el procesamiento") is None


def test_native_signature_uses_deepest_cause_with_distinct_frames():
    declaration = (
        "java.lang.RuntimeException: svc output not available\n"
        "    at service.Order.place(Order.java:204)\n"
        "Caused by: java.net.SocketTimeoutException: response 19451\n"
        "    at java.net.Socket.read(Socket.java:76)\n"
        "    at service.Provider.read(Provider.java:342)\n"
    )

    assert exception_key(declaration) == (
        "java.net.SocketTimeoutException\njava.net.Socket.read\nservice.Provider.read"
    )
    assert exception_key(declaration) == exception_key(
        declaration.replace("19451", "82614").replace(":76", ":172")
    )
    assert (
        exception_key("12:04:01 ERROR System.TimeoutException: id=19451")
        == "System.TimeoutException"
    )


def test_exception_groups_aggregate_chronologically_and_count(tmp_path):
    source = str(tmp_path / "backend.log")
    records = (
        LogRecord(1, "ValueError: venta 1", {"at": "12:07:15"}, None, source=source),
        LogRecord(2, "TimeoutError: venta 1", {}, None, source=source),
        LogRecord(3, "INFO Venta procesada", {}, None, source=source),
        LogRecord(4, "ValueError: venta 2", {"at": "12:01:10"}, None, source=source),
        LogRecord(5, "ValueError: venta 3", {}, None, source=source),
    )

    repeated, single = group_exceptions(iter(records), "at")
    assert (repeated.exception_type, repeated.count) == ("ValueError", 3)
    assert (repeated.first, repeated.last) == ("12:01:10 UTC", "12:07:15 UTC")
    assert (single.exception_type, single.count) == ("TimeoutError", 1)
    assert single.first == single.last == "backend.log · Línea 2"

    with pytest.raises(OperationCancelled):
        group_exceptions(iter(records), "at", cancelled=lambda: True)


def test_correlates_structured_fields_first_and_text_as_fallback():
    record = LogRecord(
        1,
        "se agotó ORD-125 request_id=texto-test",
        {"traceId": "traza-0001", "Order ID": "ORD-815", "X-Request-ID": "  req-457  "},
        None,
    )
    assert correlation_term(record) == "req-457"
    assert correlation_term(record, "traceId") == "traza-0001"
    assert correlation_term(record, "Order ID") == "ORD-815"
    assert (
        correlation_term(LogRecord(2, 'INFO request_id="req-102"', {}, None))
        == "req-102"
    )
    assert (
        correlation_term(LogRecord(3, "INFO Pedido ORD-07 enviado", {}, None))
        == "ORD-07"
    )
    assert (
        correlation_term(LogRecord(4, "Registro normal", {"request_id": True}, None))
        is None
    )
    record = LogRecord(
        5,
        "ERROR llegó el pedido ORD-1051",
        {"level": "ERROR", "message": "llegó el pedido ORD-1051"},
        None,
    )
    assert correlation_term(record, "level") == "ORD-1051"
    assert correlation_term(record, "message") == "ORD-1051"


def test_nested_ndjson_stacks_keep_the_exception_and_frames():
    template = (
        "Traceback (most recent call last):\n"
        '  File "/app/inventory.py", line {line}, in reserve\n'
        "TimeoutError: {order}"
    )
    first = json.dumps(
        {"exception": {"stack": template.format(line=18, order="ORD-1042")}}
    )
    second = json.dumps(
        {"exception": {"stack": template.format(line=24, order="ORD-1051")}}
    )
    assert (
        exception_key(first)
        == exception_key(second)
        == "TimeoutError\ninventory.py:reserve"
    )


def test_export_can_include_source_and_bookmark_note(tmp_path):
    record = LogRecord(
        2,
        "inicio\nfin",
        {},
        None,
        end_line=3,
        source="backend.log",
        note="Revisar más tarde",
    )
    assert Bookmark(record, "Revisar más tarde").record is record

    ndjson_path = tmp_path / "marcados.ndjson"
    csv_path = tmp_path / "marcados.csv"
    assert (
        export_records(
            ndjson_path, "ndjson", (), (record,), include_source=True, include_note=True
        )
        == 1
    )
    assert (
        export_records(
            csv_path, "csv", (), (record,), include_source=True, include_note=True
        )
        == 1
    )

    row = json.loads(ndjson_path.read_text(encoding="utf-8"))
    assert (row["line_start"], row["line_end"], row["raw"]) == (2, 3, "inicio\nfin")
    assert (row["source"], row["note"]) == ("backend.log", "Revisar más tarde")
    with csv_path.open(encoding="utf-8", newline="") as source:
        (row,) = csv.DictReader(source)
        assert (row["source"], row["note"]) == ("backend.log", "Revisar más tarde")
