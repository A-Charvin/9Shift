"""Tests for the row.filter node."""

from __future__ import annotations

import pathlib

import pytest

from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes.read_csv import ReadCsv
from nineshift.engine.nodes.row_filter import RowFilter
from nineshift.engine.peek_cache import clear_peek_cache
from nineshift.engine.schema import SchemaError


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def _base_table(addresses_csv: pathlib.Path) -> FeatureTable:
    return ReadCsv({"path": str(addresses_csv)}).run({})["out"]


def test_infer_schema_validates_and_passes_through(addresses_csv: pathlib.Path) -> None:
    src = _base_table(addresses_csv)
    node = RowFilter({"expression": "STATE = 'MN'"})
    outputs = node.infer_schema({"in": src.schema})
    assert outputs["passed"] == src.schema
    assert outputs["failed"] == src.schema


def test_infer_schema_rejects_bad_field(addresses_csv: pathlib.Path) -> None:
    src = _base_table(addresses_csv)
    node = RowFilter({"expression": "STAE = 'MN'"})
    with pytest.raises(SchemaError) as exc_info:
        node.infer_schema({"in": src.schema})
    assert exc_info.value.field == "STAE"
    assert "STATE" in (exc_info.value.hint or "")


def test_run_filters_correctly(addresses_csv: pathlib.Path) -> None:
    src = _base_table(addresses_csv)
    node = RowFilter({"expression": "STATE = 'MN'"})
    outputs = node.run({"in": src})
    # All fixture rows are MN.
    assert outputs["passed"].count() == 10
    assert outputs["failed"].count() == 0


def test_run_with_emit_failed(addresses_csv: pathlib.Path) -> None:
    src = _base_table(addresses_csv)
    node = RowFilter({"expression": "CITY = 'Rochester'", "emit_failed": True})
    outputs = node.run({"in": src})
    assert outputs["passed"].count() == 1
    assert outputs["failed"].count() == 9


def test_run_removes_empty_and_null(addresses_csv: pathlib.Path) -> None:
    src = _base_table(addresses_csv)
    node = RowFilter({"expression": "STREET_NAME IS NOT NULL AND LATITUDE IS NOT NULL"})
    passed = node.run({"in": src})["passed"]
    # 10 - 2 blank STREET_NAME - 1 missing LATITUDE = 7.
    assert passed.count() == 7
