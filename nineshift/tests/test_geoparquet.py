"""Tests for the GeoParquet reader/writer and the shared vector peek layer.

GeoParquet is the one format with a real, silent failure mode: DuckDB's parquet
writer emits ``geo`` metadata **without** a ``crs`` member, so a UTM layer read
back is labelled ``OGC:CRS84`` (WGS 84) while still holding metres. Nothing
errors - the numbers are just wrong. These tests pin the fix.
"""

from __future__ import annotations

import json
import pathlib

import pyarrow.parquet as pq
import pytest

from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes import ReadCsv, ReadGeoparquet, WriteGeoparquet
from nineshift.engine.peek_cache import clear_peek_cache, list_layers, peek_vector
from nineshift.engine.schema import SchemaError


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def _spatial_source(addresses_csv: pathlib.Path) -> FeatureTable:
    return ReadCsv(
        {
            "path": str(addresses_csv),
            "x_field": "LONGITUDE",
            "y_field": "LATITUDE",
            "source_crs": 4326,
        }
    ).run({})["out"]


# -- GeoParquet CRS -------------------------------------------------------- #


def test_geoparquet_round_trip_keeps_crs(
    addresses_csv: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    src = _spatial_source(addresses_csv)
    out = tmp_path / "out.parquet"
    WriteGeoparquet({"path": str(out)}).run({"in": src})

    back = ReadGeoparquet({"path": str(out)}).run({})["out"]
    assert back.crs is not None and back.crs.to_epsg() == 4326
    assert back.geometry_field == "geometry"
    assert back.count() == 10


def test_geoparquet_writes_a_crs_member_into_geo_metadata(
    addresses_csv: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """The whole point of the writer: ``geo`` must carry a PROJJSON ``crs``."""
    src = _spatial_source(addresses_csv)
    out = tmp_path / "out.parquet"
    WriteGeoparquet({"path": str(out)}).run({"in": src})

    metadata = pq.read_table(out).schema.metadata or {}
    geo_raw = metadata.get(b"geo") or metadata.get("geo")
    assert geo_raw, "the parquet file has no 'geo' metadata"
    geo = json.loads(geo_raw)
    spec = geo["columns"]["geometry"]
    assert "crs" in spec, "geo metadata omitted the crs member (the silent mislabel)"
    assert spec["crs"]["id"]["code"] == 4326


def test_geoparquet_target_crs_survives_the_round_trip(
    addresses_csv: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    src = _spatial_source(addresses_csv)
    out = tmp_path / "utm.parquet"
    WriteGeoparquet({"path": str(out), "target_crs": 26915}).run({"in": src})

    back = ReadGeoparquet({"path": str(out)}).run({})["out"]
    assert back.crs is not None and back.crs.to_epsg() == 26915


# -- layer handling -------------------------------------------------------- #


def test_list_layers_reports_a_geopackage_layer(
    addresses_csv: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    from nineshift.engine.nodes import WriteGeopackage

    src = _spatial_source(addresses_csv)
    out = tmp_path / "layers.gpkg"
    WriteGeopackage({"path": str(out)}).run({"in": src})

    layers = list_layers(str(out))
    assert layers, "a written GeoPackage must report at least one layer"


def test_peek_vector_finds_the_geometry_by_type_not_name(
    addresses_csv: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """``ST_Read`` renames geometry to ``geom``; the peek must still find it."""
    from nineshift.engine.nodes import WriteGeojson

    src = _spatial_source(addresses_csv)
    out = tmp_path / "peek.geojson"
    WriteGeojson({"path": str(out)}).run({"in": src})

    peek = peek_vector(str(out))
    assert peek.geometry_field == "geom"
    assert peek.crs is not None and peek.crs.to_epsg() == 4326


def test_peek_vector_rejects_an_unknown_layer(
    addresses_csv: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    from nineshift.engine.nodes import WriteGeopackage

    src = _spatial_source(addresses_csv)
    out = tmp_path / "layers2.gpkg"
    WriteGeopackage({"path": str(out), "layer_name": "addresses"}).run({"in": src})

    with pytest.raises(ValueError, match="No layer named"):
        peek_vector(str(out), layer="does_not_exist")


def test_reader_turns_a_missing_file_into_a_schema_error(tmp_path: pathlib.Path) -> None:
    from nineshift.engine.nodes import ReadGeopackage, ReadShapefile

    for cls in (ReadGeopackage, ReadShapefile):
        with pytest.raises(SchemaError) as excinfo:
            cls({"path": str(tmp_path / "nope.gpkg")}).infer_schema({})
        assert excinfo.value.hint


# -- fid column ------------------------------------------------------------ #


def test_readers_drop_gdal_synthetic_fid_columns(
    addresses_csv: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """``fid`` / ``OGC_FID`` are row ids, not data - and they break re-writing."""
    from nineshift.engine.nodes import ReadGeojson, WriteGeojson, WriteGeopackage

    src = _spatial_source(addresses_csv)

    gj = tmp_path / "a.geojson"
    WriteGeojson({"path": str(gj)}).run({"in": src})
    back = ReadGeojson({"path": str(gj)}).run({})["out"]
    assert "OGC_FID" not in [f.name for f in back.schema.fields]

    # And it can be written onward to a format with its own FID.
    gpkg = tmp_path / "b.gpkg"
    WriteGeopackage({"path": str(gpkg)}).run({"in": back})
    assert gpkg.exists()
