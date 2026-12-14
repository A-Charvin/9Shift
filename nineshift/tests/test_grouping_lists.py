"""Tests for group processing and list attributes."""

from __future__ import annotations

import pytest

from nineshift.engine.grouping import (
    STREAMING_ORDER_WARNING,
    CompleteGroups,
    GroupSpec,
)
from nineshift.engine.lists import (
    LIST_METADATA_KEY,
    is_list_field,
    list_field_name,
    list_fields,
    mark_list_field,
    parse_list_field,
    validate_list_indices,
)
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError


def _schema() -> Schema:
    return Schema(
        (
            FieldDef("STATE", FieldType.VARCHAR),
            FieldDef("CITY", FieldType.VARCHAR),
            FieldDef("name{0}", FieldType.VARCHAR),
            FieldDef("name{1}", FieldType.VARCHAR),
        )
    )


def test_defaults_are_one_blocking_group() -> None:
    spec = GroupSpec()
    assert spec.is_single_group is True
    assert spec.is_streaming is False
    assert spec.warning() is None


def test_streaming_exposes_the_order_caveat() -> None:
    spec = GroupSpec(("STATE",), CompleteGroups.WHEN_GROUP_CHANGES)
    assert spec.is_streaming is True
    assert spec.warning() == STREAMING_ORDER_WARNING
    assert "arrival order" in (spec.warning() or "")


def test_group_by_fields_are_validated_against_the_schema() -> None:
    GroupSpec(("STATE",)).validate(_schema())
    with pytest.raises(SchemaError) as exc:
        GroupSpec(("STAE",)).validate(_schema())
    assert "Did you mean STATE?" == exc.value.hint


def test_list_field_names_and_parsing() -> None:
    assert list_field_name("name", 0) == "name{0}"
    assert list_field_name("name", 12) == "name{12}"
    assert parse_list_field("name{12}") == ("name", 12)
    assert parse_list_field("name") is None
    assert is_list_field("x{0}") is True
    with pytest.raises(ValueError):
        list_field_name("name", -1)


def test_list_fields_are_returned_in_index_order() -> None:
    schema = Schema(
        (
            FieldDef("x{2}", FieldType.VARCHAR),
            FieldDef("x{0}", FieldType.VARCHAR),
            FieldDef("x{1}", FieldType.VARCHAR),
        )
    )
    assert [f.name for f in list_fields(schema, "x")] == ["x{0}", "x{1}", "x{2}"]


def test_contiguous_from_zero_is_enforced() -> None:
    validate_list_indices(["x{0}", "x{1}", "x{2}", "plain"])
    with pytest.raises(SchemaError) as exc:
        validate_list_indices(["x{0}", "x{2}"])
    assert exc.value.field == "x"
    assert "contiguous" in exc.value.message


def test_marking_a_list_field_keeps_the_type_and_sets_metadata() -> None:
    field_def = FieldDef("name{0}", FieldType.VARCHAR)
    marked = mark_list_field(field_def, "name")
    assert marked.metadata[LIST_METADATA_KEY] == "name"
    assert marked.type is FieldType.VARCHAR
    assert marked.name == "name{0}"
