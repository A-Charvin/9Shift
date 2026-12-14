"""Tests for the function node (engine-spec §12, the node surface)."""

from __future__ import annotations

import pathlib

import pytest

from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes.attribute_function import AttributeFunction
from nineshift.engine.nodes.read_csv import ReadCsv
from nineshift.engine.peek_cache import clear_peek_cache
from nineshift.engine.schema import FieldType, SchemaError


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def _src(addresses_csv: pathlib.Path) -> FeatureTable:
    return ReadCsv({"path": str(addresses_csv)}).run({})["out"]


def _rows(table: FeatureTable) -> list[dict[str, object]]:
    typed: list[dict[str, object]] = table.to_arrow().to_pylist()
    return typed


def _type_of(table: FeatureTable, name: str) -> FieldType:
    found = table.schema.get_field(name)
    assert found is not None
    return found.type


def test_upper_case_function_writes_a_new_column(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeFunction(
        {"function": "UpperCase", "field": "CITY", "name": "CITY_UP"}
    )
    out = node.run({"in": src})["out"]
    assert _type_of(out, "CITY_UP") is FieldType.VARCHAR
    for row in _rows(out):
        assert row["CITY_UP"] == str(row["CITY"]).upper()


def test_a_literal_first_argument_uses_arg1(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeFunction({"function": "Abs", "arg1": "-5", "name": "MAG"})
    out = node.run({"in": src})["out"]
    assert {row["MAG"] for row in _rows(out)} == {5}


def test_two_column_arguments_add_them(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeFunction(
        {"function": "Add", "field": "HOUSE_NUM", "arg2": "1", "name": "NEXT"}
    )
    out = node.run({"in": src})["out"]
    for row in _rows(out):
        assert float(str(row["NEXT"])) == float(str(row["HOUSE_NUM"])) + 1


def test_in_place_overwrites_the_field(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeFunction(
        {"function": "LowerCase", "field": "CITY", "target": "in_place"}
    )
    out = node.run({"in": src})["out"]
    assert out.schema.field_names() == src.schema.field_names()
    for row in _rows(out):
        assert row["CITY"] == str(row["CITY"]).lower()


def test_the_return_type_drives_the_new_column_type(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeFunction({"function": "Year", "field": "CITY", "name": "YR"})
    # Year returns integer; the column is BIGINT even on a text input (the cast
    # is the engine's job at run time).
    out = node.infer_schema({"in": src.schema})["out"]
    field = out.get_field("YR")
    assert field is not None
    assert field.type is FieldType.BIGINT


def test_an_unknown_function_is_a_fixable_error(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeFunction({"function": "UpperCasee", "field": "CITY", "name": "X"})
    with pytest.raises(SchemaError) as exc:
        node.infer_schema({"in": src.schema})
    assert exc.value.hint is not None
    assert "UpperCase" in exc.value.hint


def test_a_feature_mutating_function_is_refused(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeFunction({"function": "XValue", "field": "CITY", "name": "X"})
    with pytest.raises(SchemaError) as exc:
        node.infer_schema({"in": src.schema})
    assert "cannot be used" in exc.value.message


def test_an_unknown_field_is_a_fixable_error(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeFunction({"function": "UpperCase", "field": "CITYY", "name": "X"})
    with pytest.raises(SchemaError) as exc:
        node.infer_schema({"in": src.schema})
    assert exc.value.hint is not None


def test_in_place_needs_a_field(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeFunction(
        {"function": "Abs", "arg1": "1", "target": "in_place"}
    )
    with pytest.raises(SchemaError) as exc:
        node.infer_schema({"in": src.schema})
    assert "needs a 'field'" in exc.value.message


def test_a_new_name_that_collides_is_refused(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeFunction(
        {"function": "UpperCase", "field": "CITY", "name": "CITY"}
    )
    with pytest.raises(SchemaError):
        node.infer_schema({"in": src.schema})
