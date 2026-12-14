"""Tests for the consolidated attribute node (engine-spec §14)."""

from __future__ import annotations

import pathlib

import pytest

from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes.attribute_manage import AttributeManage
from nineshift.engine.nodes.read_csv import ReadCsv
from nineshift.engine.peek_cache import clear_peek_cache
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def _src(addresses_csv: pathlib.Path) -> FeatureTable:
    return ReadCsv({"path": str(addresses_csv)}).run({})["out"]


def _rows(table: FeatureTable) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = table.to_arrow().to_pylist()
    return rows


def _type_of(table: FeatureTable, name: str) -> FieldType:
    found = table.schema.get_field(name)
    assert found is not None
    return found.type


def test_set_value_in_place(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeManage({"rows": [{"input": "CITY", "output": "CITY", "value": "Portland"}]})
    out = node.run({"in": src})["out"]
    assert {row["CITY"] for row in _rows(out)} == {"Portland"}
    assert out.schema.field_names() == src.schema.field_names()


def test_create_a_new_column_from_a_constant(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeManage({"rows": [{"output": "TILE", "value": "A1"}]})
    out = node.run({"in": src})["out"]
    assert _type_of(out, "TILE") is FieldType.VARCHAR
    assert {row["TILE"] for row in _rows(out)} == {"A1"}


def test_create_infers_the_type_from_the_constant(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeManage({"rows": [{"output": "COUNT", "value": 7}]})
    out = node.run({"in": src})["out"]
    assert _type_of(out, "COUNT") is FieldType.INTEGER


def test_rename_then_value_in_one_table(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeManage(
        {
            "rows": [
                {"input": "CITY", "output": "TOWN"},
                {"input": "TOWN", "output": "TOWN", "value": "Gresham"},
            ]
        }
    )
    out = node.run({"in": src})["out"]
    assert "CITY" not in out.schema.field_names()
    assert {row["TOWN"] for row in _rows(out)} == {"Gresham"}


def test_remove_a_column(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeManage({"rows": [{"input": "STATE"}]})
    out = node.run({"in": src})["out"]
    assert "STATE" not in out.schema.field_names()


def test_set_default_value_creates_an_absent_column(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeManage(
        {
            "rows": [
                {
                    "input": "MAILING_CITY",
                    "output": "MAILING_CITY",
                    "value": "Unknown",
                    "action": "set_default_value",
                }
            ]
        }
    )
    out = node.run({"in": src})["out"]
    assert {row["MAILING_CITY"] for row in _rows(out)} == {"Unknown"}


def test_type_is_applied_even_when_the_action_is_a_no_op(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeManage(
        {"rows": [{"input": "HOUSE_NUM", "output": "HOUSE_NUM", "type": "varchar"}]}
    )
    out = node.run({"in": src})["out"]
    assert _type_of(out, "HOUSE_NUM") is FieldType.VARCHAR


def test_an_unknown_input_column_is_a_fixable_error(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeManage({"rows": [{"input": "CITYY", "output": "CITYY"}]})
    with pytest.raises(SchemaError) as exc:
        node.run({"in": src})
    assert exc.value.hint is not None
    assert "CITY" in exc.value.hint


def test_removing_the_geometry_column_is_refused() -> None:
    schema = Schema(
        (FieldDef("id", FieldType.INTEGER), FieldDef("geom", FieldType.GEOMETRY)),
        geometry_field="geom",
    )
    node = AttributeManage({"rows": [{"input": "geom"}]})
    with pytest.raises(SchemaError) as exc:
        node.infer_schema({"in": schema})
    assert "geometry" in str(exc.value).lower()


def test_removing_every_column_is_refused(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    names = src.schema.field_names()
    node = AttributeManage({"rows": [{"input": n} for n in names]})
    with pytest.raises(SchemaError):
        node.infer_schema({"in": src.schema})


def test_an_expression_value_compiles(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeManage(
        {"rows": [{"output": "UPPER_CITY", "value": "@UpperCase(CITY)"}]}
    )
    out = node.run({"in": src})["out"]
    rows = _rows(out)
    assert all(row["UPPER_CITY"] == str(row["CITY"]).upper() for row in rows)


def test_a_blank_row_does_nothing(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeManage(
        {"rows": [{"input": "", "output": ""}, {"input": "CITY", "output": "CITY"}]}
    )
    out = node.run({"in": src})["out"]
    assert out.schema.field_names() == src.schema.field_names()


def test_the_node_can_opt_out_of_infinite_and_nan(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    rows = [{"output": "RATIO", "value": "@Div(1, 0)"}]
    default = AttributeManage({"rows": rows}).run({"in": src})["out"]
    opted_out = AttributeManage({"rows": rows, "null_on_error": True}).run(
        {"in": src}
    )["out"]
    assert all(row["RATIO"] == float("inf") for row in _rows(default))
    assert all(row["RATIO"] is None for row in _rows(opted_out))


def test_expression_value_typo_is_caught_at_infer(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = AttributeManage(
        {
            "rows": [
                {
                    "output": "FULL",
                    "value": {
                        "kind": "expression",
                        "source": "HOUSE_NUB || ' ' || STREET_NAME",
                    },
                }
            ]
        }
    )
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert excinfo.value.hint


def test_expression_value_validates_against_evolved_schema(
    addresses_csv: pathlib.Path,
) -> None:
    # After CITY is renamed to TOWN, the expression may use the new name.
    src = _src(addresses_csv)
    node = AttributeManage(
        {
            "rows": [
                {"input": "CITY", "output": "TOWN"},
                {
                    "output": "LABEL",
                    "value": {"kind": "expression", "source": "TOWN || '!'"},
                },
            ]
        }
    )
    node.infer_schema({"in": src.schema})  # must not raise


def test_expression_value_with_parameter_is_not_judged_at_infer(
    addresses_csv: pathlib.Path,
) -> None:
    # $(Param) binds at run time, so inference must not reject the row.
    src = _src(addresses_csv)
    node = AttributeManage(
        {
            "rows": [
                {
                    "output": "X",
                    "value": {"kind": "expression", "source": "'$(Suffix)'"},
                }
            ]
        }
    )
    node.infer_schema({"in": src.schema})  # must not raise
