"""Tests for plain (geometry-less) tables flowing through 9Shift.

Most files a user loads are not spatial at all - a CSV of salaries, a
spreadsheet of orders. Nothing in the read → transform → write path may
assume coordinates exist: readers produce a table with no geometry column,
attribute nodes pass it through, writers whose format can carry
null-geometry features accept it, and geometry-backed readers accept a
geometry-less layer back. FlatGeobuf/GeoParquet keep refusing (their
drivers genuinely cannot), with a message that says so.
"""

from __future__ import annotations

import pathlib

import pytest

from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes.read_csv import ReadCsv
from nineshift.engine.nodes.read_geojson import ReadGeojson
from nineshift.engine.nodes.read_geopackage import ReadGeopackage
from nineshift.engine.peek_cache import clear_peek_cache
from nineshift.engine.registry import get_node_class
from nineshift.engine.schema import SchemaError


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def _plain_csv(tmp_path: pathlib.Path) -> pathlib.Path:
    path = tmp_path / "people.csv"
    path.write_text(
        "id,name,city,salary,team\n"
        "1,Asha,Pune,72000,Alpha\n"
        "2,Ravi,Nashik,54000,Beta\n",
        encoding="utf-8",
    )
    return path


def _plain_table(tmp_path: pathlib.Path) -> FeatureTable:
    return ReadCsv({"path": str(_plain_csv(tmp_path))}).run({})["out"]


def test_plain_csv_reads_without_geometry(tmp_path: pathlib.Path) -> None:
    table = _plain_table(tmp_path)
    assert table.geometry_field is None
    assert table.schema.geometry_field is None
    assert table.count() == 2
    assert table.schema.field_names() == ["id", "name", "city", "salary", "team"]


def test_mixed_line_endings_read(tmp_path: pathlib.Path) -> None:
    # Hand-edited/concatenated Windows files mix LF and CRLF; DuckDB's strict
    # dialect sniffing rejects those outright. The reader must not.
    path = tmp_path / "mixed.csv"
    path.write_bytes(
        b"id,name,city\n1,Asha,Pune\r\n2,Ravi,Nashik\n3,Meena,Mumbai\r\n"
    )
    node = ReadCsv({"path": str(path)})
    schema = node.infer_schema({})["out"]
    assert schema.field_names() == ["id", "name", "city"]
    assert node.run({})["out"].count() == 3


@pytest.mark.parametrize(
    ("type_id", "filename"),
    [
        ("write.geojson", "people.geojson"),
        ("write.geojsonl", "people.geojsonl"),
        ("write.geopackage", "people.gpkg"),
        ("write.shapefile", "people.shp"),
    ],
)
def test_writers_accept_plain_tables(
    tmp_path: pathlib.Path, type_id: str, filename: str
) -> None:
    table = _plain_table(tmp_path)
    out = tmp_path / filename
    # clear_peek_cache via fixture; writer must not demand geometry it does
    # not need (these drivers write null-geometry features).
    writer = get_node_class(type_id)({"path": str(out)})
    writer.infer_schema({"in": table.schema})
    writer.run({"in": table})
    assert out.exists() and out.stat().st_size > 0
    if type_id == "write.geojson":
        text = out.read_text(encoding="utf-8")
        assert '"geometry": null' in text
        assert '"city": "Pune"' in text


@pytest.mark.parametrize(
    ("type_id", "filename"),
    [("write.flatgeobuf", "people.fgb"), ("write.geoparquet", "people.parquet")],
)
def test_writers_that_need_geometry_still_refuse_plain_tables(
    tmp_path: pathlib.Path, type_id: str, filename: str
) -> None:
    table = _plain_table(tmp_path)
    writer = get_node_class(type_id)({"path": str(tmp_path / filename)})
    with pytest.raises(SchemaError, match="needs a geometry"):
        writer.infer_schema({"in": table.schema})


def test_geometry_less_geojson_reads_back(tmp_path: pathlib.Path) -> None:
    table = _plain_table(tmp_path)
    out = tmp_path / "people.geojson"
    get_node_class("write.geojson")({"path": str(out)}).run({"in": table})

    reader = ReadGeojson({"path": str(out)})
    schema = reader.infer_schema({})["out"]
    assert "city" in schema.field_names()
    # GDAL always surfaces a geom column for these drivers, so the read-back
    # schema carries a nullable geometry whose values are all NULL - the
    # attributes survive the round trip untouched, which is the contract
    # that matters here.
    assert reader.run({})["out"].count() == 2


def test_geometry_less_geopackage_reads_back(tmp_path: pathlib.Path) -> None:
    table = _plain_table(tmp_path)
    out = tmp_path / "people.gpkg"
    get_node_class("write.geopackage")({"path": str(out)}).run({"in": table})

    reader = ReadGeopackage({"path": str(out)})
    schema = reader.infer_schema({})["out"]
    assert "city" in schema.field_names()
    assert reader.run({})["out"].count() == 2
