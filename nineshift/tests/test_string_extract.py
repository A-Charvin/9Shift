"""Tests for the regex extraction node (catalog: the regex searcher entry)."""

from __future__ import annotations

import pathlib

import pytest

from nineshift.backends import DuckDBBackend
from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes.read_csv import ReadCsv
from nineshift.engine.nodes.string_extract import StringExtract
from nineshift.engine.peek_cache import clear_peek_cache
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def _one_column(values: list[str | None]) -> FeatureTable:
    backend = DuckDBBackend.create()
    body = ", ".join(f"({v!r})" if v is not None else "(NULL)" for v in values)
    rel = backend.sql(f"SELECT * FROM (VALUES {body}) AS t(line)")
    return FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema((FieldDef("line", FieldType.VARCHAR),)),
        backend=backend,
    )


def _rows(table: FeatureTable) -> list[dict[str, object]]:
    typed: list[dict[str, object]] = table.to_arrow().to_pylist()
    return typed


def test_groups_become_columns() -> None:
    src = _one_column(["123 Main St, Springfield", "9 Oak Ave, Shelby"])
    node = StringExtract(
        {
            "field": "line",
            "pattern": r"^(\d+) (.*?), (.*)$",
            "outputs": ["number", "street", "city"],
        }
    )
    rows = _rows(node.run({"in": src})["out"])
    assert [row["number"] for row in rows] == ["123", "9"]
    assert [row["street"] for row in rows] == ["Main St", "Oak Ave"]
    assert [row["city"] for row in rows] == ["Springfield", "Shelby"]


def test_a_non_match_is_null_not_an_error() -> None:
    src = _one_column(["123 Main St", "no digits here"])
    node = StringExtract(
        {"field": "line", "pattern": r"^(\d+)", "outputs": ["number"]}
    )
    rows = _rows(node.run({"in": src})["out"])
    assert rows[0]["number"] == "123"
    assert rows[1]["number"] is None


def test_required_turns_a_non_match_into_an_error() -> None:
    src = _one_column(["123 Main St", "no digits here"])
    node = StringExtract(
        {
            "field": "line",
            "pattern": r"^(\d+)",
            "outputs": ["number"],
            "required": True,
        }
    )
    with pytest.raises(SchemaError) as exc:
        node.run({"in": src})
    assert "do not match" in str(exc.value)


def test_the_new_columns_are_declared_as_text(addresses_csv: pathlib.Path) -> None:
    src = ReadCsv({"path": str(addresses_csv)}).run({})["out"]
    node = StringExtract(
        {"field": "CITY", "pattern": r"^(S.*?)(\s.*)?$", "outputs": ["head", "tail"]}
    )
    out = node.run({"in": src})["out"]
    assert out.schema.get_field("head").type is FieldType.VARCHAR  # type: ignore[union-attr]
    assert out.schema.field_names()[-2:] == ["head", "tail"]


def test_a_lookahead_is_refused_with_the_construct_named() -> None:
    src = _one_column(["123 Main St"])
    node = StringExtract(
        {"field": "line", "pattern": r"^(\d+)(?= )", "outputs": ["number"]}
    )
    with pytest.raises(SchemaError) as exc:
        node.run({"in": src})
    assert "look-ahead" in str(exc.value)


def test_a_backreference_is_refused() -> None:
    src = _one_column(["aa"])
    node = StringExtract(
        {"field": "line", "pattern": r"^(a)\1$", "outputs": ["whole"]}
    )
    with pytest.raises(SchemaError) as exc:
        node.run({"in": src})
    assert "backreference" in str(exc.value)


def test_the_name_count_must_match_the_group_count() -> None:
    src = _one_column(["123 Main St"])
    node = StringExtract(
        {"field": "line", "pattern": r"^(\d+)", "outputs": ["a", "b"]}
    )
    with pytest.raises(SchemaError) as exc:
        node.run({"in": src})
    assert "capture group" in str(exc.value)


def test_an_output_name_that_already_exists_is_refused() -> None:
    src = _one_column(["123 Main St"])
    node = StringExtract(
        {"field": "line", "pattern": r"^(\d+)", "outputs": ["line"]}
    )
    with pytest.raises(SchemaError) as exc:
        node.run({"in": src})
    assert "already exists" in str(exc.value)


def test_an_unknown_input_column_is_a_fixable_error() -> None:
    src = _one_column(["123 Main St"])
    node = StringExtract(
        {"field": "lines", "pattern": r"^(\d+)", "outputs": ["number"]}
    )
    with pytest.raises(SchemaError) as exc:
        node.run({"in": src})
    assert exc.value.hint is not None
    assert "LINE" in exc.value.hint
