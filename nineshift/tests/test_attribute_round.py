"""Tests for the rounding node (catalog: the rounder entry)."""

from __future__ import annotations

import pathlib

import pytest

from nineshift.backends import DuckDBBackend
from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes.attribute_round import AttributeRound
from nineshift.engine.nodes.read_csv import ReadCsv
from nineshift.engine.peek_cache import clear_peek_cache
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def _src(addresses_csv: pathlib.Path) -> FeatureTable:
    return ReadCsv({"path": str(addresses_csv)}).run({})["out"]


def _rows(table: FeatureTable) -> list[dict[str, object]]:
    typed: list[dict[str, object]] = table.to_arrow().to_pylist()
    return typed


def _one(values: list[float | None], **params: object) -> list[float | None]:
    """Round a hand-built one-column table and read the column back."""
    backend = DuckDBBackend.create()
    body = ", ".join(f"({v!r})" if v is not None else "(NULL)" for v in values)
    rel = backend.sql(f"SELECT * FROM (VALUES {body}) AS t(x)")
    table = FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema((FieldDef("x", FieldType.DOUBLE),)),
        backend=backend,
    )
    out = AttributeRound({"fields": ["x"], **params}).run({"in": table})["out"]
    column: list[float | None] = []
    for row in _rows(out):
        value = row["x"]
        column.append(None if value is None else float(str(value)))
    return column


def test_nearest_is_half_up() -> None:
    assert _one([1.25, 1.35, -1.25], decimals=1) == [1.3, 1.4, -1.3]


def test_up_and_down_differ_from_nearest() -> None:
    assert _one([1.21, 1.29], decimals=1, rounding="up") == [1.3, 1.3]
    assert _one([1.21, 1.29], decimals=1, rounding="down") == [1.2, 1.2]


def test_negative_decimals_round_to_tens() -> None:
    assert _one([1234.0, 1250.0], decimals=-2) == [1200.0, 1300.0]


def test_nulls_stay_null() -> None:
    assert _one([None, 1.26], decimals=1) == [None, 1.3]


def test_the_column_keeps_its_logical_type(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    out = AttributeRound(
        {"fields": ["LATITUDE"], "decimals": 2}
    ).run({"in": src})["out"]
    assert out.schema.get_field("LATITUDE").type is FieldType.DOUBLE  # type: ignore[union-attr]
    assert out.schema.field_names() == src.schema.field_names()


def test_an_unknown_column_is_a_fixable_error(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeRound({"fields": ["LATITUDEE"]})
    with pytest.raises(SchemaError) as exc:
        node.run({"in": src})
    assert exc.value.hint is not None
    assert "LATITUDE" in exc.value.hint


def test_a_text_column_is_refused_with_a_hint(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeRound({"fields": ["CITY"]})
    with pytest.raises(SchemaError) as exc:
        node.run({"in": src})
    assert "numeric" in str(exc.value.hint).lower()
