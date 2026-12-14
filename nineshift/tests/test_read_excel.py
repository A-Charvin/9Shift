"""Tests for the Excel reader.

Excel is an *attribute* format: a sheet has no geometry of its own, so the
reader builds it from either a WKT text column or an X/Y pair, and refuses a
half-configured request rather than guessing.
"""

from __future__ import annotations

import pathlib

import pytest

from nineshift.engine.nodes import ReadExcel
from nineshift.engine.schema import SchemaError


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    from nineshift.engine.peek_cache import clear_peek_cache

    clear_peek_cache()


#: DuckDB column types per test header, so the sheet has usable types.
_TYPES = {
    "id": "INTEGER",
    "street": "VARCHAR",
    "lat": "DOUBLE",
    "lon": "DOUBLE",
    "wkt": "VARCHAR",
}


def _write_xlsx(path: pathlib.Path, rows: list[list[object]], header: list[str]) -> pathlib.Path:
    """Write a minimal single-sheet .xlsx via DuckDB's ``COPY ... (FORMAT XLSX)``."""
    import duckdb

    con = duckdb.connect()
    con.execute("INSTALL excel")
    con.execute("LOAD excel")
    try:
        cols = ", ".join(f'"{h}" {_TYPES.get(h, "VARCHAR")}' for h in header)
        con.execute(f"CREATE TABLE sheet ({cols})")
        placeholders = ", ".join("(" + ", ".join("?" for _ in row) + ")" for row in rows)
        flat = [v for row in rows for v in row]
        con.execute(f"INSERT INTO sheet VALUES {placeholders}", flat)
        # HEADER true - without it, COPY ... (FORMAT XLSX) writes no header row
        # and read_xlsx returns A1, B1, ... as the column names.
        con.execute(f"COPY sheet TO '{path.as_posix()}' (FORMAT XLSX, HEADER true)")
    finally:
        con.close()
    return path


@pytest.fixture
def sheet_xy(tmp_path: pathlib.Path) -> pathlib.Path:
    return _write_xlsx(
        tmp_path / "xy.xlsx",
        [[1, "100 Main St", 44.9778, -93.265], [2, "200 Oak Ave", 44.97, -93.26]],
        ["id", "street", "lat", "lon"],
    )


@pytest.fixture
def sheet_wkt(tmp_path: pathlib.Path) -> pathlib.Path:
    return _write_xlsx(
        tmp_path / "wkt.xlsx",
        [[1, "POINT (-93.265 44.9778)"]],
        ["id", "wkt"],
    )


def test_reads_a_sheet_as_a_plain_table(sheet_xy: pathlib.Path) -> None:
    table = ReadExcel({"path": str(sheet_xy)}).run({})["out"]
    assert table.count() == 2
    assert table.geometry_field is None
    names = [f.name for f in table.schema.fields]
    assert names == ["id", "street", "lat", "lon"]


def test_builds_geometry_from_an_xy_pair(sheet_xy: pathlib.Path) -> None:
    node = ReadExcel(
        {
            "path": str(sheet_xy),
            "x_field": "lon",
            "y_field": "lat",
            "source_crs": 4326,
        }
    )
    table = node.run({})["out"]
    assert table.geometry_field == "geometry"
    assert table.crs is not None and table.crs.to_epsg() == 4326
    assert table.count() == 2

    wkt = table.relation.aggregate("ST_AsText(geometry)").fetchall()
    assert any("POINT" in str(row[0]).upper() for row in wkt)


def test_builds_geometry_from_a_wkt_column(sheet_wkt: pathlib.Path) -> None:
    node = ReadExcel({"path": str(sheet_wkt), "geometry_wkt_field": "wkt", "source_crs": 4326})
    table = node.run({})["out"]
    assert table.geometry_field == "geometry"
    assert table.count() == 1


def test_refuses_half_an_xy_pair(sheet_xy: pathlib.Path) -> None:
    with pytest.raises(SchemaError) as excinfo:
        ReadExcel({"path": str(sheet_xy), "x_field": "lon"}).infer_schema({})
    assert excinfo.value.hint


def test_refuses_both_wkt_and_xy(sheet_xy: pathlib.Path) -> None:
    with pytest.raises(SchemaError) as excinfo:
        ReadExcel(
            {
                "path": str(sheet_xy),
                "geometry_wkt_field": "street",
                "x_field": "lon",
                "y_field": "lat",
            }
        ).infer_schema({})
    assert excinfo.value.hint


def test_refuses_a_column_that_is_not_in_the_sheet(sheet_xy: pathlib.Path) -> None:
    with pytest.raises(SchemaError) as excinfo:
        ReadExcel(
            {"path": str(sheet_xy), "x_field": "nope", "y_field": "lat"}
        ).infer_schema({})
    assert "nope" in str(excinfo.value.message)
    assert excinfo.value.hint


def test_missing_file_is_a_schema_error(tmp_path: pathlib.Path) -> None:
    with pytest.raises(SchemaError) as excinfo:
        ReadExcel({"path": str(tmp_path / "missing.xlsx")}).infer_schema({})
    assert excinfo.value.hint


def test_headerless_sheet_warns(tmp_path: pathlib.Path, caplog: pytest.LogCaptureFixture) -> None:
    """A headerless sheet whose first row is all numbers must be flagged."""
    import logging

    import duckdb

    path = tmp_path / "noheader.xlsx"
    con = duckdb.connect()
    con.execute("INSTALL excel")
    con.execute("LOAD excel")
    try:
        # No header row; the first row is numeric data.
        con.execute("CREATE TABLE sheet (a INTEGER, b INTEGER)")
        con.execute("INSERT INTO sheet VALUES (1, 2), (3, 4)")
        con.execute(f"COPY sheet TO '{path.as_posix()}' (FORMAT XLSX, HEADER false)")
    finally:
        con.close()

    from nineshift.engine.peek_cache import peek_xlsx

    with caplog.at_level(logging.WARNING, logger="nineshift.engine.peek_cache"):
        peek = peek_xlsx(str(path))
    # read_xlsx(header=true) ate the first data row as column names.
    assert peek.column_names() == ["1", "2"]
    assert any("no header row" in r.getMessage() for r in caplog.records)
