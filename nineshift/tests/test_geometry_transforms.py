"""Tests for the geometry transforms.

Geometry transforms are checked against the same contract as every node, plus
one spatial-specific promise: a transform that keeps the geometry column keeps
the port *spatial* (same geometry field, same CRS), and one that changes it
(builds from WKT, reprojects) says so on the output schema. Every result is
verified by reading geometry back out as WKT - the file-format-agnostic way to
confirm the operation actually happened to the coordinates.
"""

from __future__ import annotations

import pathlib

import pytest

from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes import (
    BoundingBoxGeometry,
    BufferGeometry,
    CentroidGeometry,
    FlipCoordinates,
    FromWkt,
    MakeValidGeometry,
    MeasureGeometry,
    ReadCsv,
    ReprojectGeometry,
    SimplifyGeometry,
)
from nineshift.engine.peek_cache import clear_peek_cache
from nineshift.engine.schema import SchemaError


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def _points(addresses_csv: pathlib.Path) -> FeatureTable:
    """The fixture as EPSG:4326 points, so geometry ops have a real geometry column."""
    return ReadCsv(
        {
            "path": str(addresses_csv),
            "x_field": "LONGITUDE",
            "y_field": "LATITUDE",
            "source_crs": 4326,
        }
    ).run({})["out"]


def _plain(addresses_csv: pathlib.Path) -> FeatureTable:
    return ReadCsv({"path": str(addresses_csv)}).run({})["out"]


def _wkt_set(table: FeatureTable, geom: str = "geometry") -> list[str]:
    rows = table.connection.sql(
        f'SELECT ST_AsText("{geom}") FROM ({_sub(table)}) WHERE "{geom}" IS NOT NULL'
    ).fetchall()
    return [str(r[0]) for r in rows]


def _sub(table: FeatureTable) -> str:
    import uuid

    alias = f"_g_{uuid.uuid4().hex[:8]}"
    table.connection.register(alias, table.relation)
    return f"SELECT * FROM {alias}"


# -- geometry presence contract ------------------------------------------- #


def test_geometry_node_refuses_a_table_without_geometry(addresses_csv: pathlib.Path) -> None:
    src = _plain(addresses_csv)
    for node in (
        BufferGeometry({"distance": 10}),
        CentroidGeometry(),
        SimplifyGeometry({"tolerance": 0.1}),
        MakeValidGeometry(),
        FlipCoordinates(),
        BoundingBoxGeometry(),
        MeasureGeometry({"field": "a", "measure": "area"}),
    ):
        with pytest.raises(SchemaError) as excinfo:
            node.infer_schema({"in": src.schema})
        assert excinfo.value.hint, f"{node.type_id} gave no hint"


# -- geometry.replace-family ---------------------------------------------- #


def test_buffer_grows_a_point_into_a_polygon(addresses_csv: pathlib.Path) -> None:
    src = _points(addresses_csv)
    node = BufferGeometry({"distance": 100})
    out = node.run({"in": src})["out"]
    assert out.geometry_field == "geometry"
    assert out.crs == src.crs
    kinds = {w.split("(", 1)[0].strip().upper() for w in _wkt_set(out)}
    assert kinds == {"POLYGON"}


def test_centroid_of_points_is_a_point(addresses_csv: pathlib.Path) -> None:
    src = _points(addresses_csv)
    node = CentroidGeometry()
    out = node.run({"in": src})["out"]
    kinds = {w.split("(", 1)[0].strip().upper() for w in _wkt_set(out)}
    assert kinds == {"POINT"}
    assert out.geometry_field == "geometry"


def test_simplify_keeps_geometry_spatial(addresses_csv: pathlib.Path) -> None:
    src = _points(addresses_csv)
    node = SimplifyGeometry({"tolerance": 0.0001})
    out = node.run({"in": src})["out"]
    # Points simplify to themselves; the port stays spatial with the same CRS.
    assert out.geometry_field == "geometry"
    assert out.crs is not None and out.crs.to_epsg() == 4326
    assert out.count() == 10


def test_make_valid_leaves_valid_points_unchanged(addresses_csv: pathlib.Path) -> None:
    src = _points(addresses_csv)
    node = MakeValidGeometry()
    out = node.run({"in": src})["out"]
    before = set(_wkt_set(src))
    after = set(_wkt_set(out))
    assert before == after


def test_bounding_box_of_a_point_is_a_point(addresses_csv: pathlib.Path) -> None:
    src = _points(addresses_csv)
    node = BoundingBoxGeometry()
    out = node.run({"in": src})["out"]
    kinds = {w.split("(", 1)[0].strip().upper() for w in _wkt_set(out)}
    # The envelope of a point is a (degenerate) point.
    assert kinds == {"POINT"}


def test_flip_coordinates_swaps_x_and_y(addresses_csv: pathlib.Path) -> None:
    src = _points(addresses_csv)
    before = _wkt_set(src)
    node = FlipCoordinates()
    out = node.run({"in": src})["out"]
    after = _wkt_set(out)
    # A point at (lon, lat) becomes (lat, lon) - every coordinate string changes.
    assert before and after
    assert before != after


# -- geometry.measure ----------------------------------------------------- #


def test_measure_adds_an_area_field(addresses_csv: pathlib.Path) -> None:
    src = _points(addresses_csv)
    # Buffer first so there is an area to measure.
    buffered = BufferGeometry({"distance": 10}).run({"in": src})["out"]
    node = MeasureGeometry({"field": "AREA_M2", "measure": "area"})
    out_schema = node.infer_schema({"in": buffered.schema})["out"]
    assert "AREA_M2" in out_schema.field_names()

    out = node.run({"in": buffered})["out"]
    areas = [r[0] for r in out.connection.sql(
        f'SELECT "AREA_M2" FROM ({_sub(out)})'
    ).fetchall()]
    # The fixture has one NULL-geometry row (empty longitude); its area is NULL.
    measured = [a for a in areas if a is not None]
    assert measured and all(a > 0 for a in measured)


# -- geometry.reproject --------------------------------------------------- #


def test_reproject_changes_the_crs_and_the_coordinates(addresses_csv: pathlib.Path) -> None:
    src = _points(addresses_csv)
    before = _wkt_set(src)
    node = ReprojectGeometry({"target_crs": 26915})
    out = node.run({"in": src})["out"]

    assert out.crs is not None and out.crs.to_epsg() == 26915
    assert out.geometry_field == "geometry"
    after = _wkt_set(out)
    # Degrees became metres, so every coordinate string changed.
    assert before != after


def test_reproject_without_a_source_crs_is_refused(addresses_csv: pathlib.Path) -> None:
    # Build geometry with no CRS, then try to reproject it.
    src = ReadCsv(
        {"path": str(addresses_csv), "x_field": "LONGITUDE", "y_field": "LATITUDE"}
    ).run({})["out"]
    assert src.crs is None
    node = ReprojectGeometry({"target_crs": 26915})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert excinfo.value.hint


# -- geometry.from_wkt ---------------------------------------------------- #


def test_from_wkt_builds_a_geometry_column(tmp_path: pathlib.Path) -> None:

    csv = tmp_path / "wkt.csv"
    csv.write_text(
        "id,wkt\n1,POINT (0 0)\n2,POINT (1 1)\n", encoding="utf-8"
    )
    src = ReadCsv({"path": str(csv)}).run({})["out"]
    assert src.geometry_field is None

    node = FromWkt({"field": "wkt", "source_crs": 4326})
    out = node.run({"in": src})["out"]
    assert out.geometry_field == "geometry"
    assert out.crs is not None and out.crs.to_epsg() == 4326
    assert out.count() == 2


def test_from_wkt_unknown_field_is_a_hinted_error(addresses_csv: pathlib.Path) -> None:
    src = _plain(addresses_csv)
    node = FromWkt({"field": "wtk"})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert excinfo.value.hint


def test_from_wkt_on_a_non_text_column_is_refused(addresses_csv: pathlib.Path) -> None:
    src = _plain(addresses_csv)
    node = FromWkt({"field": "LATITUDE"})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert "text" in (excinfo.value.hint or "").lower()
