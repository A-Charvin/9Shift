"""Tests for the write.geopackage node."""

from __future__ import annotations

import pathlib
import sqlite3

import duckdb
import pytest

from nineshift.engine.model import FeatureTable, load_spatial
from nineshift.engine.nodes.read_csv import ReadCsv
from nineshift.engine.nodes.write_geopackage import WriteGeopackage
from nineshift.engine.peek_cache import clear_peek_cache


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


def test_write_creates_valid_gpkg(addresses_csv: pathlib.Path, tmp_path: pathlib.Path) -> None:
    src = _spatial_source(addresses_csv)
    out_path = tmp_path / "out.gpkg"
    node = WriteGeopackage({"path": str(out_path)})
    node.run({"in": src})
    assert out_path.exists()

    con = duckdb.connect()
    load_spatial(con)
    rel = con.sql(f"SELECT * FROM ST_Read('{out_path.as_posix()}')")
    assert rel.aggregate("count(*)").fetchall()[0][0] == 10


def test_write_reprojects_to_target_crs(
    addresses_csv: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    src = _spatial_source(addresses_csv)
    out_path = tmp_path / "out_utm.gpkg"
    node = WriteGeopackage({"path": str(out_path), "target_crs": 26915})
    node.run({"in": src})

    # Inspect the GPKG's registered SRS (it is a SQLite DB).
    conn = sqlite3.connect(str(out_path))
    srs = conn.execute(
        "SELECT organization_coordsys_id FROM gpkg_geometry_columns gc "
        "JOIN gpkg_spatial_ref_sys srs ON gc.srs_id = srs.srs_id"
    ).fetchall()
    conn.close()
    assert srs and srs[0][0] == 26915


def test_infer_schema_warns_on_reproject(addresses_csv: pathlib.Path) -> None:
    src = _spatial_source(addresses_csv)
    node = WriteGeopackage({"path": "x.gpkg", "target_crs": 26915})
    out_schema = node.infer_schema({"in": src.schema})["out"]
    warnings = out_schema.provenance.get("warnings", [])
    assert any("Reprojecting" in w for w in warnings)
    # Output schema CRS reflects the target.
    assert out_schema.crs is not None and out_schema.crs.to_epsg() == 26915
