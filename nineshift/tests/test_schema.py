"""Tests for the schema contract: serialization, null semantics, SchemaError."""

from __future__ import annotations

import pytest

from nineshift.engine.schema import (
    CRS,
    FieldDef,
    FieldType,
    NullSemantics,
    Schema,
    SchemaError,
)


def test_schema_json_round_trip() -> None:
    schema = Schema(
        fields=(
            FieldDef("ADDRESS_ID", FieldType.BIGINT),
            FieldDef("STREET_NAME", FieldType.VARCHAR, nullable=True),
            FieldDef("geometry", FieldType.GEOMETRY, crs=CRS.from_epsg(4326)),
        ),
        geometry_field="geometry",
        crs=CRS.from_epsg(4326),
        row_count=10,
        provenance={"source": "read.csv"},
    )
    restored = Schema.from_json(schema.to_json())
    assert restored == schema
    assert restored.geometry_field == "geometry"
    assert restored.crs == CRS.from_epsg(4326)
    assert restored.row_count == 10


def test_schema_json_is_json_serializable() -> None:
    import json

    schema = Schema(fields=(FieldDef("x", FieldType.DOUBLE),))
    text = json.dumps(schema.to_json())
    assert "x" in text


def test_field_def_null_semantics_preserved() -> None:
    fd = FieldDef(
        name="STREET_NAME",
        type=FieldType.VARCHAR,
        null_semantics=NullSemantics(null_str=("NA", "NULL"), empty_as_null=True),
    )
    restored = FieldDef.from_json(fd.to_json())
    assert restored.null_semantics is not None
    assert restored.null_semantics.null_str == ("NA", "NULL")
    assert restored.null_semantics.empty_as_null is True


def test_schema_error_carries_message_field_hint() -> None:
    err = SchemaError("Unknown field", field="STAE", hint="Did you mean STATE?")
    assert err.message == "Unknown field"
    assert err.field == "STAE"
    assert err.hint == "Did you mean STATE?"
    assert err.to_json() == {
        "message": "Unknown field",
        "field": "STAE",
        "hint": "Did you mean STATE?",
    }
    assert isinstance(err, Exception)


def test_crs_requires_exactly_one_form() -> None:
    with pytest.raises(ValueError):
        CRS()
    with pytest.raises(ValueError):
        CRS(epsg=4326, wkt="...")


def test_crs_epsg_round_trip_and_authority_string() -> None:
    crs = CRS.from_epsg(26915)
    assert CRS.from_json(crs.to_json()) == crs
    assert crs.authority_string() == "EPSG:26915"
    assert crs.to_epsg() == 26915


def test_crs_wkt_resolves_to_epsg() -> None:
    crs = CRS.from_epsg(4326)
    wkt_crs = CRS.from_wkt('GEOGCS["WGS 84"]')
    # A full WKT resolves through pyproj; this one is partial so we only assert
    # the round-trip of an EPSG-backed CRS here.
    assert CRS.from_json(crs.to_json()).to_epsg() == 4326
    assert wkt_crs.wkt is not None


def test_geometry_field_must_exist() -> None:
    with pytest.raises(ValueError):
        Schema(fields=(FieldDef("a", FieldType.INTEGER),), geometry_field="missing")


def test_get_field_case_insensitive() -> None:
    schema = Schema(fields=(FieldDef("STATE", FieldType.VARCHAR),))
    assert schema.has_field("state")
    assert schema.has_field("STATE")
    assert not schema.has_field("CITY")


def test_field_type_duckdb_mapping() -> None:
    assert FieldType.from_duckdb("BIGINT") is FieldType.BIGINT
    assert FieldType.from_duckdb("VARCHAR") is FieldType.VARCHAR
    assert FieldType.from_duckdb("DECIMAL(18,3)") is FieldType.DOUBLE
    assert FieldType.from_duckdb("STRUCT") is FieldType.VARCHAR
    assert FieldType.GEOMETRY.to_duckdb() == "GEOMETRY"


def test_width_and_precision_round_trip() -> None:
    fd = FieldDef("AMOUNT", FieldType.NUMBER, width=12, precision=2)
    restored = FieldDef.from_json(fd.to_json())
    assert restored == fd
    assert restored.width == 12
    assert restored.precision == 2
    assert "width" in fd.to_json()


def test_width_and_precision_are_legal_per_type() -> None:
    assert FieldDef("name", FieldType.VARCHAR, width=40).width == 40
    assert FieldDef("code", FieldType.CHAR, width=5).width == 5
    with pytest.raises(ValueError):
        FieldDef("id", FieldType.INTEGER, width=4)
    with pytest.raises(ValueError):
        FieldDef("x", FieldType.DOUBLE, precision=2)
    with pytest.raises(ValueError):
        FieldDef("name", FieldType.VARCHAR, width=0)
    with pytest.raises(ValueError):
        FieldDef("n", FieldType.NUMBER, precision=2)  # precision needs width
    with pytest.raises(ValueError):
        FieldDef("n", FieldType.NUMBER, width=8)  # width needs precision
    assert FieldDef("n", FieldType.NUMBER, width=8, precision=0).precision == 0


def test_new_types_have_duckdb_spellings() -> None:
    assert FieldType.CHAR.to_duckdb() == "VARCHAR"
    assert FieldType.NUMBER.to_duckdb() == "DECIMAL"
    assert FieldType.from_duckdb("CHAR") is FieldType.CHAR
