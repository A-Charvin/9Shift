"""Tests for post-transform NG911 validation checks."""

from __future__ import annotations

import pathlib
from typing import Any

import pytest

from nineshift.backends import DuckDBBackend
from nineshift.engine.ng911_validate import (
    validate_admin,
    validate_containment,
    validate_pair,
    validate_point_side,
    validate_relation,
    validate_segmentation,
)


def _register(backend: DuckDBBackend, alias: str, values_sql: str, cols: str) -> str:
    rel = backend.sql(f"SELECT * FROM (VALUES {values_sql}) AS t({cols})")
    backend.register(alias, rel)
    return alias


def _schema_file(tmp_path: pathlib.Path, broken: bool) -> str:
    """A small RoadCenterLine GPKG, schema-correct or deliberately broken."""
    ogr = pytest.importorskip("osgeo.ogr")
    path = tmp_path / ("broken.gpkg" if broken else "good.gpkg")
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(path))
    layer = ds.CreateLayer("RoadCenterLine", None, ogr.wkbLineString)

    def add(name: str, width: int, nullable: bool, domain: str = "") -> None:
        fd = ogr.FieldDefn(name, ogr.OFTString)
        fd.SetWidth(width)
        fd.SetNullable(nullable)
        if domain:
            fd.SetDomainName(domain)
        layer.CreateField(fd)

    add("NGUID", 10 if broken else 254, False)
    add("DiscrpAgID", 100, False, "AgencyID")
    add(
        "A1_L",
        1 if broken else 2,
        broken,
        "" if broken else "AdministrativeLevels1",
    )
    fd = ogr.FieldDefn("FromAddr_L", ogr.OFTInteger)
    fd.SetDomainName("AddressNumber")
    fd.SetNullable(False)
    layer.CreateField(fd)
    ds.AddFieldDomain(ogr.CreateCodedFieldDomain(
        "AdministrativeLevels1", "A1", ogr.OFTString, ogr.OFSTNone, {"ON": "Ontario"}
    ))
    ds.AddFieldDomain(ogr.CreateCodedFieldDomain(
        "AgencyID", "Agency", ogr.OFTString, ogr.OFSTNone, {"example.gov": "example.gov"}
    ))
    ds.AddFieldDomain(ogr.CreateRangeFieldDomain(
        "AddressNumber", "Address", ogr.OFTInteger, ogr.OFSTNone, 0, True, 999999, True
    ))
    ds = None
    return str(path)


def _validate_schema_file(path: str) -> dict[str, Any]:
    from nineshift.engine.model import load_spatial

    backend = DuckDBBackend.create()
    load_spatial(backend.connection)
    posix = path.replace("\\", "/")
    backend.register("v", backend.sql(f"SELECT * FROM ST_Read('{posix}')"))
    return validate_relation(
        backend.connection, "v", "RoadCenterLine", schema_path=path
    )


def test_declared_schema_checks_pass_on_correct_file(tmp_path: pathlib.Path) -> None:
    report = _validate_schema_file(_schema_file(tmp_path, broken=False))
    assert [c["name"] for c in report["checks"] if c["name"].startswith("schema-")] == []


def test_declared_schema_checks_flag_broken_file(tmp_path: pathlib.Path) -> None:
    report = _validate_schema_file(_schema_file(tmp_path, broken=True))
    by_name = {c["name"]: c for c in report["checks"]}
    assert "NGUID" in by_name["schema-width"]["details"]
    assert "A1_L" in by_name["schema-width"]["details"]
    assert "A1_L" in by_name["schema-domain"]["details"]
    assert "A1_L" in by_name["schema-nullable"]["details"]


def _ssap_backend() -> DuckDBBackend:
    backend = DuckDBBackend.create()
    _register(
        backend,
        "ssap",
        "("
        "'urn:emergency:uid:gis:SSAP:1:example.gov', 'CA', 'ON', 100, 'Main', 'Street', "
        "ST_GeomFromText('POINT (0 0)'), '2026-01-01 00:00:00'), "
        "('urn:emergency:uid:gis:SSAP:1:example.gov', NULL, 'ON', 100, 'Main', 'ST', "
        "ST_GeomFromText('POINT (1 1)'), '2026-01-01 00:00:00'), "
        "('bad-nguid', 'CA', 'ON', 9999, 'Nowhere', 'Street', "
        "ST_GeomFromText('POINT (2 2)'), '2026-01-01 00:00:00')",
        "NGUID, Country, A1, Add_Number, St_Name, St_PosTyp, geom, DateUpdate",
    )
    # DiscrpAgID required too - add via second registration is complex; the
    # validator treats missing columns as Critical missing-fields, so include
    # it by registering a widened view instead.
    backend.sql(
        "CREATE VIEW ssap_full AS SELECT *, 'example.gov' AS DiscrpAgID FROM ssap"
    )
    backend.register("ssapv", backend.sql("SELECT * FROM ssap_full"))
    return backend


def test_ssap_critical_and_domain_checks() -> None:
    backend = _ssap_backend()
    report = validate_relation(backend.connection, "ssapv", "SiteStructureAddressPoint")
    by_name = {c["name"]: c for c in report["checks"]}
    assert by_name["required-empty"]["severity"] == "Critical"
    assert by_name["required-empty"]["details"]["Country"] == 1
    assert by_name["nguid-not-unique"]["severity"] == "Critical"
    assert by_name["nguid-not-unique"]["count"] == 1
    assert by_name["nguid-malformed"]["count"] == 1
    assert by_name["domain:St_PosTyp"]["severity"] == "Severe"
    assert report["summary"]["Critical"] >= 3


def test_rcl_range_and_parity_checks() -> None:
    backend = DuckDBBackend.create()
    _register(
        backend,
        "rcl",
        "("
        "'urn:emergency:uid:gis:RCL:1:example.gov', 500, 100, 501, 199, 'E', 'O', "
        "'Main', 'CA', 'ON', ST_GeomFromText('LINESTRING (0 0, 1 1)'), "
        "'2026-01-01 00:00:00', 'example.gov'), "
        "('urn:emergency:uid:gis:RCL:2:example.gov', 100, 100, 101, 101, 'E', 'E', "
        "'Side', 'CA', 'ON', ST_GeomFromText('LINESTRING (0 0, 2 2)'), "
        "'2026-01-01 00:00:00', 'example.gov')",
        "NGUID, FromAddr_L, ToAddr_L, FromAddr_R, ToAddr_R, Parity_L, Parity_R, "
        "St_Name, Country_L, A1_L, geom, DateUpdate, DiscrpAgID",
    )
    backend.sql(
        "CREATE VIEW rcl_full AS SELECT *, 'CA' AS Country_R, 'ON' AS A1_R FROM rcl"
    )
    backend.register("rclv", backend.sql("SELECT * FROM rcl_full"))
    report = validate_relation(backend.connection, "rclv", "RoadCenterLine")
    by_name = {c["name"]: c for c in report["checks"]}
    # Reversed (From > To) is Warning: carriers list only negative ranges
    # as Severe; digitising against the numbering direction is legitimate.
    assert by_name["range-reversed:FromAddr_L"]["severity"] == "Warning"
    # Row1: stored Parity_L=E but range 500-100 endpoints even/even -> E ok;
    # Row2: single-number ranges -> Warning range-single present.
    assert "range-single:FromAddr_L" in by_name
    # Row2 stored Parity_R=E but expected O (101) -> mismatch Warning.
    assert "parity-mismatch:Parity_R" in by_name
    assert "parity-same-both-sides" in by_name


def test_range_overlap_ignores_no_range_neighbours() -> None:
    """A 0-0 (Parity Z) connector must not invent an overlap on its neighbour."""
    backend = DuckDBBackend.create()
    _register(
        backend,
        "rcl",
        "("
        "'urn:emergency:uid:gis:RCL:1:example.gov', 100, 200, 100, 200, 'E', 'E', "
        "'Main', 'CA', 'CA', 'ON', 'ON', ST_GeomFromText('LINESTRING (0 0, 1 1)'), "
        "'2026-01-01 00:00:00', 'example.gov'), "
        "('urn:emergency:uid:gis:RCL:2:example.gov', 0, 0, 0, 0, 'Z', 'Z', "
        "'Main', 'CA', 'CA', 'ON', 'ON', ST_GeomFromText('LINESTRING (1 1, 2 2)'), "
        "'2026-01-01 00:00:00', 'example.gov')",
        "NGUID, FromAddr_L, ToAddr_L, FromAddr_R, ToAddr_R, Parity_L, Parity_R, "
        "St_Name, Country_L, Country_R, A1_L, A1_R, geom, DateUpdate, DiscrpAgID",
    )
    backend.register("rclv", backend.sql("SELECT * FROM rcl"))
    report = validate_relation(backend.connection, "rclv", "RoadCenterLine")
    names = {c["name"] for c in report["checks"]}
    assert "range-overlap-connected" not in names


def test_range_overlap_tolerates_reversed_digitisation() -> None:
    """Disjoint ranges meeting high-to-low are a direction reset, not overlap."""
    backend = DuckDBBackend.create()
    _register(
        backend,
        "rcl",
        "("
        "'urn:emergency:uid:gis:RCL:1:example.gov', 2009, 2049, 2010, 2050, 'O', 'E', "
        "'Lagoon', 'CA', 'CA', 'ON', 'ON', ST_GeomFromText('LINESTRING (0 0, 1 1)'), "
        "'2026-01-01 00:00:00', 'example.gov'), "
        "('urn:emergency:uid:gis:RCL:2:example.gov', 2001, 2007, 2000, 2008, 'O', 'E', "
        "'Lagoon', 'CA', 'CA', 'ON', 'ON', ST_GeomFromText('LINESTRING (1 1, 2 2)'), "
        "'2026-01-01 00:00:00', 'example.gov')",
        "NGUID, FromAddr_L, ToAddr_L, FromAddr_R, ToAddr_R, Parity_L, Parity_R, "
        "St_Name, Country_L, Country_R, A1_L, A1_R, geom, DateUpdate, DiscrpAgID",
    )
    backend.register("rclv", backend.sql("SELECT * FROM rcl"))
    report = validate_relation(backend.connection, "rclv", "RoadCenterLine")
    names = {c["name"] for c in report["checks"]}
    assert "range-overlap-connected" not in names
    assert "range-gap-connected" not in names


def test_continuity_handles_missing_endpoint() -> None:
    """A range with one endpoint missing must not crash the continuity pass."""
    backend = DuckDBBackend.create()
    _register(
        backend,
        "rcl",
        "('urn:1', 'Main', 'Street', 100, 199, 101, 199, "
        "ST_GeomFromText('LINESTRING (0 0, 1 0)')), "
        "('urn:2', 'Main', 'Street', 201, NULL, 202, NULL, "
        "ST_GeomFromText('LINESTRING (1 0, 2 0)'))",
        "NGUID, St_Name, St_PosTyp, FromAddr_L, ToAddr_L, FromAddr_R, ToAddr_R, geom",
    )
    report = validate_relation(backend.connection, "rcl", "RoadCenterLine")
    assert report["rows"] == 2


def test_predicates_kept_only_on_request() -> None:
    backend = _ssap_backend()
    plain = validate_relation(backend.connection, "ssapv", "SiteStructureAddressPoint")
    assert all("where" not in c for c in plain["checks"])
    kept = validate_relation(
        backend.connection,
        "ssapv",
        "SiteStructureAddressPoint",
        keep_predicates=True,
    )
    assert any(c.get("where") for c in kept["checks"])


def test_fishbone_pair_flags_out_of_range() -> None:
    backend = _ssap_backend()
    _register(
        backend,
        "rcl",
        "("
        "'urn:emergency:uid:gis:RCL:9:example.gov', 90, 110, 91, 111, 'Main', "
        "ST_GeomFromText('LINESTRING (0 0, 1 1)'))",
        "NGUID, FromAddr_L, ToAddr_L, FromAddr_R, ToAddr_R, St_Name, geom",
    )
    result = validate_pair(backend.connection, "ssapv", "rcl")
    # Fishbone is a source-data diagnostic, not a delivery gate.
    assert result["severity"] == "Warning"
    # 100 Main is in range; 9999 Nowhere matches no street -> 1 unmatched
    # (the duplicate-key row shares number/street and is also in range).
    assert result["count"] == 1
    assert result["samples"] == ["bad-nguid"]


def test_ssap_civic_minimum_and_addcode() -> None:
    backend = DuckDBBackend.create()
    _register(
        backend,
        "ssap",
        "("
        "'urn:emergency:uid:gis:SSAP:1:example.gov', 'CA', 'ON', 100, 'Main', '', "
        "'ON1', ST_GeomFromText('POINT (0 0)'), 'example.gov'), "
        "('urn:emergency:uid:gis:SSAP:2:example.gov', 'CA', 'ON', NULL, NULL, NULL, "
        "NULL, ST_GeomFromText('POINT (1 1)'), 'example.gov')",
        "NGUID, Country, A1, Add_Number, St_Name, Site, AddCode, geom, DiscrpAgID",
    )
    report = validate_relation(backend.connection, "ssap", "SiteStructureAddressPoint")
    by_name = {c["name"]: c for c in report["checks"]}
    # Row 2 has no thoroughfare+number and no Site/Structure/LocMarker.
    assert by_name["civic-minimum"]["severity"] == "Severe"
    assert by_name["civic-minimum"]["count"] == 1
    # Only row 2's AddCode is blank.
    assert by_name["addcode-blank"]["severity"] == "Warning"
    assert by_name["addcode-blank"]["count"] == 1


def test_nguid_wrong_indicator_is_malformed() -> None:
    backend = DuckDBBackend.create()
    _register(
        backend,
        "ssap",
        "('urn:emergency:uid:gis:RCL:1:example.gov', 'example.gov', "
        "'2026-01-01 00:00:00', ST_GeomFromText('POINT (0 0)'))",
        "NGUID, DiscrpAgID, DateUpdate, geom",
    )
    report = validate_relation(backend.connection, "ssap", "SiteStructureAddressPoint")
    by_name = {c["name"]: c for c in report["checks"]}
    assert by_name["nguid-malformed"]["count"] == 1


def test_rcl_speedlimit_range_domain() -> None:
    backend = DuckDBBackend.create()
    _register(
        backend,
        "rcl",
        "("
        "'urn:emergency:uid:gis:RCL:1:example.gov', 100, 199, 101, 199, 'O', 'O', "
        "'Main', 'CA', 'ON', 40, ST_GeomFromText('LINESTRING (0 0, 1 1)'), "
        "'2026-01-01 00:00:00'), "
        "('urn:emergency:uid:gis:RCL:2:example.gov', 100, 199, 101, 199, 'O', 'O', "
        "'King', 'CA', 'ON', 1500, ST_GeomFromText('LINESTRING (0 0, 2 2)'), "
        "'2026-01-01 00:00:00')",
        "NGUID, FromAddr_L, ToAddr_L, FromAddr_R, ToAddr_R, Parity_L, Parity_R, "
        "St_Name, Country_L, A1_L, SpeedLimit, geom, DateUpdate",
    )
    backend.sql(
        "CREATE VIEW rcl_full AS SELECT *, 'CA' AS Country_R, 'ON' AS A1_R, "
        "'example.gov' AS DiscrpAgID FROM rcl"
    )
    backend.register("rclv", backend.sql("SELECT * FROM rcl_full"))
    report = validate_relation(backend.connection, "rclv", "RoadCenterLine")
    by_name = {c["name"]: c for c in report["checks"]}
    assert by_name["domain:SpeedLimit"]["severity"] == "Severe"
    assert by_name["domain:SpeedLimit"]["count"] == 1


def test_multi_geometry_is_not_wrong_type() -> None:
    backend = DuckDBBackend.create()
    _register(
        backend,
        "rcl",
        "('urn:emergency:uid:gis:RCL:1:example.gov', 'example.gov', "
        "'2026-01-01 00:00:00', ST_GeomFromText('MULTILINESTRING ((0 0, 1 1), (2 2, 3 3))'))",
        "NGUID, DiscrpAgID, DateUpdate, geom",
    )
    report = validate_relation(backend.connection, "rcl", "RoadCenterLine")
    assert "geometry-type" not in {c["name"] for c in report["checks"]}


def test_service_uri_format_flagged() -> None:
    backend = DuckDBBackend.create()
    _register(
        backend,
        "psap",
        "("
        "'urn:emergency:uid:gis:Psap:1:example.gov', 'example.gov', "
        "'2026-01-01 00:00:00', 'sips:sos.psap@psap.example.gov', "
        "ST_GeomFromText('POLYGON ((0 0, 1 0, 1 1, 0 1, 0 0))')), "
        "('urn:emergency:uid:gis:Psap:2:example.gov', 'example.gov', "
        "'2026-01-01 00:00:00', 'psap.example.gov', "
        "ST_GeomFromText('POLYGON ((0 0, 1 0, 1 1, 0 1, 0 0))'))",
        "NGUID, DiscrpAgID, DateUpdate, ServiceURI, geom",
    )
    report = validate_relation(backend.connection, "psap", "PsapPolygon")
    by_name = {c["name"]: c for c in report["checks"]}
    assert by_name["service-uri-format"]["severity"] == "Warning"
    assert by_name["service-uri-format"]["count"] == 1


def test_polygon_overlap_flagged_but_shared_edge_ok() -> None:
    backend = DuckDBBackend.create()
    _register(
        backend,
        "psap",
        "("
        "'urn:emergency:uid:gis:Psap:1:example.gov', 'example.gov', "
        "'2026-01-01 00:00:00', ST_GeomFromText('POLYGON ((0 0, 2 0, 2 2, 0 2, 0 0))')), "
        "('urn:emergency:uid:gis:Psap:2:example.gov', 'example.gov', "
        "'2026-01-01 00:00:00', ST_GeomFromText('POLYGON ((1 1, 3 1, 3 3, 1 3, 1 1))')), "
        "('urn:emergency:uid:gis:Psap:3:example.gov', 'example.gov', "
        "'2026-01-01 00:00:00', ST_GeomFromText('POLYGON ((3 0, 4 0, 4 2, 3 2, 3 0))'))",
        "NGUID, DiscrpAgID, DateUpdate, geom",
    )
    report = validate_relation(backend.connection, "psap", "PsapPolygon")
    by_name = {c["name"]: c for c in report["checks"]}
    # P1/P2 overlap with area; P3 only shares an edge with P2 -> clean.
    assert by_name["boundary-overlap"]["severity"] == "Severe"
    assert by_name["boundary-overlap"]["count"] == 2


def test_segmentation_flags_boundary_crossing_segment() -> None:
    backend = DuckDBBackend.create()
    _register(
        backend,
        "a3",
        "('West', ST_GeomFromText('POLYGON ((0 0, 1 0, 1 1, 0 1, 0 0))')), "
        "('East', ST_GeomFromText('POLYGON ((1 0, 2 0, 2 1, 1 1, 1 0))'))",
        "A3, geom",
    )
    _register(
        backend,
        "rcl",
        "('urn:emergency:uid:gis:RCL:1:example.gov', "
        "ST_GeomFromText('LINESTRING (0.25 0.5, 1.75 0.5)')), "
        "('urn:emergency:uid:gis:RCL:2:example.gov', "
        "ST_GeomFromText('LINESTRING (0.1 0.2, 0.9 0.2)')), "
        "('urn:emergency:uid:gis:RCL:3:example.gov', "
        "ST_GeomFromText('LINESTRING (0.5 0.5, 1.0 0.5)'))",
        "NGUID, geom",
    )
    result = validate_segmentation(backend.connection, "rcl", "a3", "A3")
    assert result["severity"] == "Severe"
    # Only segment 1 runs through both polygons; segment 3 touches the
    # boundary at its endpoint only (zero length in East) -> clean.
    assert result["count"] == 1
    assert result["samples"] == ["urn:emergency:uid:gis:RCL:1:example.gov"]


def test_place_type_uses_ca_free_domain() -> None:
    backend = DuckDBBackend.create()
    _register(
        backend,
        "ssap",
        "('urn:emergency:uid:gis:SSAP:1:example.gov', 'example.gov', "
        "'2026-01-01 00:00:00', 'CA', 'ON', 'aéroport', "
        "ST_GeomFromText('POINT (0 0)'))",
        "NGUID, DiscrpAgID, DateUpdate, Country, A1, Place_Type, geom",
    )
    report = validate_relation(backend.connection, "ssap", "SiteStructureAddressPoint")
    assert "domain:Place_Type" not in {c["name"] for c in report["checks"]}


def test_avcard_uri_format_flagged() -> None:
    backend = DuckDBBackend.create()
    _register(
        backend,
        "psap",
        "('urn:emergency:uid:gis:Psap:1:example.gov', 'example.gov', "
        "'2026-01-01 00:00:00', 'vcard.example.gov', "
        "ST_GeomFromText('POLYGON ((0 0, 1 0, 1 1, 0 1, 0 0))'))",
        "NGUID, DiscrpAgID, DateUpdate, AVcard_URI, geom",
    )
    report = validate_relation(backend.connection, "psap", "PsapPolygon")
    by_name = {c["name"]: c for c in report["checks"]}
    assert by_name["uri-format:AVcard_URI"]["severity"] == "Warning"
    assert by_name["uri-format:AVcard_URI"]["count"] == 1


def _ssap_minimal(backend: DuckDBBackend, rows_sql: str, cols: str) -> str:
    _register(backend, "ssapx", rows_sql, cols)
    return "ssapx"


def test_type_mismatch_is_critical() -> None:
    backend = DuckDBBackend.create()
    alias = _ssap_minimal(
        backend,
        "('urn:emergency:uid:gis:SSAP:1:example.gov', 'example.gov', "
        "'2026-01-01 00:00:00', 'CA', 'ON', '100', ST_GeomFromText('POINT (0 0)'))",
        "NGUID, DiscrpAgID, DateUpdate, Country, A1, Add_Number, geom",
    )
    report = validate_relation(backend.connection, alias, "SiteStructureAddressPoint")
    by_name = {c["name"]: c for c in report["checks"]}
    # Add_Number must be INTEGER in the schema; TEXT storage is a gate failure.
    assert by_name["type-mismatch"]["severity"] == "Critical"
    assert "Add_Number" in by_name["type-mismatch"]["details"]


def test_projection_must_be_wgs84() -> None:
    backend = DuckDBBackend.create()
    alias = _ssap_minimal(
        backend,
        "('urn:emergency:uid:gis:SSAP:1:example.gov', 'example.gov', "
        "'2026-01-01 00:00:00', 'CA', 'ON', "
        "CAST(ST_GeomFromText('POINT (0 0)') AS GEOMETRY('EPSG:26918')))",
        "NGUID, DiscrpAgID, DateUpdate, Country, A1, geom",
    )
    report = validate_relation(backend.connection, alias, "SiteStructureAddressPoint")
    by_name = {c["name"]: c for c in report["checks"]}
    assert by_name["projection"]["severity"] == "Severe"
    assert "26918" in by_name["projection"]["message"]


def test_blank_strings_and_postal_format() -> None:
    backend = DuckDBBackend.create()
    alias = _ssap_minimal(
        backend,
        "('urn:emergency:uid:gis:SSAP:1:example.gov', 'example.gov', "
        "'2026-01-01 00:00:00', 'CA', 'ON', 100, 'Main', '12345', ' ', "
        "ST_GeomFromText('POINT (0 0)')), "
        "('urn:emergency:uid:gis:SSAP:2:example.gov', 'example.gov', "
        "'2026-01-01 00:00:00', 'CA', 'ON', 102, 'King', 'K7L 3N6', 'QueensU', "
        "ST_GeomFromText('POINT (1 1)'))",
        "NGUID, DiscrpAgID, DateUpdate, Country, A1, Add_Number, St_Name, "
        "Post_Code, Site, geom",
    )
    report = validate_relation(backend.connection, alias, "SiteStructureAddressPoint")
    by_name = {c["name"]: c for c in report["checks"]}
    assert by_name["blank-strings"]["count"] == 1
    assert by_name["postal-format:Post_Code"]["count"] == 1


def test_rcl_geometry_hygiene_checks() -> None:
    backend = DuckDBBackend.create()
    _register(
        backend,
        "rcl",
        "('urn:emergency:uid:gis:RCL:1:example.gov', 'example.gov', "
        "'2026-01-01 00:00:00', ST_GeomFromText('LINESTRING (0 0, 0.00005 0)')), "
        "('urn:emergency:uid:gis:RCL:2:example.gov', 'example.gov', "
        "'2026-01-01 00:00:00', ST_GeomFromText('LINESTRING (0 0, 2 2, 2 0, 0 2)')), "
        "('urn:emergency:uid:gis:RCL:3:example.gov', 'example.gov', "
        "'2026-01-01 00:00:00', ST_GeomFromText('LINESTRING (5 5, 6 6, 6 6, 7 7)')), "
        "('urn:emergency:uid:gis:RCL:4:example.gov', 'example.gov', "
        "'2026-01-01 00:00:00', ST_GeomFromText('LINESTRING (0 0, 0.00005 0)'))",
        "NGUID, DiscrpAgID, DateUpdate, geom",
    )
    report = validate_relation(backend.connection, "rcl", "RoadCenterLine")
    by_name = {c["name"]: c for c in report["checks"]}
    assert by_name["short-feature"]["count"] == 2  # segments 1 and 4 (~5 m)
    assert by_name["self-intersection"]["count"] == 1  # bowtie segment 2
    assert by_name["duplicate-vertex"]["count"] == 1  # repeated vertex in 3
    assert by_name["duplicate-geometry"]["count"] == 2  # segments 1 and 4 identical


def test_sliver_and_boundary_gaps() -> None:
    backend = DuckDBBackend.create()
    _register(
        backend,
        "psap",
        "('urn:emergency:uid:gis:Psap:1:example.gov', 'example.gov', "
        "'2026-01-01 00:00:00', "
        "ST_GeomFromText('POLYGON ((0 0, 10 0, 10 0.000001, 0 0.000001, 0 0))')), "
        "('urn:emergency:uid:gis:Psap:2:example.gov', 'example.gov', "
        "'2026-01-01 00:00:00', ST_GeomFromText('POLYGON ((0 0, 3 0, 3 1, 0 1, 0 0))')), "
        "('urn:emergency:uid:gis:Psap:3:example.gov', 'example.gov', "
        "'2026-01-01 00:00:00', ST_GeomFromText('POLYGON ((0 1, 1 1, 1 3, 0 3, 0 1))')), "
        "('urn:emergency:uid:gis:Psap:4:example.gov', 'example.gov', "
        "'2026-01-01 00:00:00', ST_GeomFromText('POLYGON ((2 1, 3 1, 3 3, 2 3, 2 1))')), "
        "('urn:emergency:uid:gis:Psap:5:example.gov', 'example.gov', "
        "'2026-01-01 00:00:00', ST_GeomFromText('POLYGON ((0 2, 3 2, 3 3, 0 3, 0 2))'))",
        "NGUID, DiscrpAgID, DateUpdate, geom",
    )
    report = validate_relation(backend.connection, "psap", "PsapPolygon")
    by_name = {c["name"]: c for c in report["checks"]}
    assert by_name["sliver"]["count"] == 1
    # The four tiling polygons enclose a 1x1 hole at (1..2, 1..2).
    assert by_name["boundary-gaps"]["severity"] == "Severe"
    assert by_name["boundary-gaps"]["count"] == 1


def test_range_continuity_connected_segments() -> None:
    backend = DuckDBBackend.create()
    _register(
        backend,
        "rcl",
        "('urn:emergency:uid:gis:RCL:1:example.gov', 'Main', 'Street', 100, 199, 100, 198, "
        "ST_GeomFromText('LINESTRING (0 0, 1 0)')), "
        "('urn:emergency:uid:gis:RCL:2:example.gov', 'Main', 'Street', 150, 250, 151, 251, "
        "ST_GeomFromText('LINESTRING (1 0, 2 0)')), "
        "('urn:emergency:uid:gis:RCL:3:example.gov', 'King', 'Street', 100, 199, 101, 199, "
        "ST_GeomFromText('LINESTRING (3 0, 4 0)')), "
        "('urn:emergency:uid:gis:RCL:4:example.gov', 'King', 'Street', 210, 310, 211, 311, "
        "ST_GeomFromText('LINESTRING (4 0, 5 0)'))",
        "NGUID, St_Name, St_PosTyp, FromAddr_L, ToAddr_L, FromAddr_R, ToAddr_R, geom",
    )
    report = validate_relation(backend.connection, "rcl", "RoadCenterLine")
    by_name = {c["name"]: c for c in report["checks"]}
    # Main St: next From_L 150 < prev To_L 199 -> overlap at shared node.
    assert by_name["range-overlap-connected"]["severity"] == "Severe"
    assert by_name["range-overlap-connected"]["count"] == 1
    assert by_name["range-overlap-connected"]["samples"] == [
        "urn:emergency:uid:gis:RCL:1:example.gov"
    ]
    # King St: next From_L 210 vs prev To_L 199 -> diff 11 > 2 -> gap.
    assert by_name["range-gap-connected"]["count"] == 1


def test_fishbone_skips_water_access() -> None:
    backend = DuckDBBackend.create()
    _register(
        backend,
        "ssap",
        "('urn:emergency:uid:gis:SSAP:1:example.gov', 100, 'Main', 'Street', "
        "ST_GeomFromText('POINT (0 0)')), "
        "('urn:emergency:uid:gis:SSAP:2:example.gov', 99999, 'SIMCOE ISLAND', 'Lake', "
        "ST_GeomFromText('POINT (1 1)')), "
        "('urn:emergency:uid:gis:SSAP:3:example.gov', 555, 'Nowhere', 'Street', "
        "ST_GeomFromText('POINT (2 2)'))",
        "NGUID, Add_Number, St_Name, St_PosTyp, geom",
    )
    _register(
        backend,
        "rcl",
        "('urn:emergency:uid:gis:RCL:1:example.gov', 90, 110, 91, 111, 'Main', 'Street', "
        "ST_GeomFromText('LINESTRING (0 0, 1 0)'))",
        "NGUID, FromAddr_L, ToAddr_L, FromAddr_R, ToAddr_R, St_Name, St_PosTyp, geom",
    )
    result = validate_pair(backend.connection, "ssap", "rcl")
    # WAO row skipped; only the unmatched Nowhere row flags.
    assert result["count"] == 1
    assert result["samples"] == ["urn:emergency:uid:gis:SSAP:3:example.gov"]


def test_point_side_and_parity() -> None:
    backend = DuckDBBackend.create()
    _register(
        backend,
        "rcl",
        "('urn:emergency:uid:gis:RCL:1:example.gov', 'Main', 'Street', "
        "100, 199, 101, 199, 'O', 'E', "
        "ST_GeomFromText('LINESTRING (0 0, 10 0)'))",
        "NGUID, St_Name, St_PosTyp, FromAddr_L, ToAddr_L, FromAddr_R, ToAddr_R, "
        "Parity_L, Parity_R, geom",
    )
    _register(
        backend,
        "ssap",
        # A: 101 north/left, in L range 100-199, parity O matches -> clean
        "('urn:a', 101, 'Main', 'Street', ST_GeomFromText('POINT (5 1)')), "
        # B: 102 north/left, in L range, parity O but even -> flag
        "('urn:b', 102, 'Main', 'Street', ST_GeomFromText('POINT (5 1)')), "
        # C: 101 south/right, in R range 101-199, parity E but odd -> flag
        "('urn:c', 101, 'Main', 'Street', ST_GeomFromText('POINT (5 -1)')), "
        # D: 100 south/right, not in R range but in L range -> side flag
        "('urn:d', 100, 'Main', 'Street', ST_GeomFromText('POINT (5 -1)')), "
        # E: water access -> skipped despite odd placement
        "('urn:e', 100, 'SIMCOE ISLAND', 'Lake', ST_GeomFromText('POINT (5 -1)'))",
        "NGUID, Add_Number, St_Name, St_PosTyp, geom",
    )
    result = validate_point_side(backend.connection, "ssap", "rcl")
    # Diagnostic (source-data QA), not a delivery gate -> Warning.
    assert result["severity"] == "Warning"
    assert result["count"] == 3
    assert set(result["samples"]) == {"urn:b", "urn:c", "urn:d"}


def test_rcl_network_hygiene() -> None:
    backend = DuckDBBackend.create()
    _register(
        backend,
        "rcl",
        # 1: networked pair sharing node (1,0)
        "('urn:1', 'example.gov', '2026-01-01 00:00:00', "
        "ST_GeomFromText('LINESTRING (0 0, 1 0)')), "
        "('urn:2', 'example.gov', '2026-01-01 00:00:00', "
        "ST_GeomFromText('LINESTRING (1 0, 2 0)')), "
        # 3: floating (isolated)
        "('urn:3', 'example.gov', '2026-01-01 00:00:00', "
        "ST_GeomFromText('LINESTRING (10 10, 11 10)')), "
        # 4: kickback spike (reverses at middle vertex)
        "('urn:4', 'example.gov', '2026-01-01 00:00:00', "
        "ST_GeomFromText('LINESTRING (20 20, 21 20, 20.1 20.05)')), "
        # 5: unsnapped endpoint ~3.3 m north of segment 1's middle
        "('urn:5', 'example.gov', '2026-01-01 00:00:00', "
        "ST_GeomFromText('LINESTRING (0.5 0.00003, 0.5 1)'))",
        "NGUID, DiscrpAgID, DateUpdate, geom",
    )
    report = validate_relation(backend.connection, "rcl", "RoadCenterLine")
    by_name = {c["name"]: c for c in report["checks"]}
    assert by_name["kickback-spike"]["count"] == 1
    assert by_name["kickback-spike"]["samples"] == ["urn:4"]
    # Segments 1/2 connect to each other; 5's far endpoint touches nothing
    # but its near endpoint is within snap tolerance of seg 1 (connected
    # for floating purposes at 2 m? 0.00003 deg = 3.3 m > 2 m tol, so 5
    # is floating too) - floating = {3, 4?, 5}. Segment 4's endpoints are
    # far from everything -> floating. So floating = 3,4,5.
    assert set(by_name["floating-line"]["samples"]) >= {"urn:3"}
    assert "urn:1" not in by_name["floating-line"]["samples"]
    assert "urn:2" not in by_name["floating-line"]["samples"]
    assert by_name["unsnapped-endpoint"]["count"] >= 1
    assert "urn:5" in by_name["unsnapped-endpoint"]["samples"]


def test_duplicate_address_distinguishes_units() -> None:
    backend = DuckDBBackend.create()
    _register(
        backend,
        "ssap",
        "('urn:1', 100, 'Main', 'Street', 'Apt 1', 'example.gov', "
        "'2026-01-01 00:00:00', 'CA', 'ON', ST_GeomFromText('POINT (0 0)')), "
        "('urn:2', 100, 'Main', 'Street', 'Apt 2', 'example.gov', "
        "'2026-01-01 00:00:00', 'CA', 'ON', ST_GeomFromText('POINT (0 0)')), "
        "('urn:3', 100, 'Main', 'Street', 'Apt 1', 'example.gov', "
        "'2026-01-01 00:00:00', 'CA', 'ON', ST_GeomFromText('POINT (0 0)'))",
        "NGUID, Add_Number, St_Name, St_PosTyp, Unit, DiscrpAgID, DateUpdate, "
        "Country, A1, geom",
    )
    report = validate_relation(backend.connection, "ssap", "SiteStructureAddressPoint")
    by_name = {c["name"]: c for c in report["checks"]}
    # Apt 1 twice = one duplicate group; Apt 2 is a distinct address.
    assert by_name["duplicate-address"]["count"] == 1


def test_continuity_skips_reversed_digitisation() -> None:
    backend = DuckDBBackend.create()
    _register(
        backend,
        "rcl",
        # Segment 1 digitised in increasing direction, ends (1,0) at 199.
        "('urn:1', 'Main', 'Street', 100, 199, 101, 199, "
        "ST_GeomFromText('LINESTRING (0 0, 1 0)')), "
        # Segment 2 digitised REVERSED (From 299 at shared node -> 201):
        # end->start diff would falsely fire without the reversed guard.
        "('urn:2', 'Main', 'Street', 299, 201, 298, 202, "
        "ST_GeomFromText('LINESTRING (1 0, 2 0)'))",
        "NGUID, St_Name, St_PosTyp, FromAddr_L, ToAddr_L, FromAddr_R, ToAddr_R, geom",
    )
    report = validate_relation(backend.connection, "rcl", "RoadCenterLine")
    names = {c["name"] for c in report["checks"]}
    assert "range-overlap-connected" not in names
    assert "range-gap-connected" not in names


def test_ssap_admin_match_and_outside() -> None:
    backend = DuckDBBackend.create()
    _register(
        backend,
        "a3",
        "('Kingston', ST_GeomFromText('POLYGON ((0 0, 10 0, 10 10, 0 10, 0 0))'))",
        "A3, geom",
    )
    _register(
        backend,
        "ssap",
        "('urn:ok', 'Kingston', ST_GeomFromText('POINT (5 5)')), "
        "('urn:bad', 'Toronto', ST_GeomFromText('POINT (5 5)')), "
        "('urn:out', 'Kingston', ST_GeomFromText('POINT (50 50)'))",
        "NGUID, A3, geom",
    )
    checks = {
        c["name"]: c
        for c in validate_admin(
            backend.connection, "ssap", "SiteStructureAddressPoint",
            "a3", "A3Polygon",
        )
    }
    assert checks["admin-match:A3"]["severity"] == "Severe"
    assert checks["admin-match:A3"]["count"] == 1
    assert checks["admin-outside:A3"]["count"] == 1


def test_rcl_admin_sides() -> None:
    backend = DuckDBBackend.create()
    _register(
        backend,
        "a3",
        "('NorthTown', ST_GeomFromText('POLYGON ((0 0, 10 0, 10 10, 0 10, 0 0))')), "
        "('SouthTown', ST_GeomFromText('POLYGON ((0 -10, 10 -10, 10 0, 0 0, 0 -10))'))",
        "A3, geom",
    )
    # Segment runs eastward along y=0 boundary: left=north (NorthTown),
    # right=south (SouthTown). A3_L wrong, A3_R right.
    _register(
        backend,
        "rcl",
        "('urn:1', 'WrongTown', 'SouthTown', "
        "ST_GeomFromText('LINESTRING (1 0, 9 0)'))",
        "NGUID, A3_L, A3_R, geom",
    )
    checks = {
        c["name"]: c
        for c in validate_admin(
            backend.connection, "rcl", "RoadCenterLine", "a3", "A3Polygon"
        )
    }
    assert checks["admin-side:A3_L"]["count"] == 1
    assert "admin-side:A3_R" not in checks


def test_containment() -> None:
    backend = DuckDBBackend.create()
    _register(
        backend,
        "poly",
        "('urn:p1', ST_GeomFromText('POLYGON ((0 0, 10 0, 10 10, 0 10, 0 0))'))",
        "NGUID, geom",
    )
    _register(
        backend,
        "ssap",
        "('urn:in', ST_GeomFromText('POINT (5 5)')), "
        "('urn:out', ST_GeomFromText('POINT (50 50)'))",
        "NGUID, geom",
    )
    result = validate_containment(backend.connection, "ssap", "poly")
    assert result["severity"] == "Severe"
    assert result["count"] == 1
    assert result["samples"] == ["urn:out"]


def test_fishbone_skips_when_candidate_is_wao() -> None:
    backend = DuckDBBackend.create()
    _register(
        backend,
        "ssap",
        "('urn:wao', 9999, 'Quarry', 'Street', ST_GeomFromText('POINT (0 0)')), "
        "('urn:bad', 8888, 'Nowhere', 'Street', ST_GeomFromText('POINT (1 1)'))",
        "NGUID, Add_Number, St_Name, St_PosTyp, geom",
    )
    _register(
        backend,
        "rcl",
        "('urn:r1', 90, 110, 91, 111, 'Quarry', 'Island', "
        "ST_GeomFromText('LINESTRING (0 0, 1 0)'))",
        "NGUID, FromAddr_L, ToAddr_L, FromAddr_R, ToAddr_R, St_Name, St_PosTyp, geom",
    )
    result = validate_pair(backend.connection, "ssap", "rcl")
    # Quarry point's only candidate is a water-access segment -> skipped;
    # the unmatched Nowhere point still flags.
    assert result["count"] == 1
    assert result["samples"] == ["urn:bad"]


def test_validate_unknown_layer_raises() -> None:
    backend = DuckDBBackend.create()
    _register(backend, "t", "('x')", "a")
    with pytest.raises(ValueError):
        validate_relation(backend.connection, "t", "NopeLayer")
