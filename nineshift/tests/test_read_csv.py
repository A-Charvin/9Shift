"""Tests for the read.csv node."""

from __future__ import annotations

import pathlib

import pytest

from nineshift.engine.nodes.read_csv import ReadCsv
from nineshift.engine.peek_cache import clear_peek_cache
from nineshift.engine.schema import CRS, FieldType, SchemaError


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def test_infer_schema_columns_and_types(addresses_csv: pathlib.Path) -> None:
    node = ReadCsv({"path": str(addresses_csv)})
    schema = node.infer_schema({})["out"]
    assert schema.field_names() == [
        "ADDRESS_ID",
        "HOUSE_NUM",
        "STREET_NAME",
        "CITY",
        "STATE",
        "LATITUDE",
        "LONGITUDE",
    ]
    types = {f.name: f.type for f in schema.fields}
    assert types["ADDRESS_ID"] is FieldType.BIGINT
    assert types["STREET_NAME"] is FieldType.VARCHAR
    assert types["LATITUDE"] is FieldType.DOUBLE


def test_geometry_promotion_adds_field_and_crs(addresses_csv: pathlib.Path) -> None:
    node = ReadCsv(
        {
            "path": str(addresses_csv),
            "x_field": "LONGITUDE",
            "y_field": "LATITUDE",
            "source_crs": 4326,
        }
    )
    schema = node.infer_schema({})["out"]
    assert schema.geometry_field == "geometry"
    assert schema.crs == CRS.from_epsg(4326)
    assert schema.has_field("geometry")
    geom = schema.get_field("geometry")
    assert geom is not None and geom.type is FieldType.GEOMETRY


def test_missing_x_field_raises_with_hint(addresses_csv: pathlib.Path) -> None:
    node = ReadCsv({"path": str(addresses_csv), "x_field": "LONGITUDE"})
    with pytest.raises(SchemaError) as exc_info:
        node.infer_schema({})
    assert exc_info.value.field == "y_field"
    assert exc_info.value.hint is not None


def test_unknown_coordinate_field_suggests(addresses_csv: pathlib.Path) -> None:
    node = ReadCsv(
        {"path": str(addresses_csv), "x_field": "LONGITUD", "y_field": "LATITUDE"}
    )
    with pytest.raises(SchemaError) as exc_info:
        node.infer_schema({})
    assert exc_info.value.field == "LONGITUD"
    assert exc_info.value.hint is not None
    assert "LONGITUDE" in exc_info.value.hint


def test_run_produces_rows_and_geometry(addresses_csv: pathlib.Path) -> None:
    node = ReadCsv(
        {
            "path": str(addresses_csv),
            "x_field": "LONGITUDE",
            "y_field": "LATITUDE",
            "source_crs": 4326,
        }
    )
    outputs = node.run({})
    table = outputs["out"]
    assert table.count() == 10
    assert "geometry" in table.columns()
    assert table.geometry_field == "geometry"


def test_run_non_spatial(addresses_csv: pathlib.Path) -> None:
    node = ReadCsv({"path": str(addresses_csv)})
    table = node.run({})["out"]
    assert table.count() == 10
    assert table.geometry_field is None
