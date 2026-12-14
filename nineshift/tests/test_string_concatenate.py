"""Tests for the concatenation node (catalog: the concatenator entry)."""

from __future__ import annotations

import pathlib

import pytest

from nineshift.backends import DuckDBBackend
from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes.read_csv import ReadCsv
from nineshift.engine.nodes.string_concatenate import StringConcatenate
from nineshift.engine.peek_cache import clear_peek_cache
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def _parts() -> FeatureTable:
    backend = DuckDBBackend.create()
    rel = backend.sql(
        "SELECT * FROM (VALUES (100, 'Main St', NULL), "
        "(200, 'Oak Ave', 'Apt 4')) AS t(num, street, unit)"
    )
    return FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema(
            (
                FieldDef("num", FieldType.BIGINT),
                FieldDef("street", FieldType.VARCHAR),
                FieldDef("unit", FieldType.VARCHAR),
            )
        ),
        backend=backend,
    )


def _rows(table: FeatureTable) -> list[dict[str, object]]:
    typed: list[dict[str, object]] = table.to_arrow().to_pylist()
    return typed


def test_a_null_part_makes_the_whole_value_null() -> None:
    node = StringConcatenate(
        {"fields": ["num", "street", "unit"], "output": "line"}
    )
    values = [row["line"] for row in _rows(node.run({"in": _parts()})["out"])]
    assert values == [None, "200 Oak Ave Apt 4"]


def test_skip_nulls_drops_the_missing_part() -> None:
    node = StringConcatenate(
        {
            "fields": ["num", "street", "unit"],
            "output": "line",
            "skip_nulls": True,
        }
    )
    values = [row["line"] for row in _rows(node.run({"in": _parts()})["out"])]
    assert values == ["100 Main St", "200 Oak Ave Apt 4"]


def test_the_separator_is_literal_text() -> None:
    node = StringConcatenate(
        {
            "fields": ["num", "street"],
            "output": "line",
            "separator": ", ",
            "skip_nulls": True,
        }
    )
    values = [row["line"] for row in _rows(node.run({"in": _parts()})["out"])]
    assert values == ["100, Main St", "200, Oak Ave"]


def test_the_output_is_text_and_the_inputs_are_untouched(addresses_csv: pathlib.Path) -> None:
    src = ReadCsv({"path": str(addresses_csv)}).run({})["out"]
    node = StringConcatenate(
        {"fields": ["HOUSE_NUM", "CITY"], "output": "label", "skip_nulls": True}
    )
    out = node.run({"in": src})["out"]
    assert out.schema.get_field("label").type is FieldType.VARCHAR  # type: ignore[union-attr]
    assert out.schema.field_names() == [*src.schema.field_names(), "label"]


def test_an_unknown_column_is_a_fixable_error() -> None:
    node = StringConcatenate(
        {"fields": ["street", "city"], "output": "line"}
    )
    with pytest.raises(SchemaError) as exc:
        node.run({"in": _parts()})
    assert "city" in str(exc.value)
    assert exc.value.hint is not None


def test_an_output_name_that_already_exists_is_refused() -> None:
    node = StringConcatenate({"fields": ["street"], "output": "street"})
    with pytest.raises(SchemaError) as exc:
        node.run({"in": _parts()})
    assert "already exists" in str(exc.value)


def test_no_columns_is_refused() -> None:
    node = StringConcatenate({"fields": [], "output": "line"})
    with pytest.raises(SchemaError) as exc:
        node.run({"in": _parts()})
    assert "No columns" in str(exc.value)
