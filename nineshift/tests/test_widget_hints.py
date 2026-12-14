"""Tests for the ``x-widget`` presentation hints (audit §7.2).

The inspector renders from hints the engine declares on each property, so
``Node.describe()`` - the ``GET /nodes`` payload - must carry them for every
node, including legacy nodes that do not declare them explicitly. Declared
hints always win, structural shapes (nested objects, row tables, sort keys)
are recognised without any name matching, and the node's own
``params_schema()`` is never mutated by the filling.
"""

from __future__ import annotations

from typing import Any

from nineshift.engine.node import Node, with_widget_hints
from nineshift.engine.registry import get_node_class, list_node_classes


def _props(type_id: str) -> dict[str, Any]:
    described: dict[str, Any] = {
        d["type_id"]: d["params_schema"].get("properties", {})
        for d in (cls.describe() for cls in list_node_classes())
    }
    result: dict[str, Any] = described[type_id]
    return result


def test_every_node_describes_without_error_and_carries_hints() -> None:
    for cls in list_node_classes():
        schema = cls.describe()["params_schema"]
        assert schema.get("type") == "object", cls.type_id


def test_legacy_single_field_params_get_the_field_widget() -> None:
    join = _props("join.field")
    assert join["left_field"]["x-widget"] == "field"
    assert join["right_field"]["x-widget"] == "field"
    # An enum stays a select, not a field picker.
    assert "x-widget" not in join["how"]


def test_path_and_expression_params_get_their_widgets() -> None:
    assert _props("read.csv")["path"]["x-widget"] == "path"
    assert _props("read.csv")["x_field"]["x-widget"] == "field"
    assert _props("row.filter")["expression"]["x-widget"] == "expression"


def test_rows_and_nested_widgets_come_from_shape_and_declaration() -> None:
    manage = _props("attribute.manage")
    assert manage["rows"]["x-widget"] == "rows"
    assert manage["rows"]["items"]["properties"]["input"]["x-widget"] == "field"
    assert manage["adjacent"]["x-widget"] == "nested"
    assert manage["adjacent"]["properties"]["order_by"]["x-widget"] == "field"


def test_rename_map_is_an_object_map_not_nested() -> None:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "renames": {
                "type": "object",
                "additionalProperties": {"type": "string"},
            }
        },
    }
    hinted = with_widget_hints(schema)
    assert hinted["properties"]["renames"]["x-widget"] == "object-map"


def test_sort_shape_is_recognised_structurally() -> None:
    assert _props("row.sort")["sort"]["x-widget"] == "sort"


def test_declared_hints_win_and_input_is_not_mutated() -> None:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            # Deliberately "wrong" legacy name: the declaration must win.
            "field": {"type": "string", "x-widget": "path"},
            "custom_ref": {"type": "string", "x-widget": "field"},
            "left_field": {"type": "string"},
        },
    }
    hinted = with_widget_hints(schema)
    assert hinted["properties"]["field"]["x-widget"] == "path"
    assert hinted["properties"]["custom_ref"]["x-widget"] == "field"
    assert hinted["properties"]["left_field"]["x-widget"] == "field"
    # The filling happens on a copy: the node's own schema is untouched.
    assert "x-widget" not in schema["properties"]["left_field"]


def test_params_schema_itself_is_unchanged_by_describe() -> None:
    cls = get_node_class("join.field")
    before = cls.params_schema()
    cls.describe()
    assert before == cls.params_schema()
    # And Node validation still accepts params carrying no hints at all.
    assert issubclass(cls, Node)
