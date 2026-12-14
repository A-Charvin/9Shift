"""Tests for the validation gates added in wave 3.

A validation gate has the same contract as every node - ``infer_schema`` is
pure, total, and symmetric with ``run`` - plus two promises of its own:

* the *shape* never changes (a gate is transparent when the data is clean), and
* a failure is a **hard error with a fixable hint** that names the offending
  rows, shows an example, and points at the node that cleans it up.

The configuration check (a missing field, no geometry to check) fires in
``infer_schema`` so the UI sees it live; the data check fires in ``run``.
"""

from __future__ import annotations

import pathlib

import duckdb
import pytest

from nineshift.engine.model import FeatureTable, load_spatial
from nineshift.engine.nodes import (
    CheckGeometry,
    ReadCsv,
)
from nineshift.engine.peek_cache import clear_peek_cache
from nineshift.engine.schema import CRS, FieldDef, FieldType, Schema, SchemaError


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def _plain(addresses_csv: pathlib.Path) -> FeatureTable:
    return ReadCsv({"path": str(addresses_csv)}).run({})["out"]


def _spatial(addresses_csv: pathlib.Path) -> FeatureTable:
    return ReadCsv(
        {
            "path": str(addresses_csv),
            "x_field": "LONGITUDE",
            "y_field": "LATITUDE",
            "source_crs": 4326,
        }
    ).run({})["out"]


def _mem(
    sql: str,
    fields: tuple[FieldDef, ...],
    *,
    crs: CRS | None = None,
    geom: str | None = None,
) -> FeatureTable:
    """A throwaway in-memory table, for cases a CSV cannot express cleanly."""
    con = duckdb.connect()
    rel = con.sql(sql)
    schema = Schema(fields=fields, geometry_field=geom, crs=crs)
    return FeatureTable(relation=rel, schema=schema, connection=con, geometry_field=geom)










def _geom_table(values: list[str]) -> FeatureTable:
    con = duckdb.connect()
    load_spatial(con)
    body = ", ".join(
        f"({i}, ST_GeomFromText('{wkt}'))" for i, wkt in enumerate(values)
    )
    rel = con.sql(f"SELECT * FROM (VALUES {body}) t(id, geometry)")
    schema = Schema(
        fields=(
            FieldDef("id", FieldType.INTEGER),
            FieldDef("geometry", FieldType.GEOMETRY),
        ),
        geometry_field="geometry",
    )
    return FeatureTable(
        relation=rel, schema=schema, connection=con, geometry_field="geometry"
    )


def test_geometry_valid_passes_on_clean_geometry() -> None:
    src = _geom_table(["POLYGON((0 0, 0 1, 1 1, 1 0, 0 0))"])
    assert CheckGeometry({}).run({"in": src})["out"].count() == 1


def test_geometry_valid_flags_a_bowtie() -> None:
    # A self-intersecting "bowtie" polygon is invalid.
    src = _geom_table(["POLYGON((0 0, 1 1, 1 0, 0 1, 0 0))"])
    with pytest.raises(SchemaError) as excinfo:
        CheckGeometry({}).run({"in": src})
    assert "invalid geometry" in excinfo.value.message
    assert excinfo.value.hint and "Make Valid" in (excinfo.value.hint or "")


def test_geometry_valid_ignores_null_geometry() -> None:
    con = duckdb.connect()
    load_spatial(con)
    rel = con.sql(
        "SELECT * FROM (VALUES (1, ST_GeomFromText('POLYGON((0 0,0 1,1 1,1 0,0 0))')), "
        "(2, NULL)) t(id, geometry)"
    )
    schema = Schema(
        fields=(
            FieldDef("id", FieldType.INTEGER),
            FieldDef("geometry", FieldType.GEOMETRY),
        ),
        geometry_field="geometry",
    )
    src = FeatureTable(
        relation=rel, schema=schema, connection=con, geometry_field="geometry"
    )
    # The NULL geometry is not "invalid" - it is simply absent - so the gate passes.
    assert CheckGeometry({}).run({"in": src})["out"].count() == 2


def test_geometry_valid_refuses_a_table_without_geometry(addresses_csv: pathlib.Path) -> None:
    src = _plain(addresses_csv)
    with pytest.raises(SchemaError) as excinfo:
        CheckGeometry({}).infer_schema({"in": src.schema})
    assert "no geometry" in excinfo.value.message.lower()
    assert excinfo.value.hint
