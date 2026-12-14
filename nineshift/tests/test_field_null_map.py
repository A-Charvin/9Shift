"""Tests for field.null_map - null / empty / missing reconciliation.

The node's whole job is that the three "no value" representations are distinct
and that converting between them is explicit. These tests pin each documented
source and target, the text-only rule for empty strings, and the fact that
"missing" is a property of a column rather than a row.
"""

from __future__ import annotations

import pathlib

import pytest

from nineshift.backends import DuckDBBackend, SQLiteBackend
from nineshift.backends.base import Backend
from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes.field_null_map import FieldNullMap
from nineshift.engine.nodes.read_csv import ReadCsv
from nineshift.engine.peek_cache import clear_peek_cache
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError

# A table where the three representations all occur in one text column.
ROWS = [
    {"id": 1, "note": "kept"},
    {"id": 2, "note": None},
    {"id": 3, "note": ""},
]


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def _src() -> FeatureTable:
    backend = DuckDBBackend.create()
    rel = backend.sql(
        "SELECT * FROM (VALUES (1, 'kept'), (2, NULL), (3, '')) AS t(id, note)"
    )
    return FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema(
            (FieldDef("id", FieldType.INTEGER), FieldDef("note", FieldType.VARCHAR))
        ),
        backend=backend,
    )


def _out(node: FieldNullMap, src: FeatureTable | None = None) -> list[dict[str, object]]:
    table = node.run({"in": src or _src()})["out"]
    rows: list[dict[str, object]] = table.to_arrow().to_pylist()
    return rows


# -- sources ---------------------------------------------------------------


def test_null_source_maps_to_a_new_value() -> None:
    rows = _out(
        FieldNullMap(
            {"fields": ["note"], "if_is": ["null"], "map_to": "value", "new_value": "MISSING"}
        )
    )
    assert [r["note"] for r in rows] == ["kept", "MISSING", ""]


def test_empty_source_maps_to_null() -> None:
    rows = _out(FieldNullMap({"fields": ["note"], "if_is": ["empty"], "map_to": "null"}))
    assert [r["note"] for r in rows] == ["kept", None, None]


def test_null_and_empty_together() -> None:
    rows = _out(
        FieldNullMap(
            {"fields": ["note"], "if_is": ["null", "empty"], "map_to": "value", "new_value": "X"}
        )
    )
    assert [r["note"] for r in rows] == ["kept", "X", "X"]


def test_if_string_matches_exactly() -> None:
    rows = _out(
        FieldNullMap(
            {
                "fields": ["note"],
                "if_is": [],
                "if_string": "kept",
                "map_to": "value",
                "new_value": "gone",
            }
        )
    )
    assert [r["note"] for r in rows] == ["gone", None, ""]


def test_if_regex_matches_by_contains() -> None:
    rows = _out(
        FieldNullMap(
            {
                "fields": ["note"],
                "if_is": [],
                "if_regex": "^k",
                "map_to": "value",
                "new_value": "hit",
            }
        )
    )
    assert [r["note"] for r in rows] == ["hit", None, ""]


def test_regex_is_case_sensitive() -> None:
    rows = _out(
        FieldNullMap(
            {
                "fields": ["note"],
                "if_is": [],
                "if_regex": "^K",
                "map_to": "value",
                "new_value": "hit",
            }
        )
    )
    assert [r["note"] for r in rows] == ["kept", None, ""]


# -- targets ---------------------------------------------------------------


def test_map_to_empty_string() -> None:
    rows = _out(FieldNullMap({"fields": ["note"], "if_is": ["null"], "map_to": "empty"}))
    assert [r["note"] for r in rows] == ["kept", "", ""]


def test_map_to_missing_drops_the_column() -> None:
    node = FieldNullMap({"fields": ["note"], "if_is": ["null"], "map_to": "missing"})
    rows = _out(node)
    assert "note" not in rows[0]
    assert [r["id"] for r in rows] == [1, 2, 3]


def test_missing_source_on_an_absent_column_is_a_no_op() -> None:
    """Naming a column that is not there, with only 'missing', changes nothing."""
    node = FieldNullMap(
        {"fields": ["nope"], "if_is": ["missing"], "map_to": "value", "new_value": "x"}
    )
    rows = _out(node)
    assert set(rows[0]) == {"id", "note"}


def test_row_count_is_preserved_through_every_target() -> None:
    for target in ("null", "empty", "value"):
        params: dict[str, object] = {"fields": ["note"], "if_is": ["null"], "map_to": target}
        if target == "value":
            params["new_value"] = "v"
        assert len(_out(FieldNullMap(params))) == 3


# -- schema ----------------------------------------------------------------


def test_new_field_order_and_types_survive() -> None:
    node = FieldNullMap(
        {"fields": ["note"], "if_is": ["null"], "map_to": "value", "new_value": "x"}
    )
    out = node.run({"in": _src()})["out"]
    assert out.schema.field_names() == ["id", "note"]
    assert out.schema.get_field("note").type is FieldType.VARCHAR  # type: ignore[union-attr]


def test_null_target_keeps_nullability() -> None:
    src = _src()
    node = FieldNullMap({"fields": ["note"], "if_is": ["empty"], "map_to": "null"})
    out = node.infer_schema({"in": src.schema})["out"]
    assert out.get_field("note").nullable is True  # type: ignore[union-attr]


# -- errors ----------------------------------------------------------------


def test_empty_test_on_a_numeric_column_is_refused() -> None:
    with pytest.raises(SchemaError) as exc:
        FieldNullMap(
            {"fields": ["id"], "if_is": ["empty"], "map_to": "null"}
        ).infer_schema({"in": _src().schema})
    assert "text" in (exc.value.message or "").lower()


def test_empty_target_on_a_numeric_column_is_refused() -> None:
    with pytest.raises(SchemaError) as exc:
        FieldNullMap(
            {"fields": ["id"], "if_is": ["null"], "map_to": "empty"}
        ).infer_schema({"in": _src().schema})
    assert "text" in (exc.value.message or "").lower()


def test_no_rule_is_refused() -> None:
    with pytest.raises(SchemaError) as exc:
        FieldNullMap({"fields": ["note"], "if_is": [], "map_to": "null"}).infer_schema(
            {"in": _src().schema}
        )
    assert exc.value.field == "if_is"


def test_value_target_without_new_value_is_refused() -> None:
    with pytest.raises(SchemaError) as exc:
        FieldNullMap(
            {"fields": ["note"], "if_is": ["null"], "map_to": "value"}
        ).infer_schema({"in": _src().schema})
    assert exc.value.field == "new_value"


def test_empty_fields_is_refused() -> None:
    # The JSON Schema catches this at construction, with a dotted path.
    with pytest.raises(SchemaError):
        FieldNullMap({"fields": [], "if_is": ["null"], "map_to": "null"})


def test_params_validated_at_construction() -> None:
    with pytest.raises(SchemaError):
        FieldNullMap({"fields": ["note"], "map_to": "null"})  # missing if_is


# -- portability -----------------------------------------------------------


def _rows_on(backend: Backend) -> list[list[object]]:
    if backend.name == "sqlite":
        assert isinstance(backend, SQLiteBackend)
        backend.sql("CREATE TABLE t (id INTEGER, note TEXT)")
        backend.connection.executemany(
            "INSERT INTO t VALUES (?, ?)", [(1, "kept"), (2, None), (3, "")]
        )
        rel = backend.sql("SELECT * FROM t")
    else:
        rel = backend.sql(
            "SELECT * FROM (VALUES (1, 'kept'), (2, NULL), (3, '')) AS t(id, note)"
        )
    src = FeatureTable(
        relation=rel,
        connection=getattr(backend, "connection", None),
        schema=Schema(
            (FieldDef("id", FieldType.INTEGER), FieldDef("note", FieldType.VARCHAR))
        ),
        backend=backend,
    )
    node = FieldNullMap(
        {"fields": ["note"], "if_is": ["null", "empty"], "map_to": "value", "new_value": "X"}
    )
    out = node.run({"in": src})["out"]
    return [list(r.values()) for r in backend.to_arrow_table(out.relation).to_pylist()]


def test_runs_on_sqlite_and_matches_duckdb() -> None:
    assert _rows_on(SQLiteBackend.create()) == _rows_on(DuckDBBackend.create())
    assert _rows_on(SQLiteBackend.create()) == [[1, "kept"], [2, "X"], [3, "X"]]


def test_read_csv_null_semantics_are_not_required_by_the_node(addresses_csv: pathlib.Path) -> None:
    """The node works on a reader's output without depending on its null config."""
    src = ReadCsv({"path": str(addresses_csv)}).run({})["out"]
    node = FieldNullMap(
        {"fields": ["LATITUDE"], "if_is": ["null"], "map_to": "value", "new_value": "0"}
    )
    rows = _out(node, src)
    # Row 9 has no LATITUDE in the fixture; it becomes the literal, cast back to
    # the column's own type (a number, not the string it was written as).
    assert len(rows) == 10
    assert rows[8]["LATITUDE"] == 0
