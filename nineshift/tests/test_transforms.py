"""Tests for the attribute transforms added in the catalog expansion.

Each transform is checked on the same contract the engine promises everywhere:
``infer_schema`` is pure and total (every output port yields a schema or a
hinted ``SchemaError``), it is symmetric with ``run``, and it either preserves
the spatial metadata or changes it on purpose.
"""

from __future__ import annotations

import pathlib

import pytest

from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes import (
    CastField,
    DedupeRows,
    ReadCsv,
    ReplaceText,
    SelectFields,
    SortRows,
)
from nineshift.engine.peek_cache import clear_peek_cache
from nineshift.engine.schema import FieldType, SchemaError


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def _plain(addresses_csv: pathlib.Path) -> FeatureTable:
    """The fixture as a plain table (no geometry)."""
    return ReadCsv({"path": str(addresses_csv)}).run({})["out"]


def _spatial(addresses_csv: pathlib.Path) -> FeatureTable:
    """The fixture promoted to points via X/Y, so geometry tests have a column."""
    return ReadCsv(
        {
            "path": str(addresses_csv),
            "x_field": "LONGITUDE",
            "y_field": "LATITUDE",
            "source_crs": 4326,
        }
    ).run({})["out"]


# -- field.select ---------------------------------------------------------- #


def test_select_keep_reorders_and_drops(addresses_csv: pathlib.Path) -> None:
    src = _plain(addresses_csv)
    node = SelectFields({"mode": "keep", "fields": ["CITY", "ADDRESS_ID"]})
    out = node.infer_schema({"in": src.schema})["out"]
    assert out.field_names() == ["CITY", "ADDRESS_ID"]

    table = node.run({"in": src})["out"]
    assert table.columns() == ["CITY", "ADDRESS_ID"]
    assert table.count() == 10


def test_select_drop_removes_listed(addresses_csv: pathlib.Path) -> None:
    src = _plain(addresses_csv)
    node = SelectFields({"mode": "drop", "fields": ["LATITUDE", "LONGITUDE"]})
    out = node.infer_schema({"in": src.schema})["out"]
    assert "LATITUDE" not in out.field_names()
    assert "LONGITUDE" not in out.field_names()
    assert "ADDRESS_ID" in out.field_names()


def test_select_unknown_field_is_a_hinted_error(addresses_csv: pathlib.Path) -> None:
    src = _plain(addresses_csv)
    node = SelectFields({"fields": ["CIYT"]})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert excinfo.value.hint and "CITY" in excinfo.value.hint


def test_select_keeps_geometry_when_its_column_survives(addresses_csv: pathlib.Path) -> None:
    src = _spatial(addresses_csv)
    node = SelectFields({"mode": "keep", "fields": ["ADDRESS_ID", "geometry"]})
    out = node.infer_schema({"in": src.schema})["out"]
    assert out.geometry_field == "geometry"
    assert out.crs is not None and out.crs.to_epsg() == 4326


def test_select_drops_geometry_when_its_column_is_dropped(addresses_csv: pathlib.Path) -> None:
    src = _spatial(addresses_csv)
    node = SelectFields({"mode": "drop", "fields": ["geometry"]})
    out = node.infer_schema({"in": src.schema})["out"]
    assert out.geometry_field is None
    assert out.crs is None




# -- field.cast ------------------------------------------------------------ #


def test_cast_retypes_a_column(addresses_csv: pathlib.Path) -> None:
    src = _plain(addresses_csv)
    node = CastField({"field": "ADDRESS_ID", "type": "varchar"})
    out = node.infer_schema({"in": src.schema})["out"]
    field = out.get_field("ADDRESS_ID")
    assert field is not None and field.type is FieldType.VARCHAR

    table = node.run({"in": src})["out"]
    # Values come back as text now.
    vals = _column(table, "ADDRESS_ID")
    assert all(isinstance(v, str) for v in vals)


def test_cast_unknown_field_is_a_hinted_error(addresses_csv: pathlib.Path) -> None:
    src = _plain(addresses_csv)
    node = CastField({"field": "CIYT", "type": "varchar"})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert excinfo.value.hint and "CITY" in excinfo.value.hint


def test_cast_geometry_to_number_is_refused(addresses_csv: pathlib.Path) -> None:
    src = _spatial(addresses_csv)
    node = CastField({"field": "geometry", "type": "integer"})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert excinfo.value.hint


# -- row.sort -------------------------------------------------------------- #


def test_sort_orders_rows(addresses_csv: pathlib.Path) -> None:
    src = _plain(addresses_csv)
    node = SortRows({"sort": [{"field": "ADDRESS_ID", "ascending": False}]})
    table = node.run({"in": src})["out"]
    # Fetch straight from the node's own ordered relation (re-wrapping in a
    # subquery could drop the ORDER BY, since SQL does not promise otherwise).
    idx = table.columns().index("ADDRESS_ID")
    ordered = [row[idx] for row in table.relation.fetchall()]
    assert ordered == sorted(ordered, reverse=True)
    assert ordered[0] == max(ordered)


def test_sort_unknown_field_is_a_hinted_error(addresses_csv: pathlib.Path) -> None:
    src = _plain(addresses_csv)
    node = SortRows({"sort": [{"field": "CIYT"}]})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert excinfo.value.hint and "CITY" in excinfo.value.hint


# -- row.dedupe ------------------------------------------------------------ #


def test_dedupe_on_a_key_keeps_first_per_key(addresses_csv: pathlib.Path) -> None:
    src = _plain(addresses_csv)
    node = DedupeRows({"columns": ["CITY"]})
    table = node.run({"in": src})["out"]
    # One row per distinct city survives (Minneapolis appears twice in the fixture).
    cities = _column(table, "CITY")
    assert len(cities) == len(set(cities))


def test_dedupe_whole_row_when_no_key(addresses_csv: pathlib.Path) -> None:
    src = _plain(addresses_csv)
    node = DedupeRows({})
    table = node.run({"in": src})["out"]
    # All fixture rows are distinct, so nothing is dropped.
    assert table.count() == src.count()


def test_dedupe_unknown_key_is_a_hinted_error(addresses_csv: pathlib.Path) -> None:
    src = _plain(addresses_csv)
    node = DedupeRows({"columns": ["CIYT"]})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert excinfo.value.hint and "CITY" in excinfo.value.hint


# -- field.replace --------------------------------------------------------- #


def test_replace_is_case_insensitive_by_default(addresses_csv: pathlib.Path) -> None:
    src = _plain(addresses_csv)
    node = ReplaceText({"field": "STREET_NAME", "find": "main st", "replace": "MAIN ST"})
    table = node.run({"in": src})["out"]
    vals = [v for v in _column(table, "STREET_NAME") if v]
    # Every "Main St" (any case) becomes the upper-case replacement.
    assert any(v == "MAIN ST" for v in vals)


def test_replace_case_sensitive_leaves_other_case_alone(addresses_csv: pathlib.Path) -> None:
    src = _plain(addresses_csv)
    node = ReplaceText(
        {"field": "STREET_NAME", "find": "Main", "replace": "MAIN", "case_sensitive": True}
    )
    table = node.run({"in": src})["out"]
    vals = _column(table, "STREET_NAME")
    # A case-sensitive find of "Main" hits the "Main St" rows, not any "main" rows.
    assert any("MAIN" in str(v) for v in vals)


def test_replace_on_non_text_is_refused(addresses_csv: pathlib.Path) -> None:
    src = _plain(addresses_csv)
    node = ReplaceText({"field": "LATITUDE", "find": "4", "replace": "5"})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert (excinfo.value.hint or "").lower().find("text") >= 0


def test_replace_unknown_field_is_a_hinted_error(addresses_csv: pathlib.Path) -> None:
    src = _plain(addresses_csv)
    node = ReplaceText({"field": "CIYT", "find": "a", "replace": "b"})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert excinfo.value.hint and "CITY" in excinfo.value.hint


# -- helpers --------------------------------------------------------------- #


def _column(table: FeatureTable, name: str) -> list[object]:
    rows = table.connection.sql(
        f"SELECT {_quote(name)} FROM ({_as_subquery(table)})"
    ).fetchall()
    return [r[0] for r in rows]


def _as_subquery(table: FeatureTable) -> str:
    """Register ``table`` and return a subquery string referencing its view."""
    import uuid

    alias = f"_t_{uuid.uuid4().hex[:8]}"
    table.connection.register(alias, table.relation)
    return f"SELECT * FROM {alias}"


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'
