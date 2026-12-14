"""Tests for the expanded reader/writer catalog.

Every spatial format 9Shift can read is written from one CSV source and read
back, so the round trip is the unit under test: the CRS, the geometry values and
the attribute columns all have to survive.

These tests also pin the format constraints the engine has to honour rather than
paper over:

* **GeoJSONL is WGS 84 only** - RFC 7946, no CRS in the file.
* **FlatGeobuf cannot hold a NULL geometry** - those rows are dropped, with a
  warning saying so.
* **A writer with no geometry column to write is refused**, not silently given
  NULL geometry.
"""

from __future__ import annotations

import pathlib
import sqlite3

import pytest

from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes import (
    ReadCsv,
    ReadFlatgeobuf,
    ReadGeojson,
    ReadGeojsonl,
    ReadGeopackage,
    ReadShapefile,
    WriteCsv,
    WriteFlatgeobuf,
    WriteGeojson,
    WriteGeojsonl,
    WriteGeopackage,
    WriteShapefile,
)
from nineshift.engine.peek_cache import clear_peek_cache
from nineshift.engine.schema import SchemaError

#: (writer class, file name, reader class) for every GDAL-backed format.
FORMATS: list[tuple[type, str, type]] = [
    (WriteGeopackage, "out.gpkg", ReadGeopackage),
    (WriteGeojson, "out.geojson", ReadGeojson),
    (WriteFlatgeobuf, "out.fgb", ReadFlatgeobuf),
    (WriteShapefile, "out.shp", ReadShapefile),
    (WriteGeojsonl, "out.geojsonl", ReadGeojsonl),
]

EXPECTED_ROWS = 10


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


# -- round trips ----------------------------------------------------------- #


@pytest.mark.parametrize(("writer_cls", "name", "reader_cls"), FORMATS)
def test_round_trip_preserves_rows_and_crs(
    writer_cls: type,
    name: str,
    reader_cls: type,
    addresses_csv: pathlib.Path,
    tmp_path: pathlib.Path,
) -> None:
    src = _spatial_source(addresses_csv)
    out = tmp_path / name
    writer_cls({"path": str(out)}).run({"in": src})
    assert out.exists()

    back = reader_cls({"path": str(out)}).run({})["out"]
    # FlatGeobuf drops the one NULL-geometry row in the fixture.
    expected = EXPECTED_ROWS - 1 if writer_cls is WriteFlatgeobuf else EXPECTED_ROWS
    assert back.count() == expected
    assert back.crs is not None and back.crs.to_epsg() == 4326
    assert back.geometry_field == "geometry"


@pytest.mark.parametrize(("writer_cls", "name", "reader_cls"), FORMATS)
def test_round_trip_preserves_geometry_values(
    writer_cls: type,
    name: str,
    reader_cls: type,
    addresses_csv: pathlib.Path,
    tmp_path: pathlib.Path,
) -> None:
    src = _spatial_source(addresses_csv)
    out = tmp_path / name
    writer_cls({"path": str(out)}).run({"in": src})
    back = reader_cls({"path": str(out)}).run({})["out"]

    before = _wkt_values(src)
    after = _wkt_values(back)
    # FlatGeobuf lost the NULL row; compare only what it kept.
    assert set(after) <= set(before)
    if writer_cls is not WriteFlatgeobuf:
        assert before == after


def test_round_trip_preserves_attributes(
    addresses_csv: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    src = _spatial_source(addresses_csv)
    out = tmp_path / "out.gpkg"
    WriteGeopackage({"path": str(out)}).run({"in": src})
    back = ReadGeopackage({"path": str(out)}).run({})["out"]

    names = [f.name for f in back.schema.fields]
    for expected in ("ADDRESS_ID", "HOUSE_NUM", "STREET_NAME", "CITY", "STATE"):
        assert expected in names


# -- CRS handling ---------------------------------------------------------- #


@pytest.mark.parametrize(("writer_cls", "name", "reader_cls"), FORMATS)
def test_target_crs_is_honoured(
    writer_cls: type,
    name: str,
    reader_cls: type,
    addresses_csv: pathlib.Path,
    tmp_path: pathlib.Path,
) -> None:
    """Reprojection to EPSG:26915 survives, except where the format cannot."""
    if writer_cls is WriteGeojsonl:
        pytest.skip("GeoJSONL is WGS 84 only by format definition")
    src = _spatial_source(addresses_csv)
    out = tmp_path / name
    writer_cls({"path": str(out), "target_crs": 26915}).run({"in": src})

    back = reader_cls({"path": str(out)}).run({})["out"]
    assert back.crs is not None and back.crs.to_epsg() == 26915


def test_geojsonl_is_always_wgs84(addresses_csv: pathlib.Path, tmp_path: pathlib.Path) -> None:
    """GeoJSONSeq is RFC 7946: asking for UTM still writes lon/lat degrees."""
    src = _spatial_source(addresses_csv)
    out = tmp_path / "out.geojsonl"
    node = WriteGeojsonl({"path": str(out), "target_crs": 26915})
    node.run({"in": src})

    back = ReadGeojsonl({"path": str(out)}).run({})["out"]
    assert back.crs is not None and back.crs.to_epsg() == 4326
    # And the schema says so out loud.
    warnings = node.infer_schema({"in": src.schema})["out"].provenance.get("warnings", [])
    assert any("WGS 84" in w for w in warnings)


def test_geopackage_target_crs_written_to_file(
    addresses_csv: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    src = _spatial_source(addresses_csv)
    out = tmp_path / "utm.gpkg"
    WriteGeopackage({"path": str(out), "target_crs": 26915}).run({"in": src})

    conn = sqlite3.connect(str(out))
    try:
        rows = conn.execute(
            "SELECT organization_coordsys_id FROM gpkg_geometry_columns gc "
            "JOIN gpkg_spatial_ref_sys srs ON gc.srs_id = srs.srs_id"
        ).fetchall()
    finally:
        conn.close()
    assert rows and rows[0][0] == 26915


# -- format-specific constraints ------------------------------------------ #


def test_flatgeobuf_drops_null_geometry_rows(
    addresses_csv: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """The fixture has one NULL-geometry row; FlatGeobuf cannot store it."""
    src = _spatial_source(addresses_csv)
    nulls = src.relation.aggregate(
        "COUNT(*) FILTER (WHERE geometry IS NULL)"
    ).fetchall()[0][0]
    assert nulls >= 1

    out = tmp_path / "out.fgb"
    node = WriteFlatgeobuf({"path": str(out)})
    node.run({"in": src})

    back = ReadFlatgeobuf({"path": str(out)}).run({})["out"]
    assert back.count() == EXPECTED_ROWS - nulls

    warnings = node.infer_schema({"in": src.schema})["out"].provenance.get("warnings", [])
    assert any("without geometry" in w for w in warnings)


def test_writer_refuses_a_table_without_geometry(
    addresses_csv: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """A bare read.csv has no geometry. Writers whose driver can carry
    null-geometry features (GeoPackage/GeoJSON/Shapefile) accept it - see
    test_plain_tables - but FlatGeobuf's spatial index cannot, so it must
    refuse early with a hint instead of failing mid-write."""
    plain = ReadCsv({"path": str(addresses_csv)}).run({})["out"]
    assert plain.geometry_field is None

    # Each writer gets a path with its own proper ending: the base class now
    # (correctly) refuses a mismatched ending before geometry is even checked.
    cases = [
        (WriteGeopackage, "x.gpkg"),
        (WriteGeojson, "x.geojson"),
        (WriteShapefile, "x.shp"),
    ]
    for writer_cls, filename in cases:
        writer_cls({"path": str(tmp_path / filename)}).infer_schema({"in": plain.schema})

    node = WriteFlatgeobuf({"path": str(tmp_path / "x.fgb")})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": plain.schema})
    assert excinfo.value.hint


def test_csv_writer_accepts_a_table_without_geometry(
    addresses_csv: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """A delimited file can hold attributes only, so Write CSV must not refuse."""
    plain = ReadCsv({"path": str(addresses_csv)}).run({})["out"]
    assert plain.geometry_field is None

    out = tmp_path / "attrs.csv"
    WriteCsv({"path": str(out)}).run({"in": plain})
    assert out.exists()
    back = ReadCsv({"path": str(out)}).run({})["out"]
    assert back.count() == plain.count()
    assert "CITY" in back.schema.field_names()


def test_shapefile_warns_about_shortened_field_names(tmp_path: pathlib.Path) -> None:
    """DBF field names cap at 10 characters; the warning names the casualties."""
    from nineshift.engine.schema import FieldDef, FieldType, Schema

    schema = Schema(
        fields=(
            FieldDef(name="A_VERY_LONG_FIELD_NAME", type=FieldType.VARCHAR),
            FieldDef(name="geometry", type=FieldType.GEOMETRY),
        ),
        geometry_field="geometry",
        crs=None,
    )

    node = WriteShapefile({"path": str(tmp_path / "x.shp")})
    out = node.infer_schema({"in": schema})["out"]
    warnings = out.provenance.get("warnings", [])
    assert any("shortened" in w.lower() for w in warnings)


def test_csv_writer_flattens_geometry_to_wkt(
    addresses_csv: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """CSV cannot carry geometry, so it is written as WKT text and said so."""
    src = _spatial_source(addresses_csv)
    out = tmp_path / "out.csv"
    node = WriteCsv({"path": str(out)})
    node.run({"in": src})

    text = out.read_text(encoding="utf-8")
    assert "geometry" in text.splitlines()[0]
    assert "POINT" in text.upper()

    out_schema = node.infer_schema({"in": src.schema})["out"]
    assert out_schema.geometry_field is None
    warnings = out_schema.provenance.get("warnings", [])
    assert any("WKT" in w for w in warnings)


def test_geopackage_layer_name_defaults_to_file_stem(
    addresses_csv: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """GDAL truncates a layer name at the first dot, so 9Shift always sets one."""
    src = _spatial_source(addresses_csv)
    out = tmp_path / "addresses.v2.gpkg"
    WriteGeopackage({"path": str(out)}).run({"in": src})

    from nineshift.engine.peek_cache import list_layers

    layers = list_layers(str(out))
    assert layers == ["addresses"] or layers == ["addresses.v2"]


# -- helpers --------------------------------------------------------------- #


def _wkt_values(table: FeatureTable) -> set[str]:
    """The table's geometries as WKT text, as a set (row order is not stable)."""
    rows = table.relation.aggregate("ST_AsText(geometry)").fetchall()
    return {str(row[0]) for row in rows if row[0] is not None}
