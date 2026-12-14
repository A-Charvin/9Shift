"""Tests for snapshot/diff delta core."""

from __future__ import annotations

from nineshift.backends import DuckDBBackend
from nineshift.engine.model import FeatureTable
from nineshift.engine.ng911_delta import (
    _normalize_wkt,
    delta_tables,
    diff_snapshots,
    snapshot_rows,
)
from nineshift.engine.schema import FieldDef, FieldType, Schema


def _table(rows_sql: str) -> FeatureTable:
    backend = DuckDBBackend.create()
    rel = backend.sql(f"SELECT * FROM (VALUES {rows_sql}) AS t(NGUID, St_Name, DateUpdate, Expire)")
    return FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema(
            fields=(
                FieldDef("NGUID", FieldType.VARCHAR),
                FieldDef("St_Name", FieldType.VARCHAR),
                FieldDef("DateUpdate", FieldType.TIMESTAMP),
                FieldDef("Expire", FieldType.TIMESTAMP),
            )
        ),
        backend=backend,
    )


def _rows(table: FeatureTable) -> list[dict[str, object]]:
    typed: list[dict[str, object]] = table.to_arrow().to_pylist()
    return typed


OLD = (
    "('urn:1', 'Main', '2026-01-01 00:00:00', NULL), "
    "('urn:2', 'King', '2026-01-01 00:00:00', NULL), "
    "('urn:3', 'Queen', '2026-01-01 00:00:00', NULL)"
)
NEW = (
    "('urn:1', 'Main', '2026-02-01 00:00:00', NULL), "
    "('urn:2', 'King Street', '2026-01-01 00:00:00', NULL), "
    "('urn:4', 'New', '2026-01-01 00:00:00', NULL)"
)


def test_normalize_wkt_unifies_fgdb_rounded_twins() -> None:
    full = _normalize_wkt("POINT (-76.6933189118521 44.4826208352366)")
    rounded = _normalize_wkt("POINT (-76.693318912 44.48262083499998)")
    assert full == rounded == "POINT (-76.693319 44.482621)"
    # A real ~10 m move still differs.
    moved = _normalize_wkt("POINT (-76.6934189118521 44.4826208352366)")
    assert moved != full


def test_snapshot_diff_sets() -> None:
    backend_old = _table(OLD)
    # Same backend session as the executor would provide: rebuild NEW on it.
    rel = backend_old.sql(f"SELECT * FROM (VALUES {NEW}) AS t(NGUID, St_Name, DateUpdate, Expire)")
    new_table = FeatureTable(
        relation=rel,
        connection=backend_old.connection,
        schema=backend_old.schema,
        backend=backend_old.backend,
    )
    diff = diff_snapshots(
        snapshot_rows(backend_old, "SiteStructureAddressPoint"),
        snapshot_rows(new_table, "SiteStructureAddressPoint"),
    )
    # urn:1 unchanged attributes (DateUpdate excluded from hash) -> no diff
    assert diff["added"] == ["urn:4"]
    assert diff["changed"] == ["urn:2"]
    assert diff["removed"] == ["urn:3"]


def test_delta_tables_split_and_expire() -> None:
    old_table = _table(OLD)
    rel = old_table.sql(f"SELECT * FROM (VALUES {NEW}) AS t(NGUID, St_Name, DateUpdate, Expire)")
    new_table = FeatureTable(
        relation=rel,
        connection=old_table.connection,
        schema=old_table.schema,
        backend=old_table.backend,
    )
    delta, retired = delta_tables(
        new_table, old_table, "SiteStructureAddressPoint", now="2026-03-01 00:00:00"
    )
    delta_rows = _rows(delta)
    assert {r["NGUID"] for r in delta_rows} == {"urn:2", "urn:4"}
    retired_rows = _rows(retired)
    assert len(retired_rows) == 1
    assert retired_rows[0]["NGUID"] == "urn:3"
    assert str(retired_rows[0]["Expire"]).startswith("2026-03-01")
