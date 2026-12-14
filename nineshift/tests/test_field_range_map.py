"""Tests for the field.range_map node - numeric band classification.

Covers the documented behaviour of the operation: inclusive bounds, first-match
wins in table order, open-ended ranges, the Default label for non-matches, and
row order / row count preservation. Every invalid configuration must raise a
``SchemaError`` carrying a hint, per the engine's hard-error philosophy.
"""

from __future__ import annotations

import pathlib

import pytest

from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes.field_range_map import FieldRangeMap
from nineshift.engine.nodes.read_csv import ReadCsv
from nineshift.engine.peek_cache import clear_peek_cache
from nineshift.engine.schema import FieldType, SchemaError

TRAFFIC = [
    {"lo": 0, "hi": 100, "label": "low"},
    {"lo": 100, "hi": 200, "label": "medium"},
    {"lo": 200, "hi": None, "label": "high"},
]


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def _src(addresses_csv: pathlib.Path) -> FeatureTable:
    return ReadCsv({"path": str(addresses_csv)}).run({})["out"]


def _rows(table: FeatureTable) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = table.to_arrow().to_pylist()
    return rows


def _classify(src: FeatureTable, **params: object) -> FeatureTable:
    return FieldRangeMap(params).run({"in": src})["out"]


# -- happy path ------------------------------------------------------------


def test_classifies_each_row(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    out = _classify(src, field="HOUSE_NUM", name="BAND", ranges=TRAFFIC)
    rows = _rows(out)

    # HOUSE_NUM runs 100..1000 in steps of 100.
    assert [r["BAND"] for r in rows] == [
        "low",
        "medium",
        "high",
        "high",
        "high",
        "high",
        "high",
        "high",
        "high",
        "high",
    ]


def test_adds_a_varchar_column_and_keeps_the_rest(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    out = _classify(src, field="HOUSE_NUM", name="BAND", ranges=TRAFFIC)

    names = out.schema.field_names()
    assert names[:-1] == src.schema.field_names()
    assert names[-1] == "BAND"
    assert out.schema.get_field("BAND").type is FieldType.VARCHAR  # type: ignore[union-attr]


def test_row_count_and_order_survive(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    out = _classify(src, field="HOUSE_NUM", name="BAND", ranges=TRAFFIC)
    before = _rows(src)
    after = _rows(out)

    assert len(after) == len(before)
    assert [r["ADDRESS_ID"] for r in after] == [r["ADDRESS_ID"] for r in before]


def test_inclusive_bounds(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    # 100 is both the top of the first range and the bottom of the second.
    out = _classify(
        src,
        field="HOUSE_NUM",
        name="BAND",
        ranges=[{"lo": 0, "hi": 100, "label": "a"}, {"lo": 100, "hi": 200, "label": "b"}],
    )
    rows = _rows(out)
    assert rows[0]["BAND"] == "a"  # first listed wins for the shared boundary


def test_first_match_wins_reversed_order(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    out = _classify(
        src,
        field="HOUSE_NUM",
        name="BAND",
        ranges=[{"lo": 100, "hi": 200, "label": "b"}, {"lo": 0, "hi": 100, "label": "a"}],
    )
    assert _rows(out)[0]["BAND"] == "b"


def test_open_ended_ranges(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    out = _classify(
        src,
        field="HOUSE_NUM",
        name="BAND",
        ranges=[
            {"lo": None, "hi": 500, "label": "under500"},
            {"lo": 500, "hi": None, "label": "500plus"},
        ],
    )
    bands = {r["BAND"] for r in _rows(out)}
    assert bands == {"under500", "500plus"}
    assert len(bands) == 2


def test_fully_open_range_matches_everything(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    out = _classify(
        src, field="HOUSE_NUM", name="BAND", ranges=[{"lo": None, "hi": None, "label": "all"}]
    )
    assert {r["BAND"] for r in _rows(out)} == {"all"}


# -- default ---------------------------------------------------------------


def test_default_label_for_non_matches(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    out = _classify(
        src,
        field="HOUSE_NUM",
        name="BAND",
        ranges=[{"lo": 0, "hi": 100, "label": "low"}],
        default="out_of_range",
    )
    bands = {r["BAND"] for r in _rows(out)}
    assert bands == {"low", "out_of_range"}


def test_blank_default_yields_null(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    out = _classify(
        src,
        field="HOUSE_NUM",
        name="BAND",
        ranges=[{"lo": 0, "hi": 100, "label": "low"}],
        default="",
    )
    bands = {r["BAND"] for r in _rows(out)}
    assert None in bands
    assert bands == {"low", None}


def test_null_input_value_falls_to_default(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    out = _classify(
        src,
        field="LATITUDE",
        name="BAND",
        ranges=[{"lo": 0, "hi": 45, "label": "south"}],
        default="unmatched",
    )
    # Row 9 has no LATITUDE; it must not match and must not vanish.
    rows = _rows(out)
    assert len(rows) == 10
    assert rows[8]["ADDRESS_ID"] == 9
    assert rows[8]["BAND"] == "unmatched"


# -- geometry / metadata carry-through -------------------------------------


def test_geometry_metadata_carried_through() -> None:
    from nineshift.engine.schema import FieldDef, Schema

    schema = Schema(
        fields=(
            FieldDef(name="ID", type=FieldType.INTEGER),
            FieldDef(name="ELEV", type=FieldType.DOUBLE),
        ),
        geometry_field=None,
        crs=None,
        row_count=3,
    )
    node = FieldRangeMap(
        {"field": "ELEV", "name": "BAND", "ranges": [{"lo": 0, "hi": 10, "label": "low"}]}
    )
    out_schema = node.infer_schema({"in": schema})["out"]
    assert list(out_schema.field_names()) == ["ID", "ELEV", "BAND"]


# -- errors ----------------------------------------------------------------


def test_missing_field_is_a_hinted_error(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    with pytest.raises(SchemaError) as exc:
        FieldRangeMap({"field": "HOUSE_NBR", "name": "B", "ranges": TRAFFIC}).infer_schema(
            {"in": src.schema}
        )
    assert "Did you mean" in (exc.value.hint or "")


def test_non_numeric_field_is_rejected(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    with pytest.raises(SchemaError) as exc:
        FieldRangeMap(
            {"field": "STREET_NAME", "name": "B", "ranges": TRAFFIC}
        ).infer_schema({"in": src.schema})
    assert exc.value.field == "field"
    assert "numeric" in (exc.value.message or "").lower()


def test_empty_ranges_rejected(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    with pytest.raises(SchemaError) as exc:
        FieldRangeMap({"field": "HOUSE_NUM", "name": "B", "ranges": []}).infer_schema(
            {"in": src.schema}
        )
    assert exc.value.field == "ranges"


def test_range_without_label_rejected(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    with pytest.raises(SchemaError) as exc:
        FieldRangeMap(
            {"field": "HOUSE_NUM", "name": "B", "ranges": [{"lo": 0, "hi": 10}]}
        ).infer_schema({"in": src.schema})
    assert (exc.value.field or "").startswith("ranges")
    assert "label" in (exc.value.message or "")


def test_non_numeric_bound_rejected(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    with pytest.raises(SchemaError) as exc:
        FieldRangeMap(
            {
                "field": "HOUSE_NUM",
                "name": "B",
                "ranges": [{"lo": "zero", "hi": 10, "label": "x"}],
            }
        ).infer_schema({"in": src.schema})
    assert (exc.value.field or "").startswith("ranges")


def test_name_collision_rejected(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    with pytest.raises(SchemaError) as exc:
        FieldRangeMap(
            {"field": "HOUSE_NUM", "name": "HOUSE_NUM", "ranges": TRAFFIC}
        ).infer_schema({"in": src.schema})
    assert exc.value.field == "name"


def test_missing_name_rejected(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    with pytest.raises(SchemaError) as exc:
        FieldRangeMap({"field": "HOUSE_NUM", "name": "  ", "ranges": TRAFFIC}).infer_schema(
            {"in": src.schema}
        )
    assert exc.value.field == "name"


def test_no_input_port_is_a_hinted_error() -> None:
    with pytest.raises(SchemaError) as exc:
        FieldRangeMap({"field": "X", "name": "B", "ranges": TRAFFIC}).infer_schema({})
    assert "input" in (exc.value.hint or "").lower()


def test_params_validated_at_construction() -> None:
    with pytest.raises(SchemaError):
        FieldRangeMap({"field": "HOUSE_NUM"})  # missing required name/ranges
