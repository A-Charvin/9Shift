"""Tests for ``string.transform`` - the multi-mode text node."""

from __future__ import annotations

import pathlib
from collections.abc import Mapping

import pytest

from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes.read_csv import ReadCsv
from nineshift.engine.nodes.string_transform import StringTransform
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


def _street(src: FeatureTable) -> list[object]:
    """STREET_NAME values in ADDRESS_ID order (1..10)."""
    rows = sorted(_rows(src), key=lambda r: int(str(r["ADDRESS_ID"])))
    return [r["STREET_NAME"] for r in rows]


# -- case ------------------------------------------------------------------


def test_upper(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    out = StringTransform({"field": "CITY", "action": "upper"}).run({"in": src})["out"]
    cities = {r["CITY"] for r in _rows(out)}
    assert "MINNEAPOLIS" in cities and "SAINT PAUL" in cities


def test_lower(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    out = StringTransform({"field": "CITY", "action": "lower"}).run({"in": src})["out"]
    assert {r["CITY"] for r in _rows(out)} >= {"minneapolis", "duluth"}


def test_title_case_handles_spaces_and_hyphens(addresses_csv: pathlib.Path) -> None:
    """No ``initcap`` in DuckDB - title case is built per word from spaces."""
    src = _src(addresses_csv)
    out = StringTransform({"field": "CITY", "action": "title"}).run({"in": src})["out"]
    cities = {r["CITY"] for r in _rows(out)}
    assert "Saint Paul" in cities and "Eden Prairie" in cities
    assert "Brooklyn Park" in cities
    assert _apply("title", "ab-cd ef") == "Ab-cd Ef"


def test_title_first_capitalises_only_the_first_character() -> None:
    """``title`` is every word; ``title_first`` is just the first character.

    This is the one a person usually means by "Title Case" for a name field,
    where capitalising every word would mangle "McDonald" into "Mcdonald".
    """
    assert _apply("title_first", "saint paul") == "Saint paul"
    assert _apply("title_first", "SAINT PAUL") == "SAINT PAUL"
    assert _apply("title_first", "d'IBERVILLE") == "D'IBERVILLE"
    assert _apply("title_first", "123 main st") == "123 main st"


# -- trim ------------------------------------------------------------------


def test_trim_each_end() -> None:
    assert _apply("trim", "  ab  ") == "ab"
    assert _apply("ltrim", "  ab  ") == "ab  "
    assert _apply("rtrim", "  ab  ") == "  ab"


def test_trim_with_an_explicit_character_set() -> None:
    assert _apply("trim", "**ab**", {"characters": "*"}) == "ab"
    assert _apply("ltrim", "xxab", {"characters": "x"}) == "ab"
    assert _apply("rtrim", "abxx", {"characters": "x"}) == "ab"


def _apply(
    action: str, value: str, extra: Mapping[str, object] | None = None
) -> str:
    """Run ``action`` over a one-row stand-in table built from ``value``."""
    params: dict[str, object] = {"field": "probe", "action": action}
    params.update(extra or {})
    return str(_one_row(params, value)["probe"])


def _one_row(params: dict[str, object], value: str) -> dict[str, object]:
    import duckdb

    from nineshift.engine.schema import FieldDef, FieldType, Schema

    con = duckdb.connect()
    rel = con.sql(
        "select " + "'" + value.replace("'", "''") + "'" + " as probe"
    )
    schema = Schema((FieldDef("probe", FieldType.VARCHAR),))
    src = FeatureTable(relation=rel, schema=schema, connection=con)
    out = StringTransform(params).run({"in": src})["out"]
    return _rows(out)[0]


# -- padding ---------------------------------------------------------------


def test_lpad_and_rpad() -> None:
    assert _apply("lpad", "7", {"width": 3, "fill": "0"}) == "007"
    assert _apply("rpad", "7", {"width": 3, "fill": "0"}) == "700"


def test_pad_leaves_a_long_enough_value_alone() -> None:
    """DuckDB's ``lpad``/``rpad`` truncate a too-long value - we guard against it."""
    assert _apply("lpad", "abcdef", {"width": 3, "fill": "0"}) == "abcdef"
    assert _apply("rpad", "abcdef", {"width": 3, "fill": "0"}) == "abcdef"


def test_pad_defaults_to_a_space_fill() -> None:
    assert _apply("lpad", "7", {"width": 3}) == "  7"


def test_pad_keeps_null_as_null() -> None:
    """DuckDB pads a NULL into a width of fill characters - we must not let it."""
    import duckdb

    from nineshift.engine.schema import FieldDef, FieldType, Schema

    con = duckdb.connect()
    rel = con.sql("select NULL as probe")
    schema = Schema((FieldDef("probe", FieldType.VARCHAR),))
    src = FeatureTable(relation=rel, schema=schema, connection=con)
    out = StringTransform({"field": "probe", "action": "lpad", "width": 5}).run(
        {"in": src}
    )["out"]
    assert _rows(out)[0]["probe"] is None


def test_pad_empty_is_optional() -> None:
    """An empty string is padded by default, and left alone when asked."""
    assert _apply("lpad", "", {"width": 3, "fill": "0"}) == "000"
    assert _apply("lpad", "", {"width": 3, "fill": "0", "pad_empty": False}) == ""


def test_pad_width_below_one_is_refused(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringTransform({"field": "CITY", "action": "lpad", "width": 0})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert excinfo.value.field == "width"


def test_pad_needs_a_width(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringTransform({"field": "CITY", "action": "lpad"})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert excinfo.value.hint


# -- replace ---------------------------------------------------------------


def test_replace_literal_case_insensitive_by_default() -> None:
    assert _apply("replace", "Main St", {"find": "st", "replace": "Street"}) == "Main Street"
    # Case-insensitive replaces the matched characters only, leaving the rest.
    assert _apply("replace", "STREET", {"find": "st", "replace": "St"}) == "StREET"


def test_replace_literal_case_sensitive() -> None:
    params = {"find": "st", "replace": "St", "case_sensitive": True}
    assert _apply("replace", "Main St", params) == "Main St"
    assert _apply("replace", "st main", params) == "St main"


def test_replace_treats_metacharacters_literally() -> None:
    """A '.' in the find text must not become a regex wildcard."""
    assert _apply("replace", "St.", {"find": ".", "replace": " DOT "}) == "St DOT "
    assert _apply("replace", "a.c", {"find": ".", "replace": "-"}) == "a-c"


def test_replace_every_occurrence() -> None:
    assert _apply("replace", "aXbXc", {"find": "X", "replace": "-"}) == "a-b-c"


# -- regex replace ---------------------------------------------------------


def test_regex_replace_global_by_default() -> None:
    assert _apply("regex_replace", "a1b22c", {"pattern": r"[0-9]+", "replace": "#"}) == "a#b#c"


def test_regex_replace_first_only_when_not_global() -> None:
    params = {"pattern": r"[0-9]", "replace": "#", "global": False}
    assert _apply("regex_replace", "a1b2", params) == "a#b2"


def test_regex_replace_supports_backreferences() -> None:
    params = {"pattern": r"([0-9]+)-([0-9]+)", "replace": r"\2/\1"}
    assert _apply("regex_replace", "2024-01", params) == "01/2024"


def test_regex_replace_invalid_pattern_fails_loudly_at_run(addresses_csv: pathlib.Path) -> None:
    """The regex engine is DuckDB's, and the run is where it answers.

    ``infer_schema`` cannot see the data, so a bad pattern is not a config
    error there - the run surfaces the engine's own message instead of letting
    one bad row through.
    """
    src = _src(addresses_csv)
    node = StringTransform(
        {"field": "CITY", "action": "regex_replace", "pattern": "([unclosed", "replace": "x"}
    )
    with pytest.raises(Exception) as excinfo:
        node.run({"in": src})["out"].to_arrow()
    assert "unclosed" in str(excinfo.value)


def test_regex_replace_needs_a_pattern_and_replacement(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringTransform({"field": "CITY", "action": "regex_replace", "replace": "x"})
    with pytest.raises(SchemaError):
        node.infer_schema({"in": src.schema})


# -- substring -------------------------------------------------------------


def test_substring_with_start_and_length() -> None:
    params = {"start": 2, "length": 3}
    assert _apply("substring", "abcdef", params) == "bcd"
    assert _apply("substring", "abcde", params) == "bcd"


def test_substring_from_start_to_the_end() -> None:
    assert _apply("substring", "abcdef", {"start": 4}) == "def"


def test_substring_negative_start_counts_from_the_end() -> None:
    assert _apply("substring", "abcdef", {"start": -2}) == "ef"


def test_substring_past_the_end_is_empty() -> None:
    """A shorter value has no character at that position - it comes back empty."""
    assert _one_row({"field": "probe", "action": "substring", "start": 5}, "abc")["probe"] == ""


def test_substring_start_and_length_beyond_the_end_are_clamped() -> None:
    """DuckDB clamps the range: a short value is sliced as far as it goes."""
    assert _one_row({"field": "probe", "action": "substring", "start": 2, "length": 9}, "abcd")[
        "probe"
    ] == "bcd"


def test_substring_zero_length_is_refused(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringTransform(
        {"field": "CITY", "action": "substring", "start": 1, "length": 0}
    )
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert excinfo.value.field == "length"


# -- in place vs new column ------------------------------------------------


def test_in_place_keeps_the_shape(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    out = StringTransform({"field": "CITY", "action": "upper"}).run({"in": src})["out"]
    before = src.schema.get_field("CITY")
    after = out.schema.get_field("CITY")
    assert out.schema.field_names() == src.schema.field_names()
    assert before is not None and after is not None and after.type is before.type


def test_new_target_adds_a_column_and_leaves_the_original(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringTransform(
        {"field": "CITY", "action": "upper", "target": "new", "name": "CITY_UPPER"}
    )
    out = node.run({"in": src})["out"]
    names = out.schema.field_names()
    assert names[-1] == "CITY_UPPER" and "CITY" in names
    rows = _rows(out)
    assert rows[0]["CITY"] == "Minneapolis"
    assert rows[0]["CITY_UPPER"] == "MINNEAPOLIS"


def test_new_target_refuses_a_name_that_exists(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringTransform(
        {"field": "CITY", "action": "upper", "target": "new", "name": "CITY"}
    )
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert excinfo.value.field == "name"


def test_new_target_needs_a_name(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringTransform(
        {"field": "CITY", "action": "upper", "target": "new"}
    )
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert excinfo.value.field == "name"


# -- edge cases ------------------------------------------------------------


def test_editing_a_non_text_column_casts_to_text(addresses_csv: pathlib.Path) -> None:
    """HOUSE_NUM is an integer; trim/upper must edit its printed form."""
    src = _src(addresses_csv)
    out = StringTransform({"field": "HOUSE_NUM", "action": "upper"}).run({"in": src})["out"]
    assert str(_rows(out)[0]["HOUSE_NUM"]) == "100"


def test_unknown_action_is_refused(addresses_csv: pathlib.Path) -> None:
    # The params schema rejects an unknown enum value at construction.
    with pytest.raises(SchemaError):
        StringTransform({"field": "CITY", "action": "shout"})
    _src(addresses_csv)  # the fixture still has to load


def test_unknown_field_is_refused_with_a_hint(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringTransform({"field": "STREET", "action": "upper"})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert excinfo.value.field == "field"
    assert excinfo.value.hint


def test_geometry_column_is_refused(addresses_csv: pathlib.Path) -> None:
    from nineshift.engine.schema import CRS, FieldDef, FieldType, Schema

    src = _src(addresses_csv)
    schema = Schema(
        fields=(FieldDef("geom", FieldType.GEOMETRY, crs=CRS.from_epsg(4326)),),
        geometry_field="geom",
        crs=CRS.from_epsg(4326),
    )
    node = StringTransform({"field": "geom", "action": "upper"})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": schema})
    assert excinfo.value.field == "field"
    assert src is not None


def test_edit_preserves_geometry_and_crs(addresses_csv: pathlib.Path) -> None:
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
    node = StringTransform({"field": "CITY", "action": "upper"})
    out = node.infer_schema({"in": schema})["out"]
    assert out.geometry_field == "geom"
    assert out.crs is not None and out.crs.to_epsg() == 4326


def test_no_input_is_refused() -> None:
    node = StringTransform({"field": "CITY", "action": "upper"})
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({})
    assert excinfo.value.hint


def test_null_values_stay_null(addresses_csv: pathlib.Path) -> None:
    """Rows 1 and 4 have an empty STREET_NAME, which the reader reads as null."""
    src = _src(addresses_csv)
    out = StringTransform({"field": "STREET_NAME", "action": "upper"}).run({"in": src})["out"]
    streets = _street(out)
    assert streets[0] is None and streets[3] is None


def test_node_metadata() -> None:
    assert StringTransform.type_id == "string.transform"
    assert StringTransform.display_name == "Transform Text"
    assert StringTransform.category == "transform"


# -- regex dialect (RE2, engine-spec §15 decision 2) ------------------------


def test_regex_replace_refuses_lookahead_at_configuration(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringTransform(
        {
            "field": "CITY",
            "action": "regex_replace",
            "pattern": "(?=.*a)h",
            "replace": "x",
        }
    )
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert excinfo.value.field == "pattern"
    assert excinfo.value.hint


def test_regex_replace_refuses_backreference_in_pattern(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringTransform(
        {
            "field": "CITY",
            "action": "regex_replace",
            "pattern": "(h)\\1",
            "replace": "x",
        }
    )
    with pytest.raises(SchemaError) as excinfo:
        node.infer_schema({"in": src.schema})
    assert excinfo.value.field == "pattern"


def test_regex_replace_accepts_supported_constructs(addresses_csv: pathlib.Path) -> None:
    src = _src(addresses_csv)
    node = StringTransform(
        {
            "field": "CITY",
            "action": "regex_replace",
            "pattern": "(?i)^[a-m]+$",
            "replace": "x",
        }
    )
    node.infer_schema({"in": src.schema})  # must not raise


def test_regex_replace_accepts_lookahead_chars_inside_a_class(
    addresses_csv: pathlib.Path,
) -> None:
    # [(?=] matches (, ?, = literally: the scanner must not mistake the
    # class contents for a look-ahead construct.
    src = _src(addresses_csv)
    node = StringTransform(
        {
            "field": "CITY",
            "action": "regex_replace",
            "pattern": "[(?=]+",
            "replace": "x",
        }
    )
    node.infer_schema({"in": src.schema})  # must not raise
