"""NENA v3 schema metadata (widths, domains, nullability) on written layers."""

from __future__ import annotations

import pathlib

import pytest

from nineshift.engine.model import FeatureTable
from nineshift.engine.ng911_schema_patch import is_nena_layer
from nineshift.engine.nodes.read_csv import ReadCsv
from nineshift.engine.nodes.write_gdb import WriteFileGeodatabase
from nineshift.engine.nodes.write_geopackage import WriteGeopackage
from nineshift.engine.peek_cache import clear_peek_cache

ogr = pytest.importorskip("osgeo.ogr")

AGENCY = "frontenac.example.gov"


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def _nena_source(tmp_path: pathlib.Path) -> FeatureTable:
    csv = tmp_path / "roads.csv"
    csv.write_text(
        "NGUID,DiscrpAgID,A1_L,FromAddr_L,St_Name,DateUpdate,LONGITUDE,LATITUDE\n"
        f"urn:emergency:uid:gis:RCL:1:{AGENCY},{AGENCY},ON,12,Main St,2026-01-01,-76.5,44.5\n"
        f"urn:emergency:uid:gis:RCL:2:{AGENCY},{AGENCY},ON,14,Second St,2026-01-02,-76.6,44.6\n",
        encoding="utf-8",
    )
    return ReadCsv(
        {
            "path": str(csv),
            "x_field": "LONGITUDE",
            "y_field": "LATITUDE",
            "source_crs": 4326,
        }
    ).run({})["out"]


def _field_defn(layer: object, name: str) -> object:
    defn = layer.GetLayerDefn()  # type: ignore[attr-defined]
    return defn.GetFieldDefn(defn.GetFieldIndex(name))


def _assert_nena_schema(dataset_path: pathlib.Path, layer_name: str) -> None:
    ds = ogr.Open(str(dataset_path))
    assert ds is not None
    layer = ds.GetLayerByName(layer_name)
    assert layer is not None

    a1l = _field_defn(layer, "A1_L")
    assert a1l.GetWidth() == 2  # type: ignore[attr-defined]
    assert a1l.GetDomainName() == "AdministrativeLevels1"  # type: ignore[attr-defined]
    assert a1l.IsNullable() == 0  # type: ignore[attr-defined]

    st_name = _field_defn(layer, "St_Name")
    assert st_name.GetWidth() == 254  # type: ignore[attr-defined]

    from_addr = _field_defn(layer, "FromAddr_L")
    assert from_addr.GetType() == ogr.OFTInteger  # type: ignore[attr-defined]
    assert from_addr.GetDomainName() == "AddressNumber"  # type: ignore[attr-defined]

    discrp = _field_defn(layer, "DiscrpAgID")
    assert discrp.GetDomainName() == "AgencyID"  # type: ignore[attr-defined]
    agency = ds.GetFieldDomain("AgencyID")
    assert agency is not None
    assert AGENCY in agency.GetEnumeration()
    ds = None


def test_is_nena_layer() -> None:
    assert is_nena_layer("RoadCenterLine", ["NGUID", "St_Name"])
    assert is_nena_layer("SiteStructureAddressPoint", ["DiscrpAgID"])
    assert not is_nena_layer("RoadCenterLine", ["name", "speed"])
    assert not is_nena_layer("people", ["NGUID"])


def test_geopackage_gets_nena_widths_and_domains(tmp_path: pathlib.Path) -> None:
    src = _nena_source(tmp_path)
    out = tmp_path / "roads.gpkg"
    WriteGeopackage({"path": str(out), "layer_name": "RoadCenterLine"}).run({"in": src})
    _assert_nena_schema(out, "RoadCenterLine")


def test_filegdb_gets_nena_widths_and_domains(tmp_path: pathlib.Path) -> None:
    src = _nena_source(tmp_path)
    out = tmp_path / "roads.gdb"
    WriteFileGeodatabase({"path": str(out), "layer_name": "RoadCenterLine"}).run({"in": src})
    _assert_nena_schema(out, "RoadCenterLine")


def test_plain_layer_keeps_default_schema(tmp_path: pathlib.Path) -> None:
    src = _nena_source(tmp_path)
    out = tmp_path / "plain.gpkg"
    WriteGeopackage({"path": str(out), "layer_name": "roads"}).run({"in": src})
    ds = ogr.Open(str(out))
    assert ds is not None
    layer = ds.GetLayerByName("roads")
    assert layer is not None
    assert _field_defn(layer, "A1_L").GetWidth() == 0  # type: ignore[attr-defined]
    ds = None
