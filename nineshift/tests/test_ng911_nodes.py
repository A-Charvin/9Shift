"""Tests for the NG911 nodes: ``ng911.nguid`` and ``ng911.parse_address``."""

from __future__ import annotations

import csv
import json
import pathlib

import duckdb
import pytest

from nineshift.engine.executor import load_workflow, run_workflow
from nineshift.engine.model import FeatureTable, load_spatial
from nineshift.engine.nodes.ng911_nguid import MintNguid
from nineshift.engine.nodes.ng911_parse_address import Ng911ParseAddress
from nineshift.engine.nodes.read_csv import ReadCsv
from nineshift.engine.peek_cache import clear_peek_cache
from nineshift.engine.schema import FieldDef, FieldType, SchemaError


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def _write_csv(
    tmp_path: pathlib.Path,
    name: str,
    header: list[str],
    rows: list[list[str]],
) -> pathlib.Path:
    path = tmp_path / name
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)
    return path


def _read(path: pathlib.Path, **extra: object) -> FeatureTable:
    return ReadCsv({"path": str(path), **extra}).run({})["out"]


def _rows(table: FeatureTable) -> list[dict[str, object]]:
    typed: list[dict[str, object]] = table.to_arrow().to_pylist()
    return typed


# -- ng911.nguid ------------------------------------------------------------


def _nguid_src(tmp_path: pathlib.Path) -> FeatureTable:
    path = _write_csv(
        tmp_path,
        "ids.csv",
        ["LOCAL_ID", "NOTE"],
        [["101", "a"], ["202", "b"]],
    )
    return _read(path)


def test_nguid_exact_format(tmp_path: pathlib.Path) -> None:
    src = _nguid_src(tmp_path)
    node = MintNguid(
        {
            "field": "LOCAL_ID",
            "layer_indicator": "SSAP",
            "agency_id": "ng911.example.gov",
        }
    )
    out = node.run({"in": src})["out"]
    values = [row["NGUID"] for row in _rows(out)]
    assert values == [
        "urn:emergency:uid:gis:SSAP:101:ng911.example.gov",
        "urn:emergency:uid:gis:SSAP:202:ng911.example.gov",
    ]
    found = out.schema.get_field("NGUID")
    assert found is not None and found.type is FieldType.VARCHAR


def test_nguid_null_local_stays_null(tmp_path: pathlib.Path) -> None:
    path = _write_csv(
        tmp_path,
        "ids_null.csv",
        ["LOCAL_ID", "NOTE"],
        [["101", "a"], ["", "blank"]],
    )
    src = _read(path)
    node = MintNguid(
        {
            "field": "LOCAL_ID",
            "layer_indicator": "SSAP",
            "agency_id": "example.gov",
        }
    )
    rows = _rows(node.run({"in": src})["out"])
    assert rows[0]["NGUID"] == "urn:emergency:uid:gis:SSAP:101:example.gov"
    assert rows[1]["NGUID"] is None


def test_nguid_trims_id_and_blank_space_is_null(tmp_path: pathlib.Path) -> None:
    path = _write_csv(
        tmp_path,
        "ids_space.csv",
        ["LOCAL_ID", "NOTE"],
        [[" 101 ", "padded"], ["   ", "blank-space"]],
    )
    src = _read(path)
    node = MintNguid(
        {
            "field": "LOCAL_ID",
            "layer_indicator": "SSAP",
            "agency_id": "example.gov",
        }
    )
    rows = _rows(node.run({"in": src})["out"])
    assert rows[0]["NGUID"] == "urn:emergency:uid:gis:SSAP:101:example.gov"
    assert rows[1]["NGUID"] is None


def test_nguid_integral_double_id_loses_decimal() -> None:
    from nineshift.backends import DuckDBBackend
    from nineshift.engine.model import FeatureTable
    from nineshift.engine.schema import Schema

    backend = DuckDBBackend.create()
    rel = backend.sql(
        "SELECT * FROM (VALUES (26905.0, 'a'), (42.5, 'b')) AS t(local_id, note)"
    )
    src = FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema(
            (
                FieldDef("local_id", FieldType.DOUBLE),
                FieldDef("note", FieldType.VARCHAR),
            )
        ),
        backend=backend,
    )
    node = MintNguid(
        {
            "field": "local_id",
            "layer_indicator": "SSAP",
            "agency_id": "example.gov",
        }
    )
    rows = _rows(node.run({"in": src})["out"])
    # Integral doubles mint clean integers; fractional ids keep their text.
    assert rows[0]["NGUID"] == "urn:emergency:uid:gis:SSAP:26905:example.gov"
    assert rows[1]["NGUID"] == "urn:emergency:uid:gis:SSAP:42.5:example.gov"


def test_nguid_custom_name(tmp_path: pathlib.Path) -> None:
    src = _nguid_src(tmp_path)
    node = MintNguid(
        {
            "field": "LOCAL_ID",
            "layer_indicator": "RCL",
            "agency_id": "example.gov",
            "name": "ADDRESS_NGUID",
        }
    )
    out = node.run({"in": src})["out"]
    assert out.schema.field_names()[-1] == "ADDRESS_NGUID"
    assert _rows(out)[0]["ADDRESS_NGUID"] == "urn:emergency:uid:gis:RCL:101:example.gov"


def test_nguid_missing_field_is_hinted(tmp_path: pathlib.Path) -> None:
    src = _nguid_src(tmp_path)
    node = MintNguid(
        {
            "field": "LOCALID",
            "layer_indicator": "SSAP",
            "agency_id": "example.gov",
        }
    )
    with pytest.raises(SchemaError) as exc:
        node.run({"in": src})
    assert exc.value.hint is not None
    assert "LOCAL_ID" in exc.value.hint


def test_nguid_blank_indicator_is_refused(tmp_path: pathlib.Path) -> None:
    src = _nguid_src(tmp_path)
    node = MintNguid(
        {"field": "LOCAL_ID", "layer_indicator": "  ", "agency_id": "example.gov"}
    )
    with pytest.raises(SchemaError) as exc:
        node.run({"in": src})
    assert exc.value.field == "layer_indicator"


def test_nguid_indicator_with_punctuation_is_refused(tmp_path: pathlib.Path) -> None:
    src = _nguid_src(tmp_path)
    node = MintNguid(
        {"field": "LOCAL_ID", "layer_indicator": "SS-AP", "agency_id": "example.gov"}
    )
    with pytest.raises(SchemaError) as exc:
        node.run({"in": src})
    assert exc.value.field == "layer_indicator"


def test_nguid_blank_agency_is_refused(tmp_path: pathlib.Path) -> None:
    src = _nguid_src(tmp_path)
    node = MintNguid(
        {"field": "LOCAL_ID", "layer_indicator": "SSAP", "agency_id": ""}
    )
    with pytest.raises(SchemaError) as exc:
        node.run({"in": src})
    assert exc.value.field == "agency_id"


def test_nguid_agency_without_dot_is_refused(tmp_path: pathlib.Path) -> None:
    src = _nguid_src(tmp_path)
    node = MintNguid(
        {"field": "LOCAL_ID", "layer_indicator": "SSAP", "agency_id": "example"}
    )
    with pytest.raises(SchemaError) as exc:
        node.run({"in": src})
    assert exc.value.field == "agency_id"
    assert exc.value.hint is not None and "domain" in exc.value.hint.lower()


def test_nguid_collision_is_refused(tmp_path: pathlib.Path) -> None:
    path = _write_csv(
        tmp_path,
        "ids_collision.csv",
        ["LOCAL_ID", "NGUID"],
        [["101", "already-here"]],
    )
    src = _read(path)
    node = MintNguid(
        {
            "field": "LOCAL_ID",
            "layer_indicator": "SSAP",
            "agency_id": "example.gov",
        }
    )
    with pytest.raises(SchemaError) as exc:
        node.run({"in": src})
    assert "already exists" in str(exc.value)
    assert exc.value.hint is not None and "drop" in exc.value.hint.lower()


def test_nguid_geometry_source_is_refused(tmp_path: pathlib.Path) -> None:
    path = _write_csv(
        tmp_path,
        "ids_geo.csv",
        ["LOCAL_ID", "LATITUDE", "LONGITUDE"],
        [["101", "44.98", "-93.27"]],
    )
    src = _read(path, x_field="LONGITUDE", y_field="LATITUDE", source_crs=4326)
    node = MintNguid(
        {
            "field": "geometry",
            "layer_indicator": "SSAP",
            "agency_id": "example.gov",
        }
    )
    with pytest.raises(SchemaError) as exc:
        node.run({"in": src})
    assert exc.value.field == "field"


# -- ng911.parse_address ----------------------------------------------------

_COMPONENTS = [
    "AddNum_Pre",
    "Add_Number",
    "AddNum_Suf",
    "St_PreMod",
    "St_PreDir",
    "St_PreTyp",
    "St_PreSep",
    "St_Name",
    "St_PosTyp",
    "St_PosDir",
    "St_PosMod",
    "Unit",
]


def _parse_src(tmp_path: pathlib.Path, addresses: list[str]) -> FeatureTable:
    path = _write_csv(
        tmp_path,
        "addresses_text.csv",
        ["ADDRESS", "NOTE"],
        [[address, f"row-{i}"] for i, address in enumerate(addresses)],
    )
    return _read(path)


def _parsed_rows(tmp_path: pathlib.Path, addresses: list[str]) -> list[dict[str, object]]:
    src = _parse_src(tmp_path, addresses)
    out = Ng911ParseAddress({"field": "ADDRESS"}).run({"in": src})["out"]
    return _rows(out)


def test_parse_components_and_order(tmp_path: pathlib.Path) -> None:
    rows = _parsed_rows(
        tmp_path,
        [
            "123 N Main St",
            "4567 W Fulton Market Ave",
            "789 S State Street",
            "123 1/2 Main St",
            "221B Baker Street",
            "1600 Amphitheatre Parkway",
            "5 Avenue A",
            "9 Elm St Apt 4B",
            "88 Martin Luther King Jr Blvd",
        ],
    )
    # Source dropped by default; components appended in the declared order.
    assert "ADDRESS" not in rows[0]
    src = _parse_src(tmp_path, ["123 N Main St"])
    out = Ng911ParseAddress({"field": "ADDRESS"}).run({"in": src})["out"]
    assert out.schema.field_names() == ["NOTE", *_COMPONENTS]

    row = rows[0]
    assert row["Add_Number"] == "123"
    assert row["St_PreDir"] == "North"
    assert row["St_Name"] == "Main"
    assert row["St_PosTyp"] == "Street"
    assert row["Unit"] is None

    row = rows[1]
    assert row["Add_Number"] == "4567"
    assert row["St_PreDir"] == "West"
    assert row["St_Name"] == "Fulton Market"
    assert row["St_PosTyp"] == "Avenue"

    row = rows[2]
    assert row["Add_Number"] == "789"
    assert row["St_PreDir"] == "South"
    assert row["St_Name"] == "State"
    assert row["St_PosTyp"] == "Street"

    row = rows[3]
    assert row["Add_Number"] == "123 1/2"
    assert row["St_Name"] == "Main"
    assert row["St_PosTyp"] == "Street"

    row = rows[4]
    assert row["Add_Number"] == "221"
    assert row["AddNum_Suf"] == "B"
    assert row["St_Name"] == "Baker"
    assert row["St_PosTyp"] == "Street"

    row = rows[5]
    assert row["Add_Number"] == "1600"
    assert row["St_Name"] == "Amphitheatre"
    assert row["St_PosTyp"] == "Parkway"

    row = rows[6]
    assert row["Add_Number"] == "5"
    assert row["St_PreTyp"] == "Avenue"
    assert row["St_Name"] == "A"
    assert row["St_PosTyp"] is None

    row = rows[7]
    assert row["Add_Number"] == "9"
    assert row["St_Name"] == "Elm"
    assert row["St_PosTyp"] == "Street"
    assert row["Unit"] == "Apartment 4B"

    row = rows[8]
    assert row["Add_Number"] == "88"
    assert row["St_Name"] == "Martin Luther King Jr"
    assert row["St_PosTyp"] == "Boulevard"


def test_suffix_and_directional_tables_stay_within_domains() -> None:
    from nineshift.engine.ng911_schema_data import DOMAINS
    from nineshift.engine.nodes.ng911_parse_address import _DIRECTIONALS, _SUFFIXES

    assert set(_SUFFIXES.values()) <= set(DOMAINS["StreetNameType"])
    assert set(_DIRECTIONALS.values()) <= set(DOMAINS["StreetNameDirectional"])


def test_parse_numbered_roads_and_separators(tmp_path: pathlib.Path) -> None:
    rows = _parsed_rows(
        tmp_path,
        [
            "12 COUNTY ROAD 38",
            "10 Concession Road 4",
            "99 Avenue of the Americas",
            "48 Rue de la Canardière",
            "75-6214 Kailua Place",
            "123 Highway of the Six",
            "456 Old Mill Landing",
        ],
    )
    # Numbered roads: multiword type is the pre-type, number is the name.
    assert rows[0]["St_PreTyp"] == "County Road"
    assert rows[0]["St_Name"] == "38"
    assert rows[0]["St_PosTyp"] is None
    assert rows[1]["St_PreTyp"] == "Concession Road"
    assert rows[1]["St_Name"] == "4"
    # Separator phrases between pre-type and name.
    assert rows[2]["St_PreTyp"] == "Avenue"
    assert rows[2]["St_PreSep"] == "of the"
    assert rows[2]["St_Name"] == "Americas"
    assert rows[3]["St_PreTyp"] == "Rue"
    assert rows[3]["St_PreSep"] == "de la"
    assert rows[3]["St_Name"] == "Canardière"
    # Hyphenated civic number: CLDXF-CA prefix keeps the hyphen.
    assert rows[4]["AddNum_Pre"] == "75-"
    assert rows[4]["Add_Number"] == "6214"
    assert rows[4]["St_Name"] == "Kailua"
    assert rows[4]["St_PosTyp"] == "Place"
    # Longest-match separator ("of the"), not Bell's nickname decomposition.
    assert rows[5]["St_PreSep"] == "of the"
    assert rows[5]["St_Name"] == "Six"
    # Expanded suffix table: Landing is a domain street type.
    assert rows[6]["St_PreMod"] == "Old"
    assert rows[6]["St_Name"] == "Mill"
    assert rows[6]["St_PosTyp"] == "Landing"


def test_parse_french_directional_abbrevs(tmp_path: pathlib.Path) -> None:
    rows = _parsed_rows(
        tmp_path,
        [
            "12 O. Jean-Talon Blvd",
            "88 SO. County Rd",
            "5 Main Pky",
        ],
    )
    assert rows[0]["St_PreDir"] == "Ouest"
    assert rows[1]["St_PreDir"] == "Sud-Ouest"
    assert rows[2]["St_PosTyp"] == "Parkway"


def test_parse_empty_and_blank_are_all_null(tmp_path: pathlib.Path) -> None:
    rows = _parsed_rows(tmp_path, ["", "   "])
    assert len(rows) == 2
    for row in rows:
        for component in _COMPONENTS:
            assert row[component] is None


def test_parse_can_keep_source(tmp_path: pathlib.Path) -> None:
    src = _parse_src(tmp_path, ["123 N Main St"])
    out = Ng911ParseAddress({"field": "ADDRESS", "drop_source": False}).run(
        {"in": src}
    )["out"]
    rows = _rows(out)
    assert rows[0]["ADDRESS"] == "123 N Main St"
    assert rows[0]["St_Name"] == "Main"


def test_parse_missing_field_is_hinted(tmp_path: pathlib.Path) -> None:
    src = _parse_src(tmp_path, ["123 N Main St"])
    node = Ng911ParseAddress({"field": "ADDRES"})
    with pytest.raises(SchemaError) as exc:
        node.run({"in": src})
    assert exc.value.hint is not None
    assert "ADDRESS" in exc.value.hint


def test_parse_collision_lists_columns(tmp_path: pathlib.Path) -> None:
    path = _write_csv(
        tmp_path,
        "parse_collision.csv",
        ["ADDRESS", "St_Name"],
        [["123 N Main St", "Main"]],
    )
    src = _read(path)
    node = Ng911ParseAddress({"field": "ADDRESS"})
    with pytest.raises(SchemaError) as exc:
        node.run({"in": src})
    assert "St_Name" in str(exc.value)


def test_parse_preserves_geometry(tmp_path: pathlib.Path) -> None:
    path = _write_csv(
        tmp_path,
        "parse_geo.csv",
        ["ADDRESS", "LATITUDE", "LONGITUDE"],
        [["123 N Main St", "44.98", "-93.27"]],
    )
    src = _read(path, x_field="LONGITUDE", y_field="LATITUDE", source_crs=4326)
    out = Ng911ParseAddress({"field": "ADDRESS"}).run({"in": src})["out"]
    assert out.schema.geometry_field == "geometry"
    assert out.schema.crs is not None and out.schema.crs.to_epsg() == 4326
    rows = _rows(out)
    assert rows[0]["St_Name"] == "Main"


# -- SSAP template ------------------------------------------------------------

_TEMPLATE = (
    pathlib.Path(__file__).parents[2]
    / "templates"
    / "ng911-site-structure-address-point.nineshift.json"
)


def test_ssap_template_produces_gpkg_with_nguid(tmp_path: pathlib.Path) -> None:
    csv_path = _write_csv(
        tmp_path,
        "ssap_input.csv",
        ["ADDRESS_ID", "ADDRESS", "LATITUDE", "LONGITUDE"],
        [
            ["1", "123 N Main St", "44.98", "-93.27"],
            ["2", "4567 W Fulton Market Ave", "44.95", "-93.09"],
            ["3", "5 Avenue A", "44.97", "-93.26"],
        ],
    )
    out_path = tmp_path / "ssap_out.gpkg"
    data = json.loads(_TEMPLATE.read_text(encoding="utf-8"))
    result = run_workflow(
        load_workflow(data),
        variables={"input_csv": str(csv_path), "output_gpkg": str(out_path)},
    )
    assert len(result.ran) == 6
    assert out_path.exists()

    con = duckdb.connect()
    load_spatial(con)
    rel = con.sql(f"SELECT * FROM ST_Read('{out_path.as_posix()}')")
    rows: list[dict[str, object]] = rel.to_arrow_table().to_pylist()
    assert rel.aggregate("count(*)").fetchall()[0][0] == 3
    assert "NGUID" in rel.columns
    assert "DiscrpAgID" in rel.columns
    assert [row["NGUID"] for row in rows] == [
        "urn:emergency:uid:gis:SSAP:1:example.gov",
        "urn:emergency:uid:gis:SSAP:2:example.gov",
        "urn:emergency:uid:gis:SSAP:3:example.gov",
    ]
    assert {row["DiscrpAgID"] for row in rows} == {"REPLACE_ME"}
    assert [row["St_Name"] for row in rows] == ["Main", "Fulton Market", "A"]


# -- ng911.derive_parity ------------------------------------------------------


def test_derive_parity_codes() -> None:
    from nineshift.backends import DuckDBBackend
    from nineshift.engine.nodes.ng911_derive_parity import DeriveParity

    backend = DuckDBBackend.create()
    rel = backend.sql(
        "SELECT * FROM (VALUES "
        "(101, 199, 100, 198), "
        "(100, 100, 101, 101), "
        "(101, 200, 100, 199), "
        "(0, 0, 0, 0), "
        "(NULL, NULL, 5, 9), "
        "('8099', '8125', '8100', '8124')"
        ") AS t(lf, lt, rf, rt)"
    )
    from nineshift.engine.schema import Schema as _Schema

    src = FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=_Schema(
            tuple(
                FieldDef(name, FieldType.VARCHAR)
                for name in ("lf", "lt", "rf", "rt")
            )
        ),
        backend=backend,
    )
    node = DeriveParity(
        {"left_from": "lf", "left_to": "lt", "right_from": "rf", "right_to": "rt"}
    )
    rows = _rows(node.run({"in": src})["out"])
    pairs = [(r["Parity_L"], r["Parity_R"]) for r in rows]
    assert pairs == [
        ("O", "E"),
        ("E", "O"),
        ("B", "B"),
        ("Z", "Z"),
        (None, "O"),
        ("O", "E"),
    ]


def test_derive_parity_missing_field_is_hinted(tmp_path: pathlib.Path) -> None:
    from nineshift.engine.nodes.ng911_derive_parity import DeriveParity

    path = _write_csv(
        tmp_path, "ranges.csv", ["LF", "LT", "RF"],
        [["101", "199", "100"]],
    )
    src = _read(path)
    node = DeriveParity(
        {"left_from": "LF", "left_to": "LT", "right_from": "RX", "right_to": "RF"}
    )
    with pytest.raises(SchemaError) as exc:
        node.run({"in": src})
    assert exc.value.field == "right_from"


def test_derive_parity_on_frontenac_fixture() -> None:
    from nineshift.engine.nodes.ng911_derive_parity import DeriveParity
    from nineshift.engine.nodes.read_geojson import ReadGeojson

    fixture = (
        pathlib.Path(__file__).parent
        / "fixtures"
        / "ng911"
        / "frontenac_roads.geojson"
    )
    src = ReadGeojson({"path": str(fixture)}).run({})["out"]
    node = DeriveParity(
        {
            "left_from": "F_ADDR_L_911",
            "left_to": "T_ADDR_L_911",
            "right_from": "F_ADDR_R_911",
            "right_to": "T_ADDR_R_911",
        }
    )
    rows = _rows(node.run({"in": src})["out"])
    assert len(rows) == 300
    assert {r["Parity_L"] for r in rows} <= {"O", "E", "B", "Z", None}
    assert {r["Parity_R"] for r in rows} <= {"O", "E", "B", "Z", None}
