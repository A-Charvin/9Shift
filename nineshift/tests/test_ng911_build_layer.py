"""Tests for ``ng911.build_layer`` - schema skeleton + mapping projection."""

from __future__ import annotations

import pathlib

import pytest

from nineshift.backends import DuckDBBackend
from nineshift.engine.model import FeatureTable
from nineshift.engine.ng911_schema_data import DOMAINS, ca_fields
from nineshift.engine.nodes.ng911_build_layer import BuildNg911Layer
from nineshift.engine.nodes.ng911_parse_address import Ng911ParseAddress
from nineshift.engine.nodes.read_geojson import ReadGeojson
from nineshift.engine.peek_cache import clear_peek_cache
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def _rows(table: FeatureTable) -> list[dict[str, object]]:
    typed: list[dict[str, object]] = table.to_arrow().to_pylist()
    return typed


def _src() -> FeatureTable:
    backend = DuckDBBackend.create()
    rel = backend.sql(
        "SELECT * FROM (VALUES "
        "('123', 'Main', 'St', 'N.', '55'), "
        "('45', 'King', 'Ave', 'S.', '56')"
        ") AS t(num, body, suff, dir, local_id)"
    )
    return FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema(
            tuple(
                FieldDef(n, FieldType.VARCHAR)
                for n in ("num", "body", "suff", "dir", "local_id")
            )
        ),
        backend=backend,
    )


def _mappings() -> list[dict[str, object]]:
    return [
        {"target": "DiscrpAgID", "op": "constant", "constant": "example.gov"},
        {"target": "DateUpdate", "op": "constant", "constant": "2026-01-01 00:00:00"},
        {"target": "NGUID", "sources": ["local_id"]},
        {"target": "Country", "op": "constant", "constant": "CA"},
        {"target": "A1", "op": "constant", "constant": "ON"},
        {"target": "Add_Number", "sources": ["num"]},
        {"target": "St_Name", "op": "concat", "sources": ["body", "suff"], "separator": " "},
        {
            "target": "St_PreDir",
            "sources": ["dir"],
            "value_map": {"N.": "North", "N": "North", "S.": "South", "S": "South"},
        },
    ]


def test_build_ssap_skeleton_and_ops() -> None:
    node = BuildNg911Layer(
        {"layer": "SiteStructureAddressPoint", "mappings": _mappings()}
    )
    out = node.run({"in": _src()})["out"]
    expected = [f[0] for f in ca_fields("SiteStructureAddressPoint")]
    assert out.schema.field_names() == expected
    rows = _rows(out)
    assert rows[0]["Add_Number"] == 123
    assert rows[0]["St_Name"] == "Main St"
    assert rows[0]["St_PreDir"] == "North"
    assert rows[1]["St_PreDir"] == "South"
    assert rows[0]["DiscrpAgID"] == "example.gov"
    assert rows[0]["Country"] == "CA"
    assert rows[0]["Site"] is None  # unmapped optional ships present-but-empty
    add_number = out.schema.get_field("Add_Number")
    assert add_number is not None and add_number.type is FieldType.INTEGER


def test_blank_copy_row_for_required_counts_as_unmapped() -> None:
    mappings = [m for m in _mappings() if m["target"] != "A1"]
    mappings.append({"target": "A1", "op": "copy", "sources": []})
    node = BuildNg911Layer({"layer": "SiteStructureAddressPoint", "mappings": mappings})
    with pytest.raises(SchemaError, match="Required NENA fields have no mapping: A1"):
        node.infer_schema({"in": _src().schema})


def test_blank_copy_row_for_optional_ships_empty() -> None:
    mappings = _mappings() + [{"target": "Site", "op": "copy", "sources": []}]
    node = BuildNg911Layer({"layer": "SiteStructureAddressPoint", "mappings": mappings})
    rows = _rows(node.run({"in": _src()})["out"])
    assert rows[0]["Site"] is None


def test_build_auto_converts_domain_spellings() -> None:
    mappings = _mappings()
    # Drop the explicit St_PreDir value_map: auto conversion must still
    # turn 'N.'/'S.' into North/South, and 'COVE' into Cove via suffix table.
    mappings = [m for m in mappings if m["target"] != "St_PreDir"]
    mappings.append({"target": "St_PreDir", "sources": ["dir"]})
    mappings.append({"target": "St_PosTyp", "sources": ["suff"]})
    node = BuildNg911Layer(
        {"layer": "SiteStructureAddressPoint", "mappings": mappings}
    )
    rows = _rows(node.run({"in": _src()})["out"])
    assert rows[0]["St_PreDir"] == "North"
    assert rows[1]["St_PreDir"] == "South"
    assert rows[0]["St_PosTyp"] == "Street"
    assert rows[1]["St_PosTyp"] == "Avenue"


def test_build_normalizes_island_water_access() -> None:
    backend = DuckDBBackend.create()
    rel = backend.sql(
        "SELECT * FROM (VALUES "
        "('ISLAND WATER ACCESS', '1'), "
        "('WATER ACCESS', '2')"
        ") AS t(suff, local_id)"
    )
    src = FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema(
            tuple(FieldDef(n, FieldType.VARCHAR) for n in ("suff", "local_id"))
        ),
        backend=backend,
    )
    mappings: list[dict[str, object]] = [
        {"target": "DiscrpAgID", "op": "constant", "constant": "example.gov"},
        {"target": "DateUpdate", "op": "constant", "constant": "2026-01-01 00:00:00"},
        {"target": "NGUID", "sources": ["local_id"]},
        {"target": "Country", "op": "constant", "constant": "CA"},
        {"target": "A1", "op": "constant", "constant": "ON"},
        {"target": "Add_Number", "op": "constant", "constant": "1"},
        {"target": "St_Name", "op": "constant", "constant": "Test"},
        {"target": "St_PosTyp", "sources": ["suff"]},
    ]
    node = BuildNg911Layer(
        {"layer": "SiteStructureAddressPoint", "mappings": mappings}
    )
    rows = _rows(node.run({"in": src})["out"])
    assert [r["St_PosTyp"] for r in rows] == ["Island", "Shore"]


def test_build_expression_mapping() -> None:
    mappings = _mappings()
    mappings = [m for m in mappings if m["target"] != "St_Name"]
    mappings.append({
        "target": "St_Name", "op": "constant",
        "expression": "CASE WHEN body = 'Main' THEN 'MAIN STREET' ELSE NULL END",
    })
    node = BuildNg911Layer(
        {"layer": "SiteStructureAddressPoint", "mappings": mappings}
    )
    rows = _rows(node.run({"in": _src()})["out"])
    assert [r["St_Name"] for r in rows] == ["MAIN STREET", None]


def test_build_expression_rejects_unknown_field() -> None:
    mappings = _mappings()
    mappings = [m for m in mappings if m["target"] != "St_Name"]
    mappings.append(
        {"target": "St_Name", "op": "constant", "expression": "missing_field + 1"}
    )
    node = BuildNg911Layer(
        {"layer": "SiteStructureAddressPoint", "mappings": mappings}
    )
    with pytest.raises(SchemaError, match="Unknown field"):
        node.infer_schema({"in": _src().schema})


def test_build_copy_fallback_fills_blanks() -> None:
    backend = DuckDBBackend.create()
    rel = backend.sql(
        "SELECT * FROM (VALUES "
        "('', 'FULL NAME', '1'), "
        "('Body', 'Other', '2')"
        ") AS t(body, fullname, local_id)"
    )
    src = FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema(
            tuple(
                FieldDef(n, FieldType.VARCHAR)
                for n in ("body", "fullname", "local_id")
            )
        ),
        backend=backend,
    )
    mappings: list[dict[str, object]] = [
        {"target": "DiscrpAgID", "op": "constant", "constant": "example.gov"},
        {"target": "DateUpdate", "op": "constant", "constant": "2026-01-01 00:00:00"},
        {"target": "NGUID", "sources": ["local_id"]},
        {"target": "Country", "op": "constant", "constant": "CA"},
        {"target": "A1", "op": "constant", "constant": "ON"},
        {"target": "Add_Number", "op": "constant", "constant": "1"},
        {"target": "St_Name", "sources": ["body"], "fallback": "fullname"},
    ]
    node = BuildNg911Layer(
        {"layer": "SiteStructureAddressPoint", "mappings": mappings}
    )
    rows = _rows(node.run({"in": src})["out"])
    assert [r["St_Name"] for r in rows] == ["FULL NAME", "Body"]


def test_build_fallback_only_applies_to_copy() -> None:
    mappings = _mappings()
    mappings.append(
        {"target": "St_PosTyp", "op": "constant", "constant": "Street",
         "fallback": "suff"}
    )
    node = BuildNg911Layer(
        {"layer": "SiteStructureAddressPoint", "mappings": mappings}
    )
    with pytest.raises(SchemaError, match="sets a fallback but is not a copy"):
        node.infer_schema({"in": _src().schema})


def test_build_auto_converts_province_names_to_codes() -> None:
    backend = DuckDBBackend.create()
    rel = backend.sql(
        "SELECT * FROM (VALUES "
        "('Ontario', '123', '55'), "
        "('quebec', '45', '56'), "
        "('ON', '9', '57')"
        ") AS t(prov, num, local_id)"
    )
    src = FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema(
            tuple(FieldDef(n, FieldType.VARCHAR) for n in ("prov", "num", "local_id"))
        ),
        backend=backend,
    )
    mappings = _mappings()
    mappings = [m for m in mappings if m["target"] != "A1"]
    mappings.append({"target": "A1", "sources": ["prov"]})
    mappings = [m for m in mappings if m["target"] != "Add_Number"]
    mappings.append({"target": "Add_Number", "sources": ["num"]})
    # St_Name etc. keep _mappings() sources (body/suff/dir absent here) - drop them.
    keep = {"DiscrpAgID", "DateUpdate", "NGUID", "Country", "A1", "Add_Number"}
    mappings = [m for m in mappings if m["target"] in keep]
    node = BuildNg911Layer({"layer": "SiteStructureAddressPoint", "mappings": mappings})
    rows = _rows(node.run({"in": src})["out"])
    assert [r["A1"] for r in rows] == ["ON", "QC", "ON"]


def test_build_explicit_value_map_wins_over_auto() -> None:
    mappings = _mappings() + [
        {
            "target": "St_PosTyp",
            "sources": ["suff"],
            "value_map": {"St": "Avenue"},
        }
    ]
    node = BuildNg911Layer(
        {"layer": "SiteStructureAddressPoint", "mappings": mappings}
    )
    rows = _rows(node.run({"in": _src()})["out"])
    assert rows[0]["St_PosTyp"] == "Avenue"


def test_build_auto_converts_park_and_concession() -> None:
    from nineshift.backends import DuckDBBackend

    backend = DuckDBBackend.create()
    rel = backend.sql(
        "SELECT * FROM (VALUES "
        "('1', 'King', 'PARK', 'N', 'x1'), "
        "('2', 'Queen', 'CONCESSION ROAD', 's', 'x2')"
        ") AS t(num, body, suff, dir, local_id)"
    )
    src = FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema(
            tuple(
                FieldDef(n, FieldType.VARCHAR)
                for n in ("num", "body", "suff", "dir", "local_id")
            )
        ),
        backend=backend,
    )
    mappings = _mappings() + [
        {"target": "St_PosTyp", "sources": ["suff"]},
    ]
    mappings = [m for m in mappings if m["target"] != "St_PreDir"]
    mappings.append({"target": "St_PreDir", "sources": ["dir"]})
    node = BuildNg911Layer(
        {"layer": "SiteStructureAddressPoint", "mappings": mappings}
    )
    rows = _rows(node.run({"in": src})["out"])
    assert [r["St_PosTyp"] for r in rows] == ["Park", "Concession Road"]
    assert [r["St_PreDir"] for r in rows] == ["North", "South"]


def _build_rows(sql: str, extra: list[dict[str, object]]) -> list[dict[str, object]]:
    backend = DuckDBBackend.create()
    rel = backend.sql(sql)
    names = rel.columns
    src = FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema(tuple(FieldDef(n, FieldType.VARCHAR) for n in names)),
        backend=backend,
    )
    base = [
        {"target": "DiscrpAgID", "op": "constant", "constant": "example.gov"},
        {"target": "DateUpdate", "op": "constant", "constant": "2026-01-01 00:00:00"},
        {"target": "NGUID", "sources": ["local_id"]},
        {"target": "Country", "op": "constant", "constant": "CA"},
        {"target": "A1", "op": "constant", "constant": "ON"},
    ]
    node = BuildNg911Layer(
        {"layer": "SiteStructureAddressPoint", "mappings": base + extra}
    )
    return _rows(node.run({"in": src})["out"])


def test_build_blank_as_space_and_dotted_abbrev() -> None:
    rows = _build_rows(
        "SELECT * FROM (VALUES "
        "('1','Main','RD.',' ','x1'), ('2','King','AVE.','N','x2')"
        ") AS t(num, body, suff, dir, local_id)",
        [
            {"target": "Add_Number", "sources": ["num"]},
            {"target": "St_Name", "sources": ["body"]},
            {"target": "St_PosTyp", "sources": ["suff"]},
            {"target": "St_PreDir", "sources": ["dir"]},
        ],
    )
    # Dotted abbreviations convert; blank-as-space ships NULL, not " ".
    assert [r["St_PosTyp"] for r in rows] == ["Road", "Avenue"]
    assert rows[0]["St_PreDir"] is None
    assert rows[1]["St_PreDir"] == "North"


def test_build_junk_and_blank_numerics_become_null_not_crash() -> None:
    rows = _build_rows(
        "SELECT * FROM (VALUES "
        "('236A','Main','x1'), ('123 1/2','King','x2'), ('','Queen','x3'), (' ','Elgin','x4')"
        ") AS t(num, body, local_id)",
        [
            {"target": "Add_Number", "sources": ["num"]},
            {"target": "St_Name", "sources": ["body"]},
        ],
    )
    assert [r["Add_Number"] for r in rows] == [None, None, None, None]


def test_build_blank_value_map_entry_passes_through() -> None:
    # The wizard editor stores '' for untouched distinct values; blank must
    # mean "no conversion", never "convert to empty string".
    rows = _build_rows(
        "SELECT * FROM (VALUES ('1','Main','suffplace','x1')) AS t(num, body, suff, local_id)",
        [
            {"target": "Add_Number", "sources": ["num"]},
            {"target": "St_Name", "sources": ["body"]},
            {
                "target": "St_PosTyp",
                "sources": ["suff"],
                "value_map": {"SUFFPLACE": "", "ST": "Street"},
            },
        ],
    )
    assert rows[0]["St_PosTyp"] == "suffplace"


def test_build_legacy_directional_keeps_msag_casing() -> None:
    # Legacy (MSAG) fields must match MSAG casing exactly (NENA §3.5):
    # automatic conversion must not rewrite 'n' -> 'N' unasked.
    rows = _build_rows(
        "SELECT * FROM (VALUES ('1','Main','n','x1'), ('2','King','s','x2')) "
        "AS t(num, body, ldir, local_id)",
        [
            {"target": "Add_Number", "sources": ["num"]},
            {"target": "St_Name", "sources": ["body"]},
            {"target": "LSt_PreDir", "sources": ["ldir"]},
        ],
    )
    assert [r["LSt_PreDir"] for r in rows] == ["n", "s"]
    # An explicit user value_map still converts.
    rows2 = _build_rows(
        "SELECT * FROM (VALUES ('1','Main','n','x1')) AS t(num, body, ldir, local_id)",
        [
            {"target": "Add_Number", "sources": ["num"]},
            {"target": "St_Name", "sources": ["body"]},
            {
                "target": "LSt_PreDir",
                "sources": ["ldir"],
                "value_map": {"n": "N"},
            },
        ],
    )
    assert rows2[0]["LSt_PreDir"] == "N"


def test_build_on_unmatched_null_blanks_junk() -> None:
    rows = _build_rows(
        "SELECT * FROM (VALUES "
        "('1','Main','SHORELINE','x1'), ('2','King','St','x2')"
        ") AS t(num, body, suff, local_id)",
        [
            {"target": "Add_Number", "sources": ["num"]},
            {"target": "St_Name", "sources": ["body"]},
            {
                "target": "St_PosTyp",
                "sources": ["suff"],
                "on_unmatched": "null",
            },
        ],
    )
    # Junk type blanks (StreetNameType has no Other escape); the known
    # spelling still converts automatically.
    assert rows[0]["St_PosTyp"] is None
    assert rows[1]["St_PosTyp"] == "Street"


def test_build_on_unmatched_other_uses_escape_value() -> None:
    rows = _build_rows(
        "SELECT * FROM (VALUES ('1','Main','Rooftop','x1')) AS t(num, body, pl, local_id)",
        [
            {"target": "Add_Number", "sources": ["num"]},
            {"target": "St_Name", "sources": ["body"]},
            {
                "target": "Placement",
                "sources": ["pl"],
                "on_unmatched": "other",
            },
        ],
    )
    assert rows[0]["Placement"] == "Unknown"


def test_build_on_unmatched_other_refused_without_escape() -> None:
    with pytest.raises(SchemaError) as exc:
        _build_rows(
            "SELECT * FROM (VALUES ('1','Main','SHORELINE','x1')) "
            "AS t(num, body, suff, local_id)",
            [
                {"target": "Add_Number", "sources": ["num"]},
                {"target": "St_Name", "sources": ["body"]},
                {
                    "target": "St_PosTyp",
                    "sources": ["suff"],
                    "on_unmatched": "other",
                },
            ],
        )
    assert "no Other/Unknown" in str(exc.value)


def test_build_value_map_null_blanks_exact_value() -> None:
    rows = _build_rows(
        "SELECT * FROM (VALUES "
        "('1','Main','ISLAND WATER ACCESS','x1'), ('2','King','St','x2')"
        ") AS t(num, body, suff, local_id)",
        [
            {"target": "Add_Number", "sources": ["num"]},
            {"target": "St_Name", "sources": ["body"]},
            {
                "target": "St_PosTyp",
                "sources": ["suff"],
                "value_map": {"ISLAND WATER ACCESS": None},
            },
        ],
    )
    assert rows[0]["St_PosTyp"] is None
    assert rows[1]["St_PosTyp"] == "Street"


def test_build_parity_word_auto_conversion() -> None:
    backend = DuckDBBackend.create()
    rel = backend.sql(
        "SELECT * FROM (VALUES "
        "('x1','Main',100,199,100,198,'EVEN','ODD'), "
        "('x2','King',101,199,100,198,'NONE','e')"
        ") AS t(local_id, body, fl, tl, fr, tr, pl, pr)"
    )
    src = FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema(
            tuple(FieldDef(n, FieldType.VARCHAR) for n in rel.columns)
        ),
        backend=backend,
    )
    mappings = [
        {"target": "DiscrpAgID", "op": "constant", "constant": "example.gov"},
        {"target": "DateUpdate", "op": "constant", "constant": "2026-01-01 00:00:00"},
        {"target": "NGUID", "sources": ["local_id"]},
        {"target": "FromAddr_L", "sources": ["fl"]},
        {"target": "ToAddr_L", "sources": ["tl"]},
        {"target": "FromAddr_R", "sources": ["fr"]},
        {"target": "ToAddr_R", "sources": ["tr"]},
        {"target": "Parity_L", "sources": ["pl"]},
        {"target": "Parity_R", "sources": ["pr"]},
        {"target": "St_Name", "sources": ["body"]},
        {"target": "Country_L", "op": "constant", "constant": "CA"},
        {"target": "Country_R", "op": "constant", "constant": "CA"},
        {"target": "A1_L", "op": "constant", "constant": "ON"},
        {"target": "A1_R", "op": "constant", "constant": "ON"},
    ]
    node = BuildNg911Layer({"layer": "RoadCenterLine", "mappings": mappings})
    rows = _rows(node.run({"in": src})["out"])
    assert [r["Parity_L"] for r in rows] == ["E", "NONE"]
    assert [r["Parity_R"] for r in rows] == ["O", "E"]


def test_build_case_variants_convert_in_large_domains() -> None:
    rows = _build_rows(
        "SELECT * FROM (VALUES "
        "('1','King','MEWS','x1'), ('2','Queen','meadow','x2')"
        ") AS t(num, body, suff, local_id)",
        [
            {"target": "Add_Number", "sources": ["num"]},
            {"target": "St_Name", "sources": ["body"]},
            {"target": "St_PosTyp", "sources": ["suff"]},
        ],
    )
    assert [r["St_PosTyp"] for r in rows] == ["Mews", "Meadow"]


def test_build_null_sentinel_blanks() -> None:
    # Esri services ship literal '<Null>' strings in text fields
    # (seen live in Kingston and Lennox & Addington suffix fields).
    rows = _build_rows(
        "SELECT * FROM (VALUES "
        "('1','Main','<Null>','x1'), ('2','King','St','x2')"
        ") AS t(num, body, suff, local_id)",
        [
            {"target": "Add_Number", "sources": ["num"]},
            {"target": "St_Name", "sources": ["body"]},
            {"target": "St_PosTyp", "sources": ["suff"]},
        ],
    )
    assert rows[0]["St_PosTyp"] is None
    assert rows[1]["St_PosTyp"] == "Street"


def test_build_missing_required_is_blocked() -> None:
    mappings = [m for m in _mappings() if m["target"] != "Country"]
    node = BuildNg911Layer(
        {"layer": "SiteStructureAddressPoint", "mappings": mappings}
    )
    with pytest.raises(SchemaError) as exc:
        node.run({"in": _src()})
    assert "Country" in str(exc.value)


def test_build_unknown_target_is_refused() -> None:
    mappings = _mappings() + [{"target": "NopeField", "sources": ["num"]}]
    node = BuildNg911Layer(
        {"layer": "SiteStructureAddressPoint", "mappings": mappings}
    )
    with pytest.raises(SchemaError) as exc:
        node.run({"in": _src()})
    assert "NopeField" in str(exc.value)


def test_build_duplicate_target_is_refused() -> None:
    mappings = _mappings() + [{"target": "Country", "op": "constant", "constant": "CA"}]
    node = BuildNg911Layer(
        {"layer": "SiteStructureAddressPoint", "mappings": mappings}
    )
    with pytest.raises(SchemaError) as exc:
        node.run({"in": _src()})
    assert "more than once" in str(exc.value)


def test_build_frontenac_fixture_end_to_end() -> None:
    fixture = (
        pathlib.Path(__file__).parent / "fixtures" / "ng911" / "frontenac_civic.geojson"
    )
    src = ReadGeojson({"path": str(fixture)}).run({})["out"]
    parsed = Ng911ParseAddress({"field": "Location"}).run({"in": src})["out"]
    node = BuildNg911Layer(
        {
            "layer": "SiteStructureAddressPoint",
            "mappings": [
                {"target": "DiscrpAgID", "op": "constant", "constant": "example.gov"},
                {
                    "target": "DateUpdate",
                    "op": "constant",
                    "constant": "2026-01-01 00:00:00",
                },
                {"target": "NGUID", "sources": ["GlobalID"]},
                {"target": "Country", "op": "constant", "constant": "CA"},
                {"target": "A1", "op": "constant", "constant": "ON"},
                {"target": "Add_Number", "sources": ["Add_Number"]},
                {"target": "St_Name", "sources": ["St_Name"]},
                {"target": "St_PosTyp", "sources": ["St_PosTyp"]},
            ],
        }
    )
    out = node.run({"in": parsed})["out"]
    # GeoJSON source carries geometry, which the builder passes through first.
    expected = ["geometry", *[f[0] for f in ca_fields("SiteStructureAddressPoint")]]
    assert out.schema.field_names() == expected
    rows = _rows(out)
    assert len(rows) == 300
    # Paged fixture (offset 11000): values vary by township - assert the
    # pipeline shape, not specific addresses.
    assert sum(1 for r in rows if isinstance(r["Add_Number"], int)) > 250
    assert sum(1 for r in rows if r["St_Name"]) > 250
    assert {r["St_PosTyp"] for r in rows if r["St_PosTyp"]} <= set(
        DOMAINS["StreetNameType"]
    )
