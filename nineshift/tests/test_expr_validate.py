"""Tests for expression validation and field suggestions."""

from __future__ import annotations

import pytest

from nineshift.engine.expr import suggest_field, validate_expression
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError


@pytest.fixture
def address_schema() -> Schema:
    return Schema(
        fields=(
            FieldDef("ADDRESS_ID", FieldType.BIGINT),
            FieldDef("HOUSE_NUM", FieldType.VARCHAR),
            FieldDef("STREET_NAME", FieldType.VARCHAR),
            FieldDef("CITY", FieldType.VARCHAR),
            FieldDef("STATE", FieldType.VARCHAR),
            FieldDef("LATITUDE", FieldType.DOUBLE),
            FieldDef("LONGITUDE", FieldType.DOUBLE),
        )
    )


def test_accepts_valid_comparison(address_schema: Schema) -> None:
    validate_expression("STATE = 'MN'", address_schema)


def test_accepts_function_call(address_schema: Schema) -> None:
    validate_expression("UPPER(STREET_NAME)", address_schema)


def test_accepts_null_check(address_schema: Schema) -> None:
    validate_expression("HOUSE_NUM IS NOT NULL", address_schema)


def test_accepts_string_literal_only() -> None:
    schema = Schema(fields=(FieldDef("x", FieldType.INTEGER),))
    validate_expression("'hello'", schema)


def test_rejects_unknown_field_with_suggestion(address_schema: Schema) -> None:
    with pytest.raises(SchemaError) as exc_info:
        validate_expression("STAE = 'MN'", address_schema)
    err = exc_info.value
    assert err.field == "STAE"
    assert err.hint is not None
    assert "STATE" in err.hint


def test_rejects_unknown_field_without_close_match(address_schema: Schema) -> None:
    with pytest.raises(SchemaError) as exc_info:
        validate_expression("ZZZZZZ = 1", address_schema)
    assert exc_info.value.field == "ZZZZZZ"


def test_rejects_syntax_error_with_hint() -> None:
    schema = Schema(fields=(FieldDef("x", FieldType.INTEGER),))
    with pytest.raises(SchemaError) as exc_info:
        validate_expression("x = = 1", schema)
    assert exc_info.value.hint is not None


def test_rejects_empty_expression() -> None:
    schema = Schema(fields=(FieldDef("x", FieldType.INTEGER),))
    with pytest.raises(SchemaError):
        validate_expression("   ", schema)


def test_suggest_field_exact_case_insensitive() -> None:
    assert suggest_field("state", ["STATE", "CITY"]) == "STATE"


def test_suggest_field_fuzzy() -> None:
    assert suggest_field("STAE", ["STREET_NAME", "STATE", "CITY"]) == "STATE"


def test_suggest_field_no_match_returns_none() -> None:
    assert suggest_field("QQQQQ", ["STATE", "CITY"]) is None


def test_suggest_field_empty_candidates() -> None:
    assert suggest_field("X", []) is None
