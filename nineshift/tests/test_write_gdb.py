"""Tests for the ``write.gdb`` node (FileGDB via DuckDB/GDAL OpenFileGDB)."""

from __future__ import annotations

import pathlib

import duckdb
import pytest

from nineshift.backends import DuckDBBackend
from nineshift.engine.model import FeatureTable, load_spatial
from nineshift.engine.nodes.read_csv import ReadCsv
from nineshift.engine.nodes.write_gdb import WriteFileGeodatabase
from nineshift.engine.peek_cache import clear_peek_cache
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def _spatial_source(addresses_csv: pathlib.Path) -> FeatureTable:
    node = ReadCsv(
        {
            "path": str(addresses_csv),
            "x_field": "LONGITUDE",
            "y_field": "LATITUDE",
            "source_crs": 4326,
        }
    )
    return node.run({})["out"]


def _read_gdb(path: pathlib.Path, layer: str | None = None) -> duckdb.DuckDBPyRelation:
    con = duckdb.connect()
    load_spatial(con)
    posix = path.as_posix()
    if layer is None:
        return con.sql(f"SELECT * FROM ST_Read('{posix}')")
    return con.sql(f"SELECT * FROM ST_Read('{posix}', layer='{layer}')")


def test_write_gdb_round_trips_points(addresses_csv: pathlib.Path, tmp_path: pathlib.Path) -> None:
    src = _spatial_source(addresses_csv)
    out_path = tmp_path / "addresses.gdb"
    WriteFileGeodatabase({"path": str(out_path)}).run({"in": src})
    assert out_path.is_dir()
    rel = _read_gdb(out_path)
    assert rel.aggregate("count(*)").fetchall()[0][0] == 10
    assert "HOUSE_NUM" in rel.columns


def test_write_gdb_replaces_existing_gdb(
    addresses_csv: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    src = _spatial_source(addresses_csv)
    out_path = tmp_path / "again.gdb"
    node = WriteFileGeodatabase({"path": str(out_path)})
    node.run({"in": src})
    node.run({"in": src})  # second run replaces instead of failing
    rel = _read_gdb(out_path)
    assert rel.aggregate("count(*)").fetchall()[0][0] == 10


def test_write_gdb_named_layer(addresses_csv: pathlib.Path, tmp_path: pathlib.Path) -> None:
    src = _spatial_source(addresses_csv)
    out_path = tmp_path / "ng911.gdb"
    node = WriteFileGeodatabase(
        {"path": str(out_path), "layer_name": "SiteStructureAddressPoint"}
    )
    node.run({"in": src})
    rel = _read_gdb(out_path, layer="SiteStructureAddressPoint")
    assert rel.aggregate("count(*)").fetchall()[0][0] == 10


def test_write_gdb_polygon_layer(tmp_path: pathlib.Path) -> None:
    backend = DuckDBBackend.create()
    rel = backend.sql(
        "SELECT 1 AS id, ST_GeomFromText('POLYGON ((0 0, 1 0, 1 1, 0 1, 0 0))') AS geom"
    )
    src = FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema(
            fields=(
                FieldDef("id", FieldType.INTEGER),
                FieldDef("geom", FieldType.GEOMETRY),
            ),
            geometry_field="geom",
            crs=None,
        ),
        backend=backend,
    )
    out_path = tmp_path / "polys.gdb"
    WriteFileGeodatabase(
        {"path": str(out_path), "layer_name": "PsapPolygon"}
    ).run({"in": src})
    read_back = _read_gdb(out_path, layer="PsapPolygon")
    assert read_back.aggregate("count(*)").fetchall()[0][0] == 1


def test_write_gdb_promotes_single_and_multi_lines(tmp_path: pathlib.Path) -> None:
    backend = DuckDBBackend.create()
    rel = backend.sql(
        "SELECT * FROM (VALUES "
        "(ST_GeomFromText('LINESTRING (0 0, 1 1)'), 'single'), "
        "(ST_GeomFromText('MULTILINESTRING ((0 0, 1 1), (2 2, 3 3))'), 'multi')"
        ") AS t(geom, name)"
    )
    src = FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema(
            fields=(
                FieldDef("geom", FieldType.GEOMETRY),
                FieldDef("name", FieldType.VARCHAR),
            ),
            geometry_field="geom",
            crs=None,
        ),
        backend=backend,
    )
    out_path = tmp_path / "roads.gdb"
    WriteFileGeodatabase(
        {"path": str(out_path), "layer_name": "RoadCenterLine"}
    ).run({"in": src})
    read_back = _read_gdb(out_path, layer="RoadCenterLine")
    assert read_back.aggregate("count(*)").fetchall()[0][0] == 2


def test_write_gdb_declares_multi_for_line_layer(tmp_path: pathlib.Path) -> None:
    backend = DuckDBBackend.create()
    rel = backend.sql(
        "SELECT * FROM (VALUES "
        "(ST_GeomFromText('LINESTRING (0 0, 1 1)'), 'a')"
        ") AS t(geom, name)"
    )
    src = FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema(
            fields=(
                FieldDef("geom", FieldType.GEOMETRY),
                FieldDef("name", FieldType.VARCHAR),
            ),
            geometry_field="geom",
            crs=None,
        ),
        backend=backend,
    )
    out_path = tmp_path / "roads.gdb"
    WriteFileGeodatabase(
        {"path": str(out_path), "layer_name": "RoadCenterLine"}
    ).run({"in": src})
    con = duckdb.connect()
    load_spatial(con)
    posix = out_path.as_posix()
    wkts = [
        str(r[0])
        for r in con.sql(
            f"SELECT ST_AsText(SHAPE) FROM ST_Read('{posix}', layer='RoadCenterLine')"
        ).fetchall()
    ]
    # Template FCs are MultiLineString; singles promote on write.
    assert wkts == ["MULTILINESTRING ((0 0, 1 1))"]


def test_write_gpkg_declares_template_geometry_types(tmp_path: pathlib.Path) -> None:
    import sqlite3

    from nineshift.engine.nodes.write_geopackage import WriteGeopackage

    backend = DuckDBBackend.create()
    rel = backend.sql(
        "SELECT * FROM (VALUES "
        "(ST_GeomFromText('LINESTRING (0 0, 1 1)'), 'a')"
        ") AS t(geom, name)"
    )
    src = FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema(
            fields=(
                FieldDef("geom", FieldType.GEOMETRY),
                FieldDef("name", FieldType.VARCHAR),
            ),
            geometry_field="geom",
            crs=None,
        ),
        backend=backend,
    )
    out_path = tmp_path / "roads.gpkg"
    WriteGeopackage(
        {"path": str(out_path), "layer_name": "RoadCenterLine"}
    ).run({"in": src})
    con = sqlite3.connect(str(out_path))
    declared = con.execute(
        "SELECT geometry_type_name FROM gpkg_geometry_columns"
    ).fetchall()
    con.close()
    assert declared == [("MULTILINESTRING",)]


def test_write_gdb_mixed_geometry_is_refused(tmp_path: pathlib.Path) -> None:
    backend = DuckDBBackend.create()
    rel = backend.sql(
        "SELECT * FROM (VALUES "
        "(ST_GeomFromText('POINT (0 0)')), "
        "(ST_GeomFromText('POLYGON ((0 0, 1 0, 1 1, 0 0))'))"
        ") AS t(geom)"
    )
    src = FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema(
            fields=(FieldDef("geom", FieldType.GEOMETRY),),
            geometry_field="geom",
            crs=None,
        ),
        backend=backend,
    )
    node = WriteFileGeodatabase({"path": str(tmp_path / "mixed.gdb")})
    with pytest.raises(SchemaError) as exc:
        node.run({"in": src})
    assert "Mixed geometry" in str(exc.value)
