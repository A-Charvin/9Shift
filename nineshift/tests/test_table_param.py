"""Tests for the table-parameter contract: actions, edits, display filters."""

from __future__ import annotations

import pytest

from nineshift.engine.expr import ConstantValue, NoActionValue, NullValue
from nineshift.engine.schema import SchemaError
from nineshift.engine.table_param import (
    AttributeAction,
    ColumnKind,
    TableColumn,
    TableEditSession,
    TableParameter,
    apply_display_filter,
    apply_regex_filter,
    infer_action,
    type_applies,
)


def test_actions_are_inferred_from_the_edits() -> None:
    assert infer_action(None, None) is AttributeAction.DO_NOTHING
    assert infer_action(None, "NEW") is AttributeAction.SET_VALUE
    assert infer_action("OLD", None) is AttributeAction.REMOVE
    assert infer_action("GlobalID", "GLOBALID") is AttributeAction.RENAME
    assert infer_action("OLD", "OLD", ConstantValue("x")) is AttributeAction.SET_VALUE
    assert infer_action("OLD", "NEW", ConstantValue("x")) is AttributeAction.RENAME
    assert infer_action("OLD", "OLD", NoActionValue()) is AttributeAction.DO_NOTHING


def test_explicit_action_wins_and_set_default_is_never_inferred() -> None:
    assert (
        infer_action("OLD", "NEW", explicit=AttributeAction.SET_DEFAULT_VALUE)
        is AttributeAction.SET_DEFAULT_VALUE
    )
    assert infer_action("OLD", "OLD", NullValue()) is AttributeAction.SET_VALUE


def test_type_applies_even_when_do_nothing() -> None:
    for action in AttributeAction:
        assert type_applies(action) is True


def test_edit_session_is_transactional() -> None:
    session = TableEditSession(({"name": "A"}, {"name": "B"}))
    assert session.is_dirty is False
    session.add({"name": "C"})
    session.move_top(2)
    session.set(0, "name", "C!")
    assert session.is_dirty is True
    committed = session.commit()
    assert [row["name"] for row in committed] == ["C!", "A", "B"]
    assert [row["name"] for row in session.cancel()] == ["A", "B"]
    assert session.is_dirty is False


def test_session_remove_and_bounds() -> None:
    session = TableEditSession(({"n": 1}, {"n": 2}, {"n": 3}))
    session.move_bottom(0)
    assert [row["n"] for row in session.working] == [2, 3, 1]
    session.remove(0)
    assert [row["n"] for row in session.working] == [3, 1]
    with pytest.raises(IndexError):
        session.move_up(5)


def test_display_filter_does_not_mutate_and_searches_all_columns() -> None:
    rows = [{"a": "Alpha", "b": 1}, {"a": "beta", "b": 2}]
    matched = apply_display_filter(rows, "alp")
    assert matched == [rows[0]]
    assert len(rows) == 2
    assert apply_display_filter(rows, "ALP", case_sensitive=True) == []
    assert apply_display_filter(rows, "2") == [rows[1]]


def test_regex_filter_and_invalid_pattern() -> None:
    rows = [{"a": "cat"}, {"a": "dog"}]
    assert apply_regex_filter(rows, "^C", case_sensitive=False) == [rows[0]]
    with pytest.raises(SchemaError):
        apply_regex_filter(rows, "(")


def test_table_parameter_and_required_columns() -> None:
    table = TableParameter(
        (
            TableColumn("Input Attribute", ColumnKind.ATTRIBUTE),
            TableColumn("Output Attribute", ColumnKind.TEXT, required=True),
            TableColumn("Value", ColumnKind.VALUE),
            TableColumn("Action", ColumnKind.ACTION),
        )
    )
    table.validate_row({"Output Attribute": "X", "Action": "Set Value"})
    with pytest.raises(SchemaError) as exc:
        table.validate_row({"Output Attribute": "  "}, index=2)
    assert "row 3" in exc.value.message
    payload = table.to_json()
    assert payload["rows_are_semantic"] is True
    assert payload["filter_is_display_only"] is True
    assert len(payload["columns"]) == 4
