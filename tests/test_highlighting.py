import pytest
from pydantic import TypeAdapter, ValidationError
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QBrush, QColor
from PyQt6.QtWidgets import QColorDialog, QDialog, QLineEdit, QListWidget, QPushButton
from pytestqt.qtbot import QtBot

from magnalog.database.models import LogPage, LogRecord
from magnalog.models.highlighting import HighlightRule, matching_rule
from magnalog.viewmodels.log_table import LogTableModel
from magnalog.views.highlight_dialog import HighlightDialog


def test_rules_match_literal_text_and_apply_in_order() -> None:
    broad = HighlightRule("  GROSS  ", "#ff0000")
    specific = HighlightRule("[groß]", "#0000FF")

    assert broad.keyword == "GROSS"
    assert broad.color == "#FF0000"
    assert matching_rule("USER [groß]", (broad, specific)) is broad
    assert matching_rule("USER [groß]", (specific, broad)) is specific
    assert matching_rule("USER groß", (specific,)) is None


@pytest.mark.parametrize(
    ("keyword", "color"),
    [("  ", "#FF0000"), ("ERROR", "red"), ("ERROR", "#FFFFFF00")],
)
def test_invalid_highlight_rules_are_rejected(keyword: str, color: str) -> None:
    with pytest.raises(ValueError):
        HighlightRule(keyword, color)


def test_highlight_rule_json_round_trip_uses_only_normalized_fields() -> None:
    adapter = TypeAdapter(tuple[HighlightRule, ...])
    rules = adapter.validate_json(
        '[{"keyword":"  ERROR  ","color":" #ff0000 ","extra":true}]'
    )

    assert rules == (HighlightRule("ERROR", "#FF0000"),)
    assert adapter.dump_python(rules, mode="json") == [
        {"keyword": "ERROR", "color": "#FF0000"}
    ]
    assert adapter.validate_json(adapter.dump_json(rules)) == rules


@pytest.mark.parametrize(
    ("payload", "field_name"),
    [
        ('[{"keyword":123,"color":"#FF0000"}]', "keyword"),
        ('[{"keyword":"ERROR","color":123456}]', "color"),
    ],
)
def test_highlight_rule_json_validates_nested_types(
    payload: str, field_name: str
) -> None:
    adapter = TypeAdapter(tuple[HighlightRule, ...])

    with pytest.raises(ValidationError) as caught:
        adapter.validate_json(payload)

    assert caught.value.errors()[0]["loc"] == (0, field_name)


def test_table_updates_entire_row_and_retains_rules_across_pages(qtbot: QtBot) -> None:
    table = LogTableModel()
    first = LogRecord(1, "ERrOR una", {"nivel": "error"}, None)
    second = LogRecord(2, "OK dos", {"nivel": "ERROR"}, None)
    table.set_page(LogPage((first, second), ("nivel",), 2))

    with qtbot.waitSignal(table.dataChanged):
        table.set_highlight_rules((HighlightRule("error", "#16161C"),))

    for column in range(table.columnCount()):
        assert table.data(
            table.index(0, column), Qt.ItemDataRole.BackgroundRole
        ) == QBrush(QColor("#16161C"))
        assert table.data(
            table.index(0, column), Qt.ItemDataRole.ForegroundRole
        ) == QBrush(Qt.GlobalColor.white)
        assert (
            table.data(table.index(1, column), Qt.ItemDataRole.BackgroundRole) is None
        )

    table.set_page(LogPage((second, first), ("nivel",), 2))
    assert table.data(table.index(0, 0), Qt.ItemDataRole.BackgroundRole) is None
    assert table.data(table.index(1, 0), Qt.ItemDataRole.BackgroundRole) == QBrush(
        QColor("#16161C")
    )

    with qtbot.waitSignal(table.dataChanged):
        table.set_highlight_rules(())
    assert table.data(table.index(1, 0), Qt.ItemDataRole.BackgroundRole) is None


def test_dialog_adds_rule_with_a_selected_color(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(QColorDialog, "getColor", lambda *_: QColor("#37BC46"))
    dialog = HighlightDialog(())
    qtbot.addWidget(dialog)
    dialog.show()

    add_button = dialog.findChild(QPushButton, "addHighlightRule")
    keyword = dialog.findChild(QLineEdit, "highlightKeyword")
    color_button = dialog.findChild(QPushButton, "highlightColor")
    assert add_button is not None and keyword is not None and color_button is not None

    add_button.click()
    dialog.accept()
    assert dialog.result() != QDialog.DialogCode.Accepted

    qtbot.keyClicks(keyword, "WARNING")
    color_button.click()
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.rules == (HighlightRule("WARNING", "#37BC46"),)


def test_dialog_discarding_edits_preserves_original_rules(qtbot: QtBot) -> None:
    original = (HighlightRule("ERROR", "#FF0000"), HighlightRule("WARNING", "#FFD166"))
    dialog = HighlightDialog(original)
    qtbot.addWidget(dialog)

    rules = dialog.findChild(QListWidget, "highlightRules")
    move_up = dialog.findChild(QPushButton, "moveHighlightUp")
    delete = dialog.findChild(QPushButton, "removeHighlightRule")
    assert rules is not None and move_up is not None and delete is not None

    rules.setCurrentRow(1)
    move_up.click()
    assert rules.currentRow() == 0
    delete.click()
    assert rules.count() == 1

    dialog.reject()
    assert dialog.rules == original
