"""Tests for the sampling node."""

from __future__ import annotations

import pathlib

import pytest

from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes.read_csv import ReadCsv
from nineshift.engine.nodes.row_sample import RowSample
from nineshift.engine.peek_cache import clear_peek_cache
from nineshift.engine.schema import SchemaError


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def _src(addresses_csv: pathlib.Path) -> FeatureTable:
    return ReadCsv({"path": str(addresses_csv)}).run({})["out"]


def _count(table: FeatureTable) -> int:
    return int(table.to_arrow().num_rows)


def test_a_count_takes_that_many_rows(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    out = RowSample({"count": 4, "seed": 7}).run({"in": src})["out"]
    assert _count(out) == 4


def test_a_seed_makes_the_sample_reproducible(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    first = RowSample({"count": 3, "seed": 7}).run({"in": src})["out"]
    second = RowSample({"count": 3, "seed": 7}).run({"in": src})["out"]
    keys = ["ADDRESS_ID"]
    assert [row[keys[0]] for row in first.to_arrow().to_pylist()] == [
        row[keys[0]] for row in second.to_arrow().to_pylist()
    ]


def test_a_percentage_keeps_the_columns(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    out = RowSample({"percent": 50, "seed": 1}).run({"in": src})["out"]
    assert out.schema.field_names() == src.schema.field_names()
    assert 0 < _count(out) <= _count(src)


def test_asking_for_both_sizes_is_refused(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    with pytest.raises(SchemaError) as exc:
        RowSample({"count": 2, "percent": 50}).run({"in": src})
    assert "not both" in str(exc.value)


def test_asking_for_neither_is_refused(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    with pytest.raises(SchemaError) as exc:
        RowSample({}).run({"in": src})
    assert "No sample size" in str(exc.value)
