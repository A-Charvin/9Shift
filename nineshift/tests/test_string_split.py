"""Tests for ``string.split`` and ``string.concat`` - the shape-changing strings."""

from __future__ import annotations

import pathlib

import pytest

from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes.read_csv import ReadCsv
from nineshift.engine.nodes.string_split import StringConcat, StringSplit
from nineshift.engine.peek_cache import clear_peek_cache
from nineshift.engine.schema import SchemaError


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def _src(addresses_csv: pathlib.Path) -> FeatureTable:
    return ReadCsv({"path": str(addresses_csv)}).run({})["out"]


def _rows(table: FeatureTable) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = table.to_arrow().to_pylist()
    return rows


def _split_values(value: str, delimiter: str) -> list[str]:
    """Split ``value`` on ``delimiter`` and return the parts, sorted.

    One row in, one part column out. SQL does not promise the order the parts
    come back in, so the helper sorts them; the parts themselves are what the
    test is about, not their sequence.
    """
    import duckdb

    from nineshift.engine.schema import FieldDef, FieldType, Schema

    con = duckdb.connect()
    rel = con.sql("select '" + value.replace("'", "''") + "' as probe")
    schema = Schema((FieldDef("probe", FieldType.VARCHAR),))
    src = FeatureTable(relation=rel, schema=schema, connection=con)
    node = StringSplit(
        {"field": "probe", "delimiter": delimiter, "names": ["part"]}
    )
    out = node.run({"in": src})["out"]
    return sorted(str(r["part"]) for r in _rows(out))


# -- string.split: delimiter ---------------------------------------------


def test_split_by_delimiter_fans_rows_out(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringSplit({"field": "STREET_NAME", "delimiter": " ", "names": ["WORD"]})
    out = node.run({"in": src})["out"]

    rows = [r for r in _rows(out) if r["ADDRESS_ID"] == 2]
    # Parts are unordered in SQL; the set is what matters.
    assert sorted(str(r["WORD"]) for r in rows) == ["Main", "St"]


def test_split_count_matches_delimiters(addresses_csv: pathlib.Path) -> None:
    """10 rows; three cities have a space, so the split yields 13 rows."""
    src = _src(addresses_csv)
    node = StringSplit({"field": "CITY", "delimiter": " ", "names": ["WORD"]})
    out = node.run({"in": src})["out"]

    assert out.count() == 13


def test_split_keeps_every_row_when_the_value_is_null(addresses_csv: pathlib.Path) -> None:
    """STREET_NAME is NULL on rows 1 and 4; those rows must survive as one row."""
    src = _src(addresses_csv)
    node = StringSplit({"field": "STREET_NAME", "delimiter": " ", "names": ["WORD"]})
    out = node.run({"in": src})["out"]

    rows = _rows(out)
    # Rows 1 and 4 each contribute exactly one row (a NULL part), not zero.
    for address_id in (1, 4):
        matching = [r for r in rows if r["ADDRESS_ID"] == address_id]
        assert len(matching) == 1
        assert matching[0]["WORD"] is None


def test_split_keeps_empty_parts() -> None:
    """``a,,c`` splits to ``['a', '', 'c']`` - the empty middle part is kept.

    The vendor drops empty parts only when asked; keeping them by default means
    a positional split keeps later fields lined up.
    """
    assert _split_values("a,,c", ",") == ["", "a", "c"]
    # A leading and a trailing separator bracket an empty part on each side.
    assert _split_values(",a,", ",") == ["", "", "a"]
    # Two separators in a row are an empty part between them.
    assert _split_values("a,,,b", ",") == ["", "", "a", "b"]


def test_split_preserves_geometry_by_default(addresses_csv: pathlib.Path) -> None:
    """A split replicates a row, so its geometry replicates with it."""
    from nineshift.engine.schema import CRS, FieldDef, FieldType, Schema

    src = _src(addresses_csv)
    schema = Schema(
        fields=(
            *src.schema.fields,
            FieldDef("geom", FieldType.GEOMETRY, crs=CRS.from_epsg(4326)),
        ),
        geometry_field="geom",
        crs=CRS.from_epsg(4326),
    )
    node = StringSplit({"field": "CITY", "delimiter": " ", "names": ["WORD"]})
    out = node.infer_schema({"in": schema})["out"]
    assert out.geometry_field == "geom"
    assert out.crs is not None and out.crs.to_epsg() == 4326
    assert out.row_count is None  # a split changes the row count; it is unknown


def test_split_drops_the_source_by_default(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringSplit({"field": "CITY", "delimiter": " ", "names": ["WORD"]})
    out = node.run({"in": src})["out"]
    assert "CITY" not in out.schema.field_names()
    assert "WORD" in out.schema.field_names()


def test_split_can_keep_the_source(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringSplit(
        {"field": "CITY", "delimiter": " ", "names": ["WORD"], "drop_source": False}
    )
    out = node.run({"in": src})["out"]
    assert "CITY" in out.schema.field_names()
    assert "WORD" in out.schema.field_names()


def test_split_default_name_is_field_part(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringSplit({"field": "CITY", "delimiter": " "})
    out = node.run({"in": src})["out"]
    assert "CITY_part" in out.schema.field_names()


def test_split_empty_delimiter_is_refused(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringSplit({"field": "CITY", "delimiter": "", "names": ["W"]})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert excinfo.value.field == "delimiter"


def test_split_unknown_field_is_refused_with_a_hint(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringSplit({"field": "CITYY", "delimiter": " "})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert excinfo.value.hint


# -- string.split: fixed widths -------------------------------------------


def test_split_by_widths(addresses_csv: pathlib.Path) -> None:
    """A fixed-width field becomes one column per slice, one row per input row."""
    src = _src(addresses_csv)
    node = StringSplit({"field": "STREET_NAME", "mode": "widths", "widths": [3, 3]})
    out = node.run({"in": src})["out"]

    names = out.schema.field_names()
    assert "STREET_NAME_1" in names and "STREET_NAME_2" in names
    assert out.count() == src.count()


def test_split_by_widths_with_names(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringSplit(
        {
            "field": "STREET_NAME",
            "mode": "widths",
            "widths": [3, 3],
            "names": ["A", "B"],
        }
    )
    out = node.run({"in": src})["out"]
    assert "A" in out.schema.field_names() and "B" in out.schema.field_names()
    rows = {r["ADDRESS_ID"]: r for r in _rows(out)}
    # "Main St" -> "Mai" + "n S"
    assert rows[2]["A"] == "Mai" and rows[2]["B"] == "n S"


def test_split_widths_names_must_match_width_count(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringSplit(
        {"field": "STREET_NAME", "mode": "widths", "widths": [3, 3], "names": ["A"]}
    )
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert excinfo.value.field == "names"


def test_split_widths_needs_widths(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringSplit({"field": "STREET_NAME", "mode": "widths"})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert excinfo.value.field == "widths"


def test_split_width_below_one_is_refused(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringSplit({"field": "STREET_NAME", "mode": "widths", "widths": [0, 3]})
    with pytest.raises(SchemaError):
        node.infer_schema({"in": src.schema})


def test_split_name_collision_is_refused(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringSplit(
        {"field": "CITY", "delimiter": " ", "names": ["STATE"]}
    )
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert excinfo.value.field == "names"


def test_split_no_input_is_refused() -> None:
    node = StringSplit({"field": "CITY", "delimiter": " "})
    with pytest.raises(SchemaError):
        node.infer_schema({})


# -- string.concat ---------------------------------------------------------


def test_concat_joins_columns(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringConcat(
        {"fields": ["HOUSE_NUM", "STREET_NAME"], "name": "ADDR", "separator": " "}
    )
    out = node.run({"in": src})["out"]

    rows = {r["ADDRESS_ID"]: r for r in _rows(out)}
    assert rows[2]["ADDR"] == "200 Main St"
    # concat_ws skips a NULL part and its separator, so "100" + "" joins to
    # "100" rather than leaving a trailing space.
    assert rows[1]["ADDR"] == "100"
    assert "ADDR" in out.schema.field_names()
    assert out.count() == src.count()


def test_concat_with_no_separator_glues_parts(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringConcat({"fields": ["STATE", "HOUSE_NUM"], "name": "CODE"})
    out = node.run({"in": src})["out"]
    rows = {r["ADDRESS_ID"]: r for r in _rows(out)}
    assert rows[2]["CODE"] == "MN200"


def test_concat_accepts_a_literal_between_columns(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringConcat(
        {"fields": ["HOUSE_NUM", " - ", "STREET_NAME"], "name": "ADDR"}
    )
    out = node.run({"in": src})["out"]
    rows = {r["ADDRESS_ID"]: r for r in _rows(out)}
    assert rows[2]["ADDR"] == "200 - Main St"


def test_concat_in_place_overwrites_the_first_field(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringConcat(
        {
            "fields": ["HOUSE_NUM", "STREET_NAME"],
            "name": "IGNORED",
            "separator": " ",
            "target": "in_place",
        }
    )
    out = node.run({"in": src})["out"]

    names = out.schema.field_names()
    assert "IGNORED" not in names
    house = out.schema.get_field("HOUSE_NUM")
    assert house is not None and house.type.value == "varchar"
    rows = {r["ADDRESS_ID"]: r for r in _rows(out)}
    assert rows[2]["HOUSE_NUM"] == "200 Main St"


def test_concat_refuses_a_name_that_exists(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringConcat({"fields": ["STATE", "HOUSE_NUM"], "name": "CITY"})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert excinfo.value.field == "name"


def test_concat_needs_fields(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringConcat({"fields": [], "name": "X"})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert excinfo.value.field == "fields"


def test_concat_needs_a_name(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringConcat({"fields": ["STATE"], "name": "  "})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert excinfo.value.field == "name"


def test_concat_refuses_when_nothing_names_a_column(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringConcat({"fields": ["just", "a", "literal"], "name": "X"})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert excinfo.value.field == "fields"


def test_concat_refuses_a_typo_rather_than_joining_it_as_text(
    addresses_csv: pathlib.Path,
) -> None:
    """A near-miss column name is a mistake, not a constant."""
    src = _src(addresses_csv)
    node = StringConcat({"fields": ["HOUSE_NUM", "STREET_NAM"], "name": "X"})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert "STREET_NAME" in str(excinfo.value)


def test_concat_casts_a_number_to_text(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringConcat(
        {"fields": ["STATE", "HOUSE_NUM"], "name": "S", "separator": "-"}
    )
    out = node.run({"in": src})["out"]
    rows = {r["ADDRESS_ID"]: r for r in _rows(out)}
    assert rows[1]["S"] == "MN-100"


def test_concat_preserves_geometry(addresses_csv: pathlib.Path) -> None:
    from nineshift.engine.schema import CRS, FieldDef, FieldType, Schema

    src = _src(addresses_csv)
    schema = Schema(
        fields=(
            *src.schema.fields,
            FieldDef("geom", FieldType.GEOMETRY, crs=CRS.from_epsg(4326)),
        ),
        geometry_field="geom",
        crs=CRS.from_epsg(4326),
    )
    node = StringConcat({"fields": ["STATE", "HOUSE_NUM"], "name": "S"})
    out = node.infer_schema({"in": schema})["out"]
    assert out.geometry_field == "geom"


def test_concat_no_input_is_refused() -> None:
    node = StringConcat({"fields": ["A"], "name": "B"})
    with pytest.raises(SchemaError):
        node.infer_schema({})


# -- contract --------------------------------------------------------------


def test_node_metadata() -> None:
    assert StringSplit.type_id == "string.split"
    assert StringSplit.display_name == "Split Text"
    assert StringConcat.type_id == "string.concat"
    assert StringConcat.display_name == "Join Text"
    assert StringSplit.category == "transform" and StringConcat.category == "transform"
