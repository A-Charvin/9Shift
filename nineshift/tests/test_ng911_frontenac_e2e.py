"""Frontenac end-to-end: real paged samples -> NENA SSAP/RCL -> FGDB+GPKG."""

from __future__ import annotations

import pathlib
import re

import duckdb
import pytest

from nineshift.engine.model import FeatureTable, load_spatial
from nineshift.engine.nodes.ng911_build_layer import BuildNg911Layer
from nineshift.engine.nodes.ng911_derive_parity import DeriveParity
from nineshift.engine.nodes.ng911_nguid import MintNguid
from nineshift.engine.nodes.ng911_parse_address import Ng911ParseAddress
from nineshift.engine.nodes.read_geojson import ReadGeojson
from nineshift.engine.nodes.write_gdb import WriteFileGeodatabase
from nineshift.engine.nodes.write_geopackage import WriteGeopackage
from nineshift.engine.peek_cache import clear_peek_cache

FIXTURES = pathlib.Path(__file__).parent / "fixtures" / "ng911"
AGENCY = "frontenac.example.gov"


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def _rows(table: FeatureTable) -> list[dict[str, object]]:
    typed: list[dict[str, object]] = table.to_arrow().to_pylist()
    return typed


def _read_back(path: pathlib.Path, layer: str) -> list[dict[str, object]]:
    con = duckdb.connect()
    load_spatial(con)
    rel = con.sql(f"SELECT * FROM ST_Read('{path.as_posix()}', layer='{layer}')")
    # Cast every column to VARCHAR for readback: written DATETIME fields read
    # back tz-aware, and converting those to Python datetimes needs tzdata.
    cols = [
        f"CAST({name} AS VARCHAR) AS {name}"
        for name in rel.columns
        if name.lower() not in ("shape", "geometry")
    ]
    rel2 = con.sql(
        f"SELECT {', '.join(cols)} FROM ST_Read('{path.as_posix()}', layer='{layer}')"
    )
    return [
        dict(zip(rel2.columns, row, strict=True)) for row in rel2.fetchall()
    ]


def _const(target: str, value: str) -> dict[str, object]:
    return {"target": target, "op": "constant", "constant": value}


def _copy(target: str, source: str, **extra: object) -> dict[str, object]:
    return {"target": target, "sources": [source], **extra}


def test_frontenac_civics_to_ssap_both_formats(tmp_path: pathlib.Path) -> None:
    src = ReadGeojson({"path": str(FIXTURES / "frontenac_civic.geojson")}).run({})["out"]
    parsed = Ng911ParseAddress({"field": "Location"}).run({"in": src})["out"]
    nguid = MintNguid(
        {"field": "GlobalID", "layer_indicator": "SSAP", "agency_id": AGENCY}
    ).run({"in": parsed})["out"]
    build = BuildNg911Layer(
        {
            "layer": "SiteStructureAddressPoint",
            "mappings": [
                _const("DiscrpAgID", AGENCY),
                _const("DateUpdate", "2026-01-01 00:00:00"),
                _copy("NGUID", "NGUID"),
                _const("Country", "CA"),
                _const("A1", "ON"),
                _copy("A3", "Municipality"),
                _copy("Add_Number", "Add_Number"),
                _copy("AddNum_Suf", "AddNum_Suf"),
                _copy("St_Name", "St_Name"),
                _copy("St_PosTyp", "St_PosTyp"),
                _copy("Unit", "Unit"),
            ],
        }
    ).run({"in": nguid})["out"]

    gdb_path = tmp_path / "ssap.gdb"
    gpkg_path = tmp_path / "ssap.gpkg"
    WriteFileGeodatabase(
        {"path": str(gdb_path), "layer_name": "SiteStructureAddressPoint"}
    ).run({"in": build})
    WriteGeopackage(
        {"path": str(gpkg_path), "layer_name": "SiteStructureAddressPoint"}
    ).run({"in": build})

    assert gdb_path.is_dir() and gpkg_path.exists()
    for path in (gdb_path, gpkg_path):
        rows = _read_back(path, "SiteStructureAddressPoint")
        assert len(rows) == 300
        assert {r["Country"] for r in rows} == {"CA"}
        sample = next(r["NGUID"] for r in rows if r["NGUID"])
        assert re.match(r"^urn:emergency:uid:gis:SSAP:.+:" + re.escape(AGENCY) + r"$", str(sample))


def test_frontenac_roads_to_rcl_both_formats(tmp_path: pathlib.Path) -> None:
    src = ReadGeojson({"path": str(FIXTURES / "frontenac_roads.geojson")}).run({})["out"]
    parity = DeriveParity(
        {
            "left_from": "F_ADDR_L_911",
            "left_to": "T_ADDR_L_911",
            "right_from": "F_ADDR_R_911",
            "right_to": "T_ADDR_R_911",
        }
    ).run({"in": src})["out"]
    nguid = MintNguid(
        {"field": "SegmentID", "layer_indicator": "RCL", "agency_id": AGENCY}
    ).run({"in": parity})["out"]
    build = BuildNg911Layer(
        {
            "layer": "RoadCenterLine",
            "mappings": [
                _const("DiscrpAgID", AGENCY),
                _const("DateUpdate", "2026-01-01 00:00:00"),
                _copy("NGUID", "NGUID"),
                _copy("FromAddr_L", "F_ADDR_L_911"),
                _copy("ToAddr_L", "T_ADDR_L_911"),
                _copy("FromAddr_R", "F_ADDR_R_911"),
                _copy("ToAddr_R", "T_ADDR_R_911"),
                _copy("Parity_L", "Parity_L"),
                _copy("Parity_R", "Parity_R"),
                _copy("St_Name", "STREET_BODY_NAME"),
                _copy(
                    "St_PosTyp",
                    "STREET_TYPE_SUFFIX",
                    value_map={
                        "ROAD": "Road",
                        "LANE": "Lane",
                        "STREET": "Street",
                        "DRIVE": "Drive",
                        "CRESCENT": "Crescent",
                        "TRAIL": "Trail",
                    },
                ),
                _const("Country_L", "CA"),
                _const("Country_R", "CA"),
                _const("A1_L", "ON"),
                _const("A1_R", "ON"),
            ],
        }
    ).run({"in": nguid})["out"]

    gdb_path = tmp_path / "rcl.gdb"
    gpkg_path = tmp_path / "rcl.gpkg"
    WriteFileGeodatabase(
        {"path": str(gdb_path), "layer_name": "RoadCenterLine"}
    ).run({"in": build})
    WriteGeopackage(
        {"path": str(gpkg_path), "layer_name": "RoadCenterLine"}
    ).run({"in": build})

    for path in (gdb_path, gpkg_path):
        rows = _read_back(path, "RoadCenterLine")
        assert len(rows) == 300
        assert sum(1 for r in rows if r["NGUID"]) == 300
        parities = {r["Parity_L"] for r in rows} | {r["Parity_R"] for r in rows}
        assert parities <= {"O", "E", "B", "Z", None}
        assert sum(1 for r in rows if r["Parity_L"] is not None) > 200
