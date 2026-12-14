"""Proof that the backend seam is real: a graph runs on a non-DuckDB engine.

DuckDB is the default backend, so a seam that only ever carries DuckDB would be
indistinguishable from no seam at all. These tests run 9Shift's own
``FeatureTable`` on :class:`~nineshift.backends.sqlite_backend.SQLiteBackend` -
stdlib SQLite, no spatial, no DuckDB - and pin both what works and where the
portability boundary honestly lies.

If a future change quietly re-hardwires the engine to DuckDB, the cross-backend
tests here fail.
"""

from __future__ import annotations

import pathlib
import tempfile
from collections.abc import Callable

import pytest

from nineshift.backends import DuckDBBackend, SQLiteBackend, available_backends
from nineshift.backends.base import Backend
from nineshift.engine.model import FeatureTable
from nineshift.engine.node import Node
from nineshift.engine.schema import FieldDef, FieldType, Schema


def _table(backend: SQLiteBackend) -> FeatureTable:
    """A small FeatureTable built entirely on the SQLite backend."""
    backend.sql("CREATE TABLE people (name TEXT, age INTEGER)")
    backend.connection.executemany(
        "INSERT INTO people VALUES (?, ?)", [("ann", 41), ("bob", 17), ("cyd", 33)]
    )
    rel = backend.sql("SELECT * FROM people")
    schema = Schema(
        (
            FieldDef("name", FieldType.VARCHAR),
            FieldDef("age", FieldType.INTEGER),
        )
    )
    return FeatureTable(
        relation=rel, connection=backend.connection, schema=schema, backend=backend
    )


def test_sqlite_is_registered_as_a_backend() -> None:
    assert "sqlite" in available_backends()
    assert "duckdb" in available_backends()


def test_sqlite_backend_fills_the_contract() -> None:
    be = SQLiteBackend.create()
    be.sql("CREATE TABLE t (a INTEGER)")
    be.connection.execute("INSERT INTO t VALUES (7)")
    assert be.to_arrow_table(be.sql("SELECT * FROM t")).to_pylist() == [{"a": 7}]


def test_featuretable_runs_sql_on_sqlite() -> None:
    """The core proof: a FeatureTable's engine work goes through its backend."""
    ft = _table(SQLiteBackend.create())
    assert ft.engine.name == "sqlite"
    out = ft.sql("SELECT name FROM people WHERE age >= 18 ORDER BY name")
    assert [r["name"] for r in ft.engine.to_arrow_table(out).to_pylist()] == ["ann", "cyd"]


def test_featuretable_register_and_to_arrow_on_sqlite() -> None:
    ft = _table(SQLiteBackend.create())
    ft.register("grownups")
    try:
        rows = ft.engine.to_arrow_table(ft.sql("SELECT COUNT(*) AS n FROM grownups"))
        assert rows.to_pylist() == [{"n": 3}]
    finally:
        ft.unregister("grownups")


def test_to_arrow_on_sqlite_matches_duckdb_for_plain_sql() -> None:
    """Same SQL, two engines, same answer - the portability claim, checked."""
    sqlite_ft = _table(SQLiteBackend.create())
    sqlite_rows = sqlite_ft.engine.to_arrow_table(
        sqlite_ft.sql("SELECT name, age FROM people ORDER BY age DESC")
    ).to_pylist()

    duck = DuckDBBackend.create()
    rel = duck.sql(
        "SELECT * FROM (VALUES ('ann', 41), ('bob', 17), ('cyd', 33)) "
        "AS t(name, age) ORDER BY age DESC"
    )
    assert sqlite_rows == duck.to_arrow_table(rel).to_pylist()


def test_sqlite_refuses_spatial_writes_by_name() -> None:
    """No GDAL here: say so, rather than writing an empty file."""
    ft = _table(SQLiteBackend.create())
    with pytest.raises(NotImplementedError, match="cannot write driver"):
        ft.engine.copy_to(ft.relation, "out.gpkg", driver="GPKG", srs="EPSG:4326")


def test_sqlite_refuses_an_srs() -> None:
    ft = _table(SQLiteBackend.create())
    with pytest.raises(NotImplementedError, match="cannot write an SRS"):
        ft.engine.copy_to(ft.relation, "out.csv", driver="CSV", srs="EPSG:4326")


def test_sqlite_writes_csv() -> None:
    ft = _table(SQLiteBackend.create())
    with tempfile.TemporaryDirectory() as tmp:
        target = str(pathlib.Path(tmp) / "people.csv")
        rows = ft.engine.to_arrow_table(ft.sql("SELECT * FROM people ORDER BY name"))
        ft.engine.copy_to(rows, target, driver="CSV")
        text = pathlib.Path(target).read_text(encoding="utf-8")
        assert text.splitlines()[0] == "name,age"
        assert "ann,41" in text


def test_duckdb_only_sql_is_a_visible_boundary() -> None:
    """DuckDB syntax does not silently pass on SQLite - it raises where used.

    This is the seam doing its job: the dialect difference surfaces as an error
    at the call site instead of producing wrong data.
    """
    import sqlite3

    ft = _table(SQLiteBackend.create())
    with pytest.raises(sqlite3.OperationalError):
        ft.sql("SELECT * RENAME (name AS label) FROM people")


def test_featuretable_backfills_duckdb_only_for_a_bare_connection() -> None:
    """A legacy connection-only table still gets DuckDB, so old call sites work."""
    import duckdb

    con = duckdb.connect()
    con.execute("CREATE TABLE t AS SELECT 1 AS a")
    ft = FeatureTable(
        relation=con.sql("FROM t"),
        schema=Schema((FieldDef("a", FieldType.INTEGER),)),
        connection=con,
    )
    assert ft.engine.name == "duckdb"


# -- real nodes on a non-DuckDB engine -------------------------------------
# The point of the projection helpers and the capability surface: ordinary
# attribute nodes must *run* on SQLite, not merely fail politely. Each test
# runs the same node on both engines and asserts identical rows.

_PEOPLE = [("ann", 41), ("bob", 17), ("cyd", 33)]


def _people_on(backend: Backend) -> FeatureTable:
    """The same three rows on any backend, with a schema to match."""
    if backend.name == "sqlite":
        assert isinstance(backend, SQLiteBackend)
        backend.sql("CREATE TABLE people (name TEXT, age INTEGER)")
        backend.connection.executemany("INSERT INTO people VALUES (?, ?)", _PEOPLE)
        rel = backend.sql("SELECT * FROM people")
    else:
        rel = backend.sql(
            "SELECT * FROM (VALUES ('ann', 41), ('bob', 17), ('cyd', 33)) "
            "AS t(name, age)"
        )
    return FeatureTable(
        relation=rel,
        connection=getattr(backend, "connection", None),
        schema=Schema((FieldDef("name", FieldType.VARCHAR), FieldDef("age", FieldType.INTEGER))),
        backend=backend,
    )


def _values(backend: Backend, out: FeatureTable) -> list[list[object]]:
    """The output rows as plain lists, via the backend that produced them."""
    return [list(r.values()) for r in backend.to_arrow_table(out.relation).to_pylist()]


def _rows_on_both(
    make_node: Callable[[], Node], params: dict[str, object]
) -> list[list[list[object]]]:
    """Run the same node on SQLite and DuckDB over identical data.

    Returns ``[sqlite_rows, duckdb_rows]`` so a test can assert both that the
    node ran at all on a non-DuckDB engine and that the two agree.
    """
    del params  # the node carries its own params; kept for call-site symmetry
    outs = []
    for backend in (SQLiteBackend.create(), DuckDBBackend.create()):
        src = _people_on(backend)
        out = make_node().run({"in": src})["out"]
        outs.append(_values(backend, out))
    return outs


def test_field_range_map_runs_on_sqlite_and_matches_duckdb() -> None:
    """The newest node is portable: no QUALIFY, no DuckDB-only syntax."""
    from nineshift.engine.nodes.field_range_map import FieldRangeMap

    def make() -> FieldRangeMap:
        return FieldRangeMap(
            {
                "field": "age",
                "name": "band",
                "ranges": [
                    {"lo": 0, "hi": 18, "label": "minor"},
                    {"lo": 18, "hi": None, "label": "adult"},
                ],
                "default": "unknown",
            }
        )

    sqlite_rows, duck_rows = _rows_on_both(make, {})
    assert sqlite_rows == duck_rows
    assert sqlite_rows == [
        ["ann", 41, "adult"],
        ["bob", 17, "minor"],
        ["cyd", 33, "adult"],
    ]


def test_capability_gate_names_the_backend() -> None:
    """A node needing a missing capability fails at that node, by name."""
    be = SQLiteBackend.create()
    with pytest.raises(NotImplementedError, match="sqlite backend does not support spatial"):
        be.require("spatial")
    # DuckDB has it, so the same call is silent.
    DuckDBBackend.create().require("spatial")


def test_capabilities_are_declared_per_backend() -> None:
    assert SQLiteBackend.create().capabilities.spatial is False
    duck = DuckDBBackend.create().capabilities
    assert duck.spatial and duck.qualify and duck.unnest
