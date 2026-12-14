"""Tests for N-port routing and rejection fields."""

from __future__ import annotations

import pytest

from nineshift.engine.conditions import Clause, Operator
from nineshift.engine.expr import AttributeValue
from nineshift.engine.routing import (
    REJECTED_PORT,
    REJECTION_CODE_FIELD,
    REJECTION_MESSAGE_FIELD,
    UNFILTERED_PORT,
    RejectedFeatureHandling,
    RejectPolicy,
    RouteRow,
    RoutingMode,
    RoutingTable,
    rejection_schema,
)
from nineshift.engine.schema import CRS, FieldDef, FieldType, Schema, SchemaError


def test_port_names_are_unique_in_table_order_with_unfiltered_last() -> None:
    table = RoutingTable(
        rows=(
            RouteRow("Parks"),
            RouteRow("Schools"),
            RouteRow("Parks"),
        ),
        unfiltered_name="Everything Else",
    )
    assert table.port_names() == ("Parks", "Schools", "Everything Else")


def test_first_and_all_passing_modes_exist() -> None:
    assert RoutingMode.FIRST_PASSING.value == "first_passing"
    assert RoutingMode.ALL_PASSING.value == "all_passing"


def test_blank_port_and_conditional_rejection_are_refused() -> None:
    with pytest.raises(SchemaError):
        RoutingTable(rows=(RouteRow("  "),)).validate()
    with pytest.raises(SchemaError):
        RoutingTable(
            rows=(
                RouteRow(
                    REJECTED_PORT,
                    Clause(AttributeValue("x"), Operator.IS_NULL),
                ),
            )
        ).validate()


def test_route_row_defaults_to_the_unfiltered_label() -> None:
    assert RouteRow("").label() == UNFILTERED_PORT


def test_rejection_schema_adds_code_and_message_and_keeps_spatial_metadata() -> None:
    schema = Schema(
        (
            FieldDef("id", FieldType.INTEGER),
            FieldDef("geometry", FieldType.GEOMETRY, crs=CRS.from_epsg(26915)),
        ),
        geometry_field="geometry",
        crs=CRS.from_epsg(26915),
    )
    rejected = rejection_schema(schema)
    assert rejected.has_field(REJECTION_CODE_FIELD)
    assert rejected.has_field(REJECTION_MESSAGE_FIELD)
    assert rejected.geometry_field == "geometry"
    assert rejected.crs == CRS.from_epsg(26915)
    # Idempotent: a second pass does not duplicate the fields.
    assert rejection_schema(rejected) == rejected


def test_rejection_fields_are_not_duplicated_when_already_present() -> None:
    schema = Schema(
        (
            FieldDef(REJECTION_CODE_FIELD, FieldType.VARCHAR),
            FieldDef(REJECTION_MESSAGE_FIELD, FieldType.VARCHAR),
        )
    )
    assert rejection_schema(schema) is schema


def test_reject_policy_terminates_or_continues() -> None:
    assert RejectPolicy().terminates is False
    assert RejectPolicy(RejectedFeatureHandling.TERMINATE).terminates is True
    assert RejectPolicy(max_rejected=10).max_rejected == 10
