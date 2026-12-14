"""Tests for the text measurement node (catalog: the length calculator entry)."""

from __future__ import annotations

import pathlib

import pytest

from nineshift.backends import DuckDBBackend
from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes.read_csv import ReadCsv
from nineshift.engine.nodes.string_length import StringLength
from nineshift.engine.peek_cache import clear_peek_cache
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def _text() -> FeatureTable:
    backend = DuckDBBackend.create()
    rel = backend.sql("SELECT * FROM (VALUES ('abc'), (NULL)) AS t(s)")
    return FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema((FieldDef("s", FieldType.VARCHAR),)),
        backend=backend,
    )


def _rows(table: FeatureTable) -> list[dict[str, object]]:
    typed: list[dict[str, object]] = table.to_arrow().to_pylist()
    return typed


def test_characters_are_counted_and_null_stays_null() -> None:
    node = StringLength({"field": "s", "output": "n"})
    values = [row["n"] for row in _rows(node.run({"in": _text()})["out"])]
    assert values == [3, None]


def test_bytes_differ_from_characters_outside_ascii() -> None:
    backend = DuckDBBackend.create()
    rel = backend.sql("SELECT * FROM (VALUES ('caf' || chr(233))) AS t(s)")
    src = FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema((FieldDef("s", FieldType.VARCHAR),)),
        backend=backend,
    )
    characters = StringLength(
        {"field": "s", "output": "n", "unit": "characters"}
    ).run({"in": src})["out"]
    octets = StringLength(
        {"field": "s", "output": "n", "unit": "bytes"}
    ).run({"in": src})["out"]
    assert _rows(characters)[0]["n"] == 4
    assert _rows(octets)[0]["n"] == 5


def test_the_count_column_is_an_integer(addresses_csv: pathlib.Path) -> None:
    src = ReadCsv({"path": str(addresses_csv)}).run({})["out"]
    node = StringLength({"field": "CITY", "output": "city_len"})
    out = node.run({"in": src})["out"]
    assert out.schema.get_field("city_len").type is FieldType.BIGINT  # type: ignore[union-attr]
    assert out.schema.field_names() == [*src.schema.field_names(), "city_len"]


def test_a_numeric_column_is_refused_with_a_hint() -> None:
    backend = DuckDBBackend.create()
    rel = backend.sql("SELECT * FROM (VALUES (1)) AS t(n)")
    src = FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema((FieldDef("n", FieldType.INTEGER),)),
        backend=backend,
    )
    node = StringLength({"field": "n", "output": "len"})
    with pytest.raises(SchemaError) as exc:
        node.run({"in": src})
    assert "text column" in str(exc.value.hint).lower()


def test_an_unknown_column_is_a_fixable_error() -> None:
    node = StringLength({"field": "ss", "output": "n"})
    with pytest.raises(SchemaError) as exc:
        node.run({"in": _text()})
    assert exc.value.hint is not None
    assert "S" in exc.value.hint


def test_an_output_name_that_already_exists_is_refused() -> None:
    node = StringLength({"field": "s", "output": "s"})
    with pytest.raises(SchemaError) as exc:
        node.run({"in": _text()})
    assert "already exists" in str(exc.value)
