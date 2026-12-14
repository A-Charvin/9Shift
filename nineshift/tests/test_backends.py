"""Tests for the pluggable backend seam (nineshift.backends).

The seam is the foundation the grand-vision app rests on: a Backend
owns the SQL engine and all I/O, and callers depend on the Backend contract,
not on duckdb. These tests pin the contract so a future engine swap stays
honest -- and so no reader quietly re-binds duckdb behind the seam's back.
"""

from __future__ import annotations

import inspect
import pathlib

from nineshift.backends import Backend, DuckDBBackend, get_default_backend
from nineshift.engine.model import FeatureTable
from nineshift.engine.schema import FieldDef, FieldType, Schema


def test_duckdb_backend_is_a_backend_and_ready() -> None:
    be = DuckDBBackend.create()
    assert isinstance(be, Backend)
    # ensure_ready is idempotent and leaves the engine usable.
    be.ensure_ready()
    rel = be.sql("SELECT 42 AS answer")
    assert be.to_arrow_table(rel).to_pylist()[0]["answer"] == 42


def test_default_backend_factory_returns_backend() -> None:
    be = get_default_backend()
    assert isinstance(be, Backend)
    assert be.to_arrow_table(be.sql("SELECT 1 AS x")).to_pylist()[0]["x"] == 1


def test_backends_package_does_not_import_duckdb_outside_adapter() -> None:
    """The whole point of the seam: only the DuckDB adapter imports duckdb.

    Asserts on source (not sys.modules, which other tests may have populated)
    so a reader re-introducing a top-level ``import duckdb`` fails here.
    """
    import nineshift.backends as pkg

    pkg_dir = pathlib.Path(pkg.__file__).parent
    offenders: list[str] = []
    for path in pkg_dir.glob("*.py"):
        if path.name == "duckdb_backend.py":
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped == "import duckdb" or stripped.startswith("import duckdb "):
                offenders.append(path.name)
                break
    assert offenders == [], f"duckdb imported outside the adapter: {offenders}"


def test_featuretable_carries_a_backend() -> None:
    be = DuckDBBackend.create()
    con = be.connection
    be.sql("CREATE TABLE t AS SELECT 1 AS a")
    rel = con.sql("FROM t")
    schema = Schema((FieldDef("a", FieldType.INTEGER),))
    ft = FeatureTable(relation=rel, schema=schema, connection=con, backend=be)
    assert isinstance(ft.backend, Backend)
    # sql/register/to_arrow/persist all route through the backend.
    assert ft.to_arrow().to_pylist()[0]["a"] == 1


def test_featuretable_backfills_a_backend_from_connection() -> None:
    be = DuckDBBackend.create()
    con = be.connection
    be.sql("CREATE TABLE t2 AS SELECT 1 AS a")
    rel = con.sql("FROM t2")
    schema = Schema((FieldDef("a", FieldType.INTEGER),))
    # Built with only a connection (legacy call sites): __post_init__ backfills
    # a DuckDBBackend bound to that same connection, so the table still has a
    # working engine handle and callers never touch duckdb directly.
    ft = FeatureTable(relation=rel, schema=schema, connection=con)
    assert isinstance(ft.backend, DuckDBBackend)
    assert ft.backend.connection is con
    assert ft.to_arrow().to_pylist()[0]["a"] == 1


def test_backend_contract_surface_is_stable() -> None:
    """The Backend ABC exposes the methods every reader/writer depends on."""
    required = {"ensure_ready", "sql", "register", "unregister", "to_arrow_table", "copy_to"}
    assert required <= set(dir(Backend))
    # and DuckDBBackend implements each (not abstract).
    assert not inspect.isabstract(DuckDBBackend)
