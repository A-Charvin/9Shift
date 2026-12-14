"""Tests for the attribute validation node (engine-spec §14, Wave 3)."""

from __future__ import annotations

import pathlib

import pytest

from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes.attribute_validate import (
    MESSAGE_FIELD,
    MESSAGES_FIELD,
    AttributeValidate,
)
from nineshift.engine.nodes.read_csv import ReadCsv
from nineshift.engine.peek_cache import clear_peek_cache
from nineshift.engine.schema import SchemaError


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def _src(addresses_csv: pathlib.Path) -> FeatureTable:
    return ReadCsv({"path": str(addresses_csv)}).run({})["out"]


def _split(
    node: AttributeValidate, src: FeatureTable
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    out = node.run({"in": src})
    passed: list[dict[str, object]] = out["passed"].to_arrow().to_pylist()
    failed: list[dict[str, object]] = out["failed"].to_arrow().to_pylist()
    return passed, failed


def _count(src: FeatureTable) -> int:
    return int(src.to_arrow().num_rows)


def test_has_value_routes_and_reports(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeValidate(
        {"rules": [{"fields": ["CITY"], "rule": "has_value"}]}
    )
    passed, failed = _split(node, src)
    assert failed == []
    assert len(passed) == _count(src)
    assert all(row[MESSAGE_FIELD] is None for row in passed)


def test_not_null_splits_on_the_nulls_the_fixture_really_has(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeValidate(
        {"rules": [{"fields": ["STREET_NAME"], "rule": "not_null"}]}
    )
    passed, failed = _split(node, src)
    assert len(failed) == 2
    assert all(row["STREET_NAME"] is None for row in failed)
    assert all(row[MESSAGE_FIELD] == "not_null failed on STREET_NAME" for row in failed)


def test_a_failing_row_carries_the_first_message(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeValidate(
        {
            "rules": [
                {"fields": ["STREET_NAME"], "rule": "min_length", "config": "99"},
                {"fields": ["CITY"], "rule": "is_numeric"},
            ]
        }
    )
    passed, failed = _split(node, src)
    assert passed == []
    assert len(failed) == _count(src)
    first = failed[0]
    # The scalar column holds the first rule that has anything to say; the
    # plural column holds every failure for the row.
    assert first[MESSAGE_FIELD] == "is_numeric failed on CITY"
    assert first[MESSAGES_FIELD] == "is_numeric failed on CITY"


def test_unique_lets_the_first_occurrence_pass(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeValidate({"rules": [{"fields": ["CITY"], "rule": "unique"}]})
    passed, failed = _split(node, src)
    seen: set[str] = set()
    for row in passed:
        city = str(row["CITY"])
        assert city not in seen
        seen.add(city)
    for row in failed:
        assert str(row["CITY"]) in seen


def test_in_range_and_in_list(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    in_range = AttributeValidate(
        {
            "rules": [
                {
                    "fields": ["HOUSE_NUM"],
                    "rule": "in_range",
                    "config": "[0,99999999]",
                }
            ]
        }
    )
    passed, failed = _split(in_range, src)
    assert failed == []
    assert len(passed) == _count(src)

    in_list = AttributeValidate(
        {"rules": [{"fields": ["STATE"], "rule": "in_list", "config": "MN"}]}
    )
    passed, failed = _split(in_list, src)
    assert {str(row["STATE"]) for row in passed} == {"MN"}
    assert all(str(row["STATE"]) != "MN" for row in failed)


def test_length_and_regex_rules(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeValidate(
        {
            "rules": [
                {
                    "fields": ["STREET_NAME"],
                    "rule": "max_length",
                    "config": "7",
                },
                {"fields": ["CITY"], "rule": "contains_regex", "config": "^S"},
            ]
        }
    )
    passed, failed = _split(node, src)
    assert all(len(str(row["STREET_NAME"])) <= 7 for row in passed)
    assert all(str(row["CITY"]).startswith("S") for row in passed)
    assert len(passed) + len(failed) == _count(src)


def test_type_rules(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeValidate(
        {
            "rules": [
                {"fields": ["HOUSE_NUM"], "rule": "is_integer"},
                {"fields": ["ADDRESS_ID"], "rule": "is_numeric"},
            ]
        }
    )
    passed, failed = _split(node, src)
    assert failed == []
    assert len(passed) == _count(src)


def test_an_unknown_column_is_a_fixable_error(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeValidate({"rules": [{"fields": ["CITYY"], "rule": "not_null"}]})
    with pytest.raises(SchemaError) as exc:
        node.run({"in": src})
    assert exc.value.hint is not None
    assert "CITY" in exc.value.hint


def test_a_rule_without_its_configuration_is_refused(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeValidate({"rules": [{"fields": ["CITY"], "rule": "in_range"}]})
    with pytest.raises(SchemaError) as exc:
        node.run({"in": src})
    assert "set notation" in str(exc.value.hint).lower()


def test_the_reporting_columns_are_declared_on_both_ports(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeValidate({"rules": [{"fields": ["CITY"], "rule": "not_null"}]})
    schemas = node.infer_schema({"in": src.schema})
    for port in ("passed", "failed"):
        names = schemas[port].field_names()
        assert names[-2:] == [MESSAGE_FIELD, MESSAGES_FIELD]
