"""Tests for ``row.union`` (bulk input stacking)."""

from __future__ import annotations

import pytest

from nineshift.backends import DuckDBBackend
from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes.row_union import RowUnion
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError


def _table(
    values: str,
    fields: tuple[str, ...] = ("a",),
    backend: DuckDBBackend | None = None,
) -> FeatureTable:
    # One shared backend per test, mirroring the executor's single session.
    backend = backend or DuckDBBackend.create()
    rel = backend.sql(f"SELECT * FROM (VALUES {values}) AS t({', '.join(fields)})")
    return FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema(tuple(FieldDef(f, FieldType.VARCHAR) for f in fields)),
        backend=backend,
    )


def _rows(table: FeatureTable) -> list[dict[str, object]]:
    typed: list[dict[str, object]] = table.to_arrow().to_pylist()
    return typed


def test_union_stacks_same_shaped_tables() -> None:
    backend = DuckDBBackend.create()
    node = RowUnion({})
    out = node.run(
        {
            "rows_0": _table("('x'), ('y')", backend=backend),
            "rows_1": _table("('z')", backend=backend),
        }
    )["out"]
    assert [r["a"] for r in _rows(out)] == ["x", "y", "z"]


def test_union_mismatched_fields_is_refused() -> None:
    backend = DuckDBBackend.create()
    node = RowUnion({})
    with pytest.raises(SchemaError) as exc:
        node.run(
            {
                "rows_0": _table("('x')", ("a",), backend),
                "rows_1": _table("('x', 'y')", ("a", "b"), backend),
            }
        )
    assert "extra: b" in str(exc.value)


def test_union_single_input_passes_through() -> None:
    node = RowUnion({})
    out = node.run({"rows_0": _table("('x')")})["out"]
    assert [r["a"] for r in _rows(out)] == ["x"]
