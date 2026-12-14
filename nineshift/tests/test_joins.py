"""Tests for the join nodes added in wave 4.

A join is the first two-input node in the catalog, so the tests check two things
beyond the usual pure/total/symmetric contract:

* the output is the left table's rows (and columns) *extended* with the right
  table's attributes - never the other way round, and never a swapped geometry;
* a missing port, an unknown field, or (for a spatial join) an input with no
  geometry is a *hinted* config error caught in ``infer_schema`` so the UI shows
  it before anything runs.

Both join inputs must live on the *same* DuckDB connection: a join registers
both relations on the left table's connection, so the helpers build the right
table with ``_right(left, ...)``.
"""

from __future__ import annotations

import pathlib

import duckdb
import pytest

from nineshift.engine.executor import load_workflow, run_workflow
from nineshift.engine.model import FeatureTable, load_spatial
from nineshift.engine.nodes import (
    FieldJoin,
    ReadCsv,
    SpatialJoin,
)
from nineshift.engine.peek_cache import clear_peek_cache
from nineshift.engine.schema import CRS, FieldDef, FieldType, Schema, SchemaError


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def _plain(addresses_csv: pathlib.Path) -> FeatureTable:
    return ReadCsv({"path": str(addresses_csv)}).run({})["out"]


def _points(addresses_csv: pathlib.Path) -> FeatureTable:
    return ReadCsv(
        {
            "path": str(addresses_csv),
            "x_field": "LONGITUDE",
            "y_field": "LATITUDE",
            "source_crs": 4326,
        }
    ).run({})["out"]


def _table(
    sql: str,
    fields: tuple[FieldDef, ...],
    *,
    crs: CRS | None = None,
    geom: str | None = None,
    con: duckdb.DuckDBPyConnection | None = None,
) -> FeatureTable:
    """A throwaway in-memory FeatureTable (optionally spatial).

    Pass ``con`` to build on an existing connection - the two sides of a join
    must share one.
    """
    if con is None:
        con = duckdb.connect()
    if geom is not None:
        # Ensure spatial is loaded on whatever connection we were handed - the
        # two join inputs must share one, and ST_GeomFromText needs the extension.
        load_spatial(con)
    rel = con.sql(sql)
    schema = Schema(fields=fields, geometry_field=geom, crs=crs)
    return FeatureTable(relation=rel, schema=schema, connection=con, geometry_field=geom)


def _right(left: FeatureTable, sql: str, fields: tuple[FieldDef, ...]) -> FeatureTable:
    """Build a right-hand table sharing the left table's DuckDB connection."""
    return _table(sql, fields, con=left.connection)


METRO_BOX = "POLYGON((-94 43, -92 43, -92 46, -94 46, -94 43))"


def _polygons(
    left: FeatureTable, values: list[str]
) -> FeatureTable:
    body = ", ".join(f"(ST_GeomFromText('{wkt}'))" for wkt in values)
    return _table(
        f"SELECT * FROM (VALUES {body}) t(geometry)",
        (FieldDef("geometry", FieldType.GEOMETRY),),
        crs=CRS.from_epsg(4326),
        geom="geometry",
        con=left.connection,
    )


# -- join.field ----------------------------------------------------------- #


def test_field_join_attaches_right_columns(addresses_csv: pathlib.Path) -> None:
    left = _plain(addresses_csv)
    right = _right(
        left,
        "SELECT * FROM (VALUES ('MN', 'Minnesota'), ('WI', 'Wisconsin')) t(STATE, STATE_NAME)",
        (FieldDef("STATE", FieldType.VARCHAR), FieldDef("STATE_NAME", FieldType.VARCHAR)),
    )
    node = FieldJoin({"left_field": "STATE", "right_field": "STATE"})
    out = node.run({"left": left, "right": right})["out"]
    # Every left row survives an inner join on a key that all match.
    assert out.count() == 10
    assert "STATE_NAME" in out.schema.field_names()
    vals = out.relation.project("STATE_NAME").fetchall()
    assert all(v[0] == "Minnesota" for v in vals)


def test_field_join_renames_colliding_right_column(addresses_csv: pathlib.Path) -> None:
    left = _plain(addresses_csv)
    # Right table also has a STATE column (a count per state, say).
    right = _right(
        left,
        "SELECT * FROM (VALUES ('MN', 10)) t(STATE, CNT)",
        (FieldDef("STATE", FieldType.VARCHAR), FieldDef("CNT", FieldType.INTEGER)),
    )
    node = FieldJoin({"left_field": "STATE", "right_field": "STATE"})
    out = node.run({"left": left, "right": right})["out"]
    cols = out.schema.field_names()
    assert "right_STATE" in cols  # collision avoided, nothing dropped
    assert "STATE" in cols  # the left original kept
    assert out.count() == 10


def test_field_join_left_keeps_unmatched_rows() -> None:
    base = _table(
        "SELECT * FROM (VALUES ('MN')) t(STATE)",
        (FieldDef("STATE", FieldType.VARCHAR),),
    )
    left = _table(
        "SELECT * FROM (VALUES ('MN'), ('WI'), ('IA')) t(STATE)",
        (FieldDef("STATE", FieldType.VARCHAR),),
        con=base.connection,
    )
    right = _table(
        "SELECT * FROM (VALUES ('MN', 'Minnesota')) t(STATE, STATE_NAME)",
        (FieldDef("STATE", FieldType.VARCHAR), FieldDef("STATE_NAME", FieldType.VARCHAR)),
        con=base.connection,
    )
    inner = FieldJoin({"left_field": "STATE", "right_field": "STATE"})
    assert inner.run({"left": left, "right": right})["out"].count() == 1

    left_out = FieldJoin({"left_field": "STATE", "right_field": "STATE", "how": "left"})
    kept = left_out.run({"left": left, "right": right})["out"]
    assert kept.count() == 3  # all left rows kept
    vals = kept.relation.project("STATE_NAME").fetchall()
    assert sum(1 for v in vals if v[0] is None) == 2


def test_field_join_unknown_left_field_is_a_hinted_error(addresses_csv: pathlib.Path) -> None:
    left = _plain(addresses_csv)
    right = _right(
        left,
        "SELECT * FROM (VALUES ('MN')) t(STATE)",
        (FieldDef("STATE", FieldType.VARCHAR),),
    )
    node = FieldJoin({"left_field": "STATEE", "right_field": "STATE"})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"left": left.schema, "right": right.schema})
    assert excinfo.value.hint and "STATE" in (excinfo.value.hint or "")


def test_field_join_unknown_right_field_is_a_hinted_error(addresses_csv: pathlib.Path) -> None:
    left = _plain(addresses_csv)
    right = _right(
        left,
        "SELECT * FROM (VALUES ('MN')) t(STATE)",
        (FieldDef("STATE", FieldType.VARCHAR),),
    )
    node = FieldJoin({"left_field": "STATE", "right_field": "STATEE"})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"left": left.schema, "right": right.schema})
    assert excinfo.value.hint and "STATE" in (excinfo.value.hint or "")


# -- missing-port contract (shared by every join) ------------------------- #


def test_join_without_a_right_port_is_refused(addresses_csv: pathlib.Path) -> None:
    left = _plain(addresses_csv)
    node = FieldJoin({"left_field": "STATE", "right_field": "STATE"})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"left": left.schema})
    assert excinfo.value.hint and "right" in (excinfo.value.hint or "").lower()


def test_join_without_a_left_port_is_refused(addresses_csv: pathlib.Path) -> None:
    left = _plain(addresses_csv)
    node = FieldJoin({"left_field": "STATE", "right_field": "STATE"})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"right": left.schema})
    assert excinfo.value.hint and "left" in (excinfo.value.hint or "").lower()


# -- join.spatial --------------------------------------------------------- #


def test_spatial_join_within_attaches_parcel_to_point(addresses_csv: pathlib.Path) -> None:
    pts = _points(addresses_csv)
    parcels = _polygons(pts, [METRO_BOX, "POLYGON((10 10, 11 10, 11 11, 10 11, 10 10))"])
    node = SpatialJoin({"predicate": "within"})
    out = node.run({"left": pts, "right": parcels})["out"]
    # Left geometry (points) is kept; the result is still a point layer.
    assert out.geometry_field == pts.geometry_field
    assert out.crs is not None and out.crs.to_epsg() == 4326
    kinds = {w.split("(", 1)[0].strip().upper() for w in _wkt(out)}
    assert kinds == {"POINT"}


def test_spatial_join_intersects_matches_overlapping(addresses_csv: pathlib.Path) -> None:
    pts = _points(addresses_csv)
    parcels = _polygons(pts, [METRO_BOX])
    node = SpatialJoin({"predicate": "intersects"})
    out = node.run({"left": pts, "right": parcels})["out"]
    # Every non-null address point is within the metro box; the one with no
    # coordinates (row 9) is NULL and does not match.
    assert out.count() >= 1


def test_spatial_join_left_geometry_is_preserved(addresses_csv: pathlib.Path) -> None:
    pts = _points(addresses_csv)
    parcels = _polygons(pts, [METRO_BOX])
    node = SpatialJoin({"predicate": "intersects"})
    out = node.run({"left": pts, "right": parcels})["out"]
    assert out.geometry_field == "geometry"
    # The right geometry column is dropped, never double-counted.
    assert out.schema.field_names().count("geometry") == 1


def test_spatial_join_requires_geometry_on_left(addresses_csv: pathlib.Path) -> None:
    left = _plain(addresses_csv)  # no geometry
    right = _polygons(left, [METRO_BOX])
    node = SpatialJoin({"predicate": "within"})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"left": left.schema, "right": right.schema})
    hint = (excinfo.value.hint or "").lower()
    assert "left" in hint or "geometry" in hint


def test_spatial_join_requires_geometry_on_right(addresses_csv: pathlib.Path) -> None:
    left = _points(addresses_csv)
    right = _right(
        left,
        "SELECT * FROM (VALUES ('MN')) t(STATE)",
        (FieldDef("STATE", FieldType.VARCHAR),),
    )
    node = SpatialJoin({"predicate": "within"})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"left": left.schema, "right": right.schema})
    hint = (excinfo.value.hint or "").lower()
    assert "right" in hint or "geometry" in hint


def test_spatial_join_bad_predicate_is_a_hinted_error(addresses_csv: pathlib.Path) -> None:
    left = _points(addresses_csv)
    right = _polygons(left, [METRO_BOX])
    # Bypass jsonschema's enum guard by constructing params directly, so the
    # node's own _predicate() hint is what we verify.
    node = SpatialJoin.__new__(SpatialJoin)
    node.params = {"predicate": "teleports"}
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"left": left.schema, "right": right.schema})
    assert excinfo.value.hint and "intersects" in (excinfo.value.hint or "")


def test_spatial_join_drops_right_geometry_not_left(addresses_csv: pathlib.Path) -> None:
    # A spatial join keeps the LEFT geometry and adds the right's *attributes*
    # (here: none, since the parcel table has only geometry). The result is a
    # point layer with the left's columns intact.
    pts = _points(addresses_csv)
    parcels = _polygons(pts, [METRO_BOX])
    node = SpatialJoin({"predicate": "intersects"})
    out = node.run({"left": pts, "right": parcels})["out"]
    assert out.schema.field_names() == pts.schema.field_names()


def _wkt(table: FeatureTable, geom: str = "geometry") -> list[str]:
    import uuid

    alias = f"_j_{uuid.uuid4().hex[:8]}"
    table.connection.register(alias, table.relation)
    rows = table.connection.sql(
        f'SELECT ST_AsText("{geom}") FROM {alias} WHERE "{geom}" IS NOT NULL'
    ).fetchall()
    return [str(r[0]) for r in rows]


# -- end-to-end through the executor -------------------------------------- #


def test_field_join_runs_in_a_workflow(addresses_csv: pathlib.Path, tmp_path: pathlib.Path) -> None:
    # Two readers feeding a field join, wired by named ports through the
    # executor - the path the UI and the headless API both take.
    lookup = tmp_path / "lookup.csv"
    lookup.write_text("STATE,STATE_NAME\nMN,Minnesota\n", encoding="utf-8")

    graph = {
        "nodes": [
            {"id": "addr", "type": "read.csv", "params": {"path": str(addresses_csv)}},
            {"id": "ref", "type": "read.csv", "params": {"path": str(lookup)}},
            {
                "id": "join",
                "type": "join.field",
                "params": {"left_field": "STATE", "right_field": "STATE", "how": "left"},
            },
        ],
        "edges": [
            {"from": "addr", "to": "join", "from_port": "out", "to_port": "left"},
            {"from": "ref", "to": "join", "from_port": "out", "to_port": "right"},
        ],
    }
    result = run_workflow(load_workflow(graph))
    out = result.tables[("join", "out")]
    # A left join keeps all 10 address rows; the STATE_NAME rides along.
    assert out.count() == 10
    assert "STATE_NAME" in out.schema.field_names()
