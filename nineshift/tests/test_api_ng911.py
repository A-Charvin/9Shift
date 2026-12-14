"""Tests for the /ng911/* wizard API endpoints."""

from __future__ import annotations

import json
import pathlib
import zipfile

import pytest
from fastapi.testclient import TestClient

from nineshift.api.main import app
from nineshift.engine.ng911_schema_data import DOMAINS, ca_fields

client = TestClient(app)


def test_layers_endpoint_lists_ca_profiles() -> None:
    res = client.get("/ng911/layers")
    assert res.status_code == 200
    layers = {layer["name"]: layer for layer in res.json()["layers"]}
    ssap = layers["SiteStructureAddressPoint"]
    assert len(ssap["fields"]) == len(ca_fields("SiteStructureAddressPoint")) == 56
    assert ssap["geometry"] == "POINT"


def test_domains_endpoint() -> None:
    res = client.get("/ng911/domains")
    assert res.status_code == 200
    domains = res.json()["domains"]
    assert domains["StreetNameType"] == list(DOMAINS["StreetNameType"])
    assert len(domains["StreetNameType"]) == 389


def test_suggest_endpoint() -> None:
    res = client.post(
        "/ng911/suggest",
        json={
            "layer": "SiteStructureAddressPoint",
            "fields": [{"name": "STREETNAME"}, {"name": "ADDRESS_NUMBER"}],
        },
    )
    assert res.status_code == 200
    body = res.json()
    by_target = {s["target"]: s for s in body["suggestions"]}
    assert by_target["St_Name"]["source"] == "STREETNAME"
    assert by_target["Add_Number"]["source"] == "ADDRESS_NUMBER"


def test_preview_endpoint_runs_builder() -> None:
    res = client.post(
        "/ng911/preview",
        json={
            "layer": "SiteStructureAddressPoint",
            "mappings": [
                {"target": "DiscrpAgID", "op": "constant", "constant": "example.gov"},
                {
                    "target": "DateUpdate",
                    "op": "constant",
                    "constant": "2026-01-01 00:00:00",
                },
                {"target": "NGUID", "sources": ["lid"]},
                {"target": "Country", "op": "constant", "constant": "CA"},
                {"target": "A1", "op": "constant", "constant": "ON"},
                {"target": "St_Name", "sources": ["body"]},
            ],
            "rows": [{"lid": "urn:x", "body": "Main"}],
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["rows"][0]["St_Name"] == "Main"
    assert body["required_nulls"]["Country"] == 0
    assert body["total_rows"] == 1


def test_preview_endpoint_mints_nguid() -> None:
    res = client.post(
        "/ng911/preview",
        json={
            "layer": "SiteStructureAddressPoint",
            "mappings": [
                {"target": "DiscrpAgID", "op": "constant", "constant": "example.gov"},
                {
                    "target": "DateUpdate",
                    "op": "constant",
                    "constant": "2026-01-01 00:00:00",
                },
                {"target": "NGUID", "sources": ["NGUID"]},
                {"target": "Country", "op": "constant", "constant": "CA"},
                {"target": "A1", "op": "constant", "constant": "ON"},
            ],
            "rows": [{"lid": "A1"}],
            "nguid": {
                "field": "lid",
                "layer_indicator": "SSAP",
                "agency_id": "example.gov",
            },
        },
    )
    assert res.status_code == 200
    assert res.json()["rows"][0]["NGUID"] == "urn:emergency:uid:gis:SSAP:A1:example.gov"


def _written_ssap_gpkg(tmp_path: pathlib.Path) -> pathlib.Path:
    from nineshift.backends import DuckDBBackend
    from nineshift.engine.model import FeatureTable
    from nineshift.engine.nodes.write_geopackage import WriteGeopackage
    from nineshift.engine.schema import FieldDef, FieldType, Schema

    backend = DuckDBBackend.create()
    rel = backend.sql(
        "SELECT * FROM (VALUES "
        "('urn:x', 'CA', 'ON', 1, 'Main', 'Street', ST_GeomFromText('POINT (0 0)'), "
        "'2026-01-01 00:00:00', 'example.gov')"
        ") AS t(NGUID, Country, A1, Add_Number, St_Name, St_PosTyp, geom, DateUpdate, DiscrpAgID)"
    )
    src = FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema(
            fields=(
                FieldDef("NGUID", FieldType.VARCHAR),
                FieldDef("Country", FieldType.VARCHAR),
                FieldDef("A1", FieldType.VARCHAR),
                FieldDef("Add_Number", FieldType.INTEGER),
                FieldDef("St_Name", FieldType.VARCHAR),
                FieldDef("St_PosTyp", FieldType.VARCHAR),
                FieldDef("geom", FieldType.GEOMETRY),
                FieldDef("DateUpdate", FieldType.TIMESTAMP),
                FieldDef("DiscrpAgID", FieldType.VARCHAR),
            ),
            geometry_field="geom",
            crs=None,
        ),
        backend=backend,
    )
    gpkg = tmp_path / "ssap.gpkg"
    WriteGeopackage({"path": str(gpkg), "layer_name": "SiteStructureAddressPoint"}).run(
        {"in": src}
    )
    return gpkg


def test_validate_endpoint_on_written_gpkg(tmp_path: pathlib.Path) -> None:
    gpkg = _written_ssap_gpkg(tmp_path)
    res = client.post(
        "/ng911/validate",
        json={"path": str(gpkg), "layer": "SiteStructureAddressPoint"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["layer"] == "SiteStructureAddressPoint"
    assert body["rows"] == 1
    names = {c["name"] for c in body["checks"]}
    assert "nguid-malformed" in names  # 'urn:x' fails the NGUID format


def test_validate_all_endpoint_checks_every_nena_layer(tmp_path: pathlib.Path) -> None:
    gpkg = _written_ssap_gpkg(tmp_path)
    res = client.post("/ng911/validate-all", json={"path": str(gpkg)})
    assert res.status_code == 200
    layers = res.json()["layers"]
    assert [entry["layer"] for entry in layers] == ["SiteStructureAddressPoint"]
    assert layers[0]["report"]["rows"] == 1


def test_preview_endpoint_derives_parity() -> None:
    res = client.post(
        "/ng911/preview",
        json={
            "layer": "RoadCenterLine",
            "mappings": [
                {"target": "DiscrpAgID", "op": "constant", "constant": "example.gov"},
                {
                    "target": "DateUpdate",
                    "op": "constant",
                    "constant": "2026-01-01 00:00:00",
                },
                {"target": "NGUID", "sources": ["lid"]},
                {"target": "FromAddr_L", "sources": ["lf"]},
                {"target": "ToAddr_L", "sources": ["lt"]},
                {"target": "FromAddr_R", "sources": ["rf"]},
                {"target": "ToAddr_R", "sources": ["rt"]},
                {"target": "Parity_L", "sources": ["Parity_L"]},
                {"target": "Parity_R", "sources": ["Parity_R"]},
                {"target": "St_Name", "sources": ["name"]},
                {"target": "Country_L", "op": "constant", "constant": "CA"},
                {"target": "Country_R", "op": "constant", "constant": "CA"},
                {"target": "A1_L", "op": "constant", "constant": "ON"},
                {"target": "A1_R", "op": "constant", "constant": "ON"},
            ],
            "rows": [
                {"lid": "seg1", "lf": "101", "lt": "199", "rf": "100", "rt": "198", "name": "Main"}
            ],
            "parity": {
                "left_from": "lf",
                "left_to": "lt",
                "right_from": "rf",
                "right_to": "rt",
            },
        },
    )
    assert res.status_code == 200
    row = res.json()["rows"][0]
    assert row["Parity_L"] == "O"
    assert row["Parity_R"] == "E"


def test_package_endpoint_zips_outputs(tmp_path: pathlib.Path) -> None:
    gpkg = tmp_path / "out.gpkg"
    gpkg.write_bytes(b"fake-gpkg")
    gdb = tmp_path / "out.gdb"
    gdb.mkdir()
    (gdb / "a.gdbtable").write_bytes(b"fake-table")
    res = client.post(
        "/ng911/package",
        json={
            "gdb_path": str(gdb),
            "gpkg_path": str(gpkg),
            "profile": {"place": "Frontenac", "layer": "SiteStructureAddressPoint"},
        },
    )
    assert res.status_code == 200
    zip_path = pathlib.Path(res.json()["path"])
    assert zip_path.exists()
    with zipfile.ZipFile(zip_path) as archive:
        names = archive.namelist()
        assert "manifest.json" in names
        assert "out.gpkg" in names
        manifest = json.loads(archive.read("manifest.json"))
    assert manifest["profile"]["place"] == "Frontenac"
    assert len(manifest["files"]) == 2
    # Snapshot is best-effort: fake files cannot be read, but the manifest
    # still carries a per-file snapshot entry instead of crashing.
    assert set(manifest["snapshots"]) == {"out.gpkg", "out.gdb"}


def test_package_endpoint_multi_layer_submission(tmp_path: pathlib.Path) -> None:
    files: dict[str, pathlib.Path] = {}
    for name in ("ssap.gpkg", "rcl.gpkg"):
        p = tmp_path / name
        p.write_bytes(b"fake")
        files[name] = p
    gdb = tmp_path / "multi.gdb"
    gdb.mkdir()
    (gdb / "a.gdbtable").write_bytes(b"fake-table")
    res = client.post(
        "/ng911/package",
        json={
            "layers": [
                {
                    "layer": "SiteStructureAddressPoint",
                    "gdb_path": str(gdb),
                    "gpkg_path": str(files["ssap.gpkg"]),
                },
                {
                    "layer": "RoadCenterLine",
                    "gdb_path": str(gdb),
                    "gpkg_path": str(files["rcl.gpkg"]),
                },
            ],
            "profile": {"place": "Frontenac"},
        },
    )
    assert res.status_code == 200
    assert res.json()["layers"] == ["SiteStructureAddressPoint", "RoadCenterLine"]
    zip_path = pathlib.Path(res.json()["path"])
    with zipfile.ZipFile(zip_path) as archive:
        names = archive.namelist()
        assert "ssap.gpkg" in names
        assert "rcl.gpkg" in names
        assert any(n.startswith("multi.gdb/") for n in names)
        manifest = json.loads(archive.read("manifest.json"))
    assert [e["layer"] for e in manifest["layers"]] == [
        "SiteStructureAddressPoint",
        "RoadCenterLine",
    ]
    # Shared gdb is zipped once but snapshotted per layer.
    assert "SiteStructureAddressPoint:multi.gdb" in manifest["snapshots"]
    assert "RoadCenterLine:multi.gdb" in manifest["snapshots"]
    assert len(manifest["files"]) == 3


def test_package_merges_layers_into_one_gdb(tmp_path: pathlib.Path) -> None:
    ogr = pytest.importorskip("osgeo.ogr")
    from nineshift.backends import DuckDBBackend
    from nineshift.engine.model import FeatureTable
    from nineshift.engine.nodes.write_gdb import WriteFileGeodatabase
    from nineshift.engine.schema import FieldDef, FieldType, Schema

    backend = DuckDBBackend.create()
    rel = backend.sql(
        "SELECT * FROM (VALUES "
        "('urn:1', 'ON', ST_GeomFromText('POINT (0 0)'))"
        ") AS t(NGUID, A1, geom)"
    )
    src = FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema(
            (
                FieldDef("NGUID", FieldType.VARCHAR),
                FieldDef("A1", FieldType.VARCHAR),
                FieldDef("geom", FieldType.GEOMETRY),
            ),
            geometry_field="geom",
        ),
        backend=backend,
    )
    gdbs: dict[str, pathlib.Path] = {}
    for layer in ("RoadCenterLine", "SiteStructureAddressPoint"):
        path = tmp_path / f"{layer}.gdb"
        WriteFileGeodatabase({"path": str(path), "layer_name": layer}).run({"in": src})
        gdbs[layer] = path
    res = client.post(
        "/ng911/package",
        json={
            "layers": [
                {"layer": "RoadCenterLine", "gdb_path": str(gdbs["RoadCenterLine"])},
                {
                    "layer": "SiteStructureAddressPoint",
                    "gdb_path": str(gdbs["SiteStructureAddressPoint"]),
                },
            ],
            "profile": {"place": "Frontenac"},
        },
    )
    assert res.status_code == 200
    zip_path = pathlib.Path(res.json()["path"])
    out = tmp_path / "unzipped"
    with zipfile.ZipFile(zip_path) as archive:
        archive.extractall(out)
    merged = [p for p in out.iterdir() if p.suffix == ".gdb"]
    assert len(merged) == 1
    ds = ogr.Open(str(merged[0]))
    assert ds is not None
    names = {ds.GetLayerByIndex(i).GetName() for i in range(ds.GetLayerCount())}
    assert names == {"RoadCenterLine", "SiteStructureAddressPoint"}


def test_eval_expression_endpoint() -> None:
    res = client.post(
        "/ng911/eval-expression",
        json={
            "expression": "CASE WHEN Municipality = 'Kingston' THEN 'K' ELSE 'X' END",
            "rows": [{"Municipality": "Kingston"}, {"Municipality": "Frontenac"}],
        },
    )
    assert res.status_code == 200
    assert res.json()["values"] == ["K", "X"]


def test_eval_expression_rejects_unknown_field() -> None:
    res = client.post(
        "/ng911/eval-expression",
        json={"expression": "nope = 1", "rows": [{"A": "1"}]},
    )
    assert res.status_code == 422


def test_validate_export_writes_flagged_features(tmp_path: pathlib.Path) -> None:
    gpkg = _written_ssap_gpkg(tmp_path)
    out = tmp_path / "issues.gpkg"
    res = client.post(
        "/ng911/validate-export",
        json={
            "path": str(gpkg),
            "layer": "SiteStructureAddressPoint",
            "output_path": str(out),
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["path"] == str(out)
    assert body["rows"] >= 1
    ogr = pytest.importorskip("osgeo.ogr")
    ds = ogr.Open(str(out))
    lyr = ds.GetLayerByName("SiteStructureAddressPoint_issues")
    assert lyr is not None
    assert lyr.GetFeatureCount() == body["rows"]
    defn = lyr.GetLayerDefn()
    names = [defn.GetFieldDefn(i).GetName() for i in range(defn.GetFieldCount())]
    assert "failed_check" in names


def test_package_keeps_authorities_separate(tmp_path: pathlib.Path) -> None:
    ogr = pytest.importorskip("osgeo.ogr")
    from nineshift.backends import DuckDBBackend
    from nineshift.engine.model import FeatureTable
    from nineshift.engine.nodes.write_gdb import WriteFileGeodatabase
    from nineshift.engine.schema import FieldDef, FieldType, Schema

    backend = DuckDBBackend.create()
    rel = backend.sql(
        "SELECT * FROM (VALUES "
        "('urn:1', 'ON', ST_GeomFromText('POINT (0 0)'))"
        ") AS t(NGUID, A1, geom)"
    )
    src = FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema(
            (
                FieldDef("NGUID", FieldType.VARCHAR),
                FieldDef("A1", FieldType.VARCHAR),
                FieldDef("geom", FieldType.GEOMETRY),
            ),
            geometry_field="geom",
        ),
        backend=backend,
    )
    gdbs: list[pathlib.Path] = []
    for name in ("alpha", "beta"):
        path = tmp_path / f"{name}.gdb"
        WriteFileGeodatabase(
            {"path": str(path), "layer_name": "SiteStructureAddressPoint"}
        ).run({"in": src})
        gdbs.append(path)
    res = client.post(
        "/ng911/package",
        json={
            "layers": [
                {
                    "layer": "SiteStructureAddressPoint",
                    "gdb_path": str(gdbs[0]),
                    "place": "Alpha",
                },
                {
                    "layer": "SiteStructureAddressPoint",
                    "gdb_path": str(gdbs[1]),
                    "place": "Beta",
                },
            ],
            "profile": {"place": "Alpha"},
        },
    )
    assert res.status_code == 200
    out = tmp_path / "unzipped"
    with zipfile.ZipFile(pathlib.Path(res.json()["path"])) as archive:
        archive.extractall(out)
    gdb_names = sorted(p.name for p in out.iterdir() if p.suffix == ".gdb")
    # Same layer name from two authorities must never collapse into one GDB.
    assert gdb_names == ["alpha.gdb", "beta.gdb"]
    layers_per_gdb = []
    for name in gdb_names:
        ds = ogr.Open(str(out / name))
        layers_per_gdb.append(
            [ds.GetLayerByIndex(i).GetName() for i in range(ds.GetLayerCount())]
        )
    assert layers_per_gdb == [["SiteStructureAddressPoint"], ["SiteStructureAddressPoint"]]


def test_preview_handles_quoted_column_names() -> None:
    weird = 'wei"rd'
    res = client.post(
        "/ng911/preview",
        json={
            "layer": "SiteStructureAddressPoint",
            "mappings": [
                {"target": "DiscrpAgID", "op": "constant", "constant": "example.gov"},
                {
                    "target": "DateUpdate",
                    "op": "constant",
                    "constant": "2026-01-01 00:00:00",
                },
                {"target": "NGUID", "sources": [weird]},
                {"target": "Country", "op": "constant", "constant": "CA"},
                {"target": "A1", "op": "constant", "constant": "ON"},
            ],
            "rows": [{weird: "id-1"}],
        },
    )
    assert res.status_code == 200
    assert res.json()["rows"][0]["NGUID"] == "id-1"


def test_delta_package_endpoint(tmp_path: pathlib.Path) -> None:
    import duckdb as _duckdb

    from nineshift.backends import DuckDBBackend
    from nineshift.engine.model import FeatureTable, load_spatial
    from nineshift.engine.nodes.ng911_build_layer import BuildNg911Layer
    from nineshift.engine.nodes.write_gdb import WriteFileGeodatabase
    from nineshift.engine.nodes.write_geopackage import WriteGeopackage
    from nineshift.engine.schema import FieldDef as _FD
    from nineshift.engine.schema import FieldType as _FT
    from nineshift.engine.schema import Schema as _Schema

    def _build(rows_sql: str, prefix: str) -> tuple[pathlib.Path, pathlib.Path]:
        backend = DuckDBBackend.create()
        rel = backend.sql(rows_sql)
        src = FeatureTable(
            relation=rel,
            connection=backend.connection,
            schema=_Schema(
                tuple(
                    _FD(n, _FT.GEOMETRY if n == "geom" else _FT.VARCHAR)
                    for n in rel.columns
                ),
                geometry_field="geom",
            ),
            backend=backend,
        )
        mappings = [
            {"target": "DiscrpAgID", "op": "constant", "constant": "example.gov"},
            {"target": "DateUpdate", "op": "constant", "constant": "2026-01-01 00:00:00"},
            {"target": "NGUID", "sources": ["lid"]},
            {"target": "Country", "op": "constant", "constant": "CA"},
            {"target": "A1", "op": "constant", "constant": "ON"},
            {"target": "Add_Number", "sources": ["num"]},
            {"target": "St_Name", "sources": ["body"]},
        ]
        built = BuildNg911Layer(
            {"layer": "SiteStructureAddressPoint", "mappings": mappings}
        ).run({"in": src})["out"]
        gdb = tmp_path / f"{prefix}.gdb"
        gpkg = tmp_path / f"{prefix}.gpkg"
        WriteFileGeodatabase(
            {"path": str(gdb), "layer_name": "SiteStructureAddressPoint"}
        ).run({"in": built})
        WriteGeopackage(
            {"path": str(gpkg), "layer_name": "SiteStructureAddressPoint"}
        ).run({"in": built})
        return gdb, gpkg

    prev_gdb, prev_gpkg = _build(
        "SELECT * FROM (VALUES "
        "('1','Main','x1', ST_GeomFromText('POINT (0 0)')), "
        "('2','King','x2', ST_GeomFromText('POINT (1 1)')), "
        "('3','Queen','x3', ST_GeomFromText('POINT (2 2)'))"
        ") AS t(num, body, lid, geom)",
        "prev",
    )
    cur_gdb, cur_gpkg = _build(
        "SELECT * FROM (VALUES "
        "('1','MainRenamed','x1', ST_GeomFromText('POINT (0 0)')), "
        "('2','King','x2', ST_GeomFromText('POINT (1 1)'))"
        ") AS t(num, body, lid, geom)",
        "cur",
    )
    res = client.post(
        "/ng911/delta-package",
        json={
            "layer": "SiteStructureAddressPoint",
            "previous_gdb": str(prev_gdb),
            "previous_gpkg": str(prev_gpkg),
            "current_gdb": str(cur_gdb),
            "current_gpkg": str(cur_gpkg),
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["counts"][".gpkg"]["changed"] == 1
    assert body["counts"][".gpkg"]["removed"] == 1
    zip_path = pathlib.Path(body["path"])
    assert zip_path.exists()
    # Delta GPKG: changed row (new name) + retired row (Expire set).
    con = _duckdb.connect()
    load_spatial(con)
    delta_gpkg = next(p for p in zip_path.parent.glob("*.gpkg"))
    out = con.sql(
        f"SELECT St_Name, Expire IS NOT NULL FROM ST_Read("
        f"'{delta_gpkg.as_posix()}', layer='SiteStructureAddressPoint') "
        f"ORDER BY St_Name"
    ).fetchall()
    assert out == [("MainRenamed", False), ("Queen", True)]


def test_fetch_features_retries_without_orderby(monkeypatch: pytest.MonkeyPatch) -> None:
    # Hastings CivicAdd_OpenData rejects orderByFields=OBJECTID (no such OID);
    # the fetcher must fall back to unordered paging instead of failing.
    from nineshift.engine import arcgis_rest
    from nineshift.engine.schema import SchemaError

    calls: list[dict[str, str]] = []

    def fake_get_json(url: str, params: dict[str, str]) -> dict[str, object]:
        calls.append(params)
        if "resultRecordCount" not in params:  # layer metadata request
            return {"name": "x", "fields": [], "spatialReference": {}, "geometryType": ""}
        if "orderByFields" in params:
            raise SchemaError("The service said: Cannot perform query. Invalid query parameters.")
        remaining = 3 - sum(len(c.get("_served", [])) for c in calls)
        n = min(int(params["resultRecordCount"]), max(remaining, 0))
        feats = [{"attributes": {"OBJECTID": i}} for i in range(n)]
        params["_served"] = feats  # type: ignore[assignment]
        return {"fields": [], "geometryType": "", "features": feats}

    monkeypatch.setattr(arcgis_rest, "_get_json", fake_get_json)
    monkeypatch.setattr(arcgis_rest, "parse_layer_url", lambda u: u)
    out = arcgis_rest.fetch_features("https://example.invalid/FeatureServer/0", max_features=3)
    assert len(out["features"]) == 3
    assert any("orderByFields" not in c for c in calls)


def test_peek_file_returns_sample_rows(tmp_path: pathlib.Path) -> None:
    csv_path = tmp_path / "civics.csv"
    csv_path.write_text(
        "Location,StreetNumber\n2774 HOWE ISLAND DRIVE,2774\n12 COUNTY ROAD 38,12\n",
        encoding="utf-8",
    )
    res = client.post("/ng911/peek-file", json={"path": str(csv_path)})
    assert res.status_code == 200
    body = res.json()
    assert [f["name"] for f in body["fields"]] == ["Location", "StreetNumber"]
    assert body["count"] == 2
    assert body["rows"][0]["Location"] == "2774 HOWE ISLAND DRIVE"
    assert body["rows"][1]["StreetNumber"] in (12, "12")


def test_parse_preview_splits_sample_values() -> None:
    res = client.post(
        "/ng911/parse-preview",
        json={"field": "Location", "values": ["2774 HOWE ISLAND DRIVE"]},
    )
    assert res.status_code == 200
    row = res.json()["rows"][0]
    assert row["Add_Number"] in (2774, "2774")
    assert "HOWE ISLAND" in str(row["St_Name"]).upper()
    assert str(row["St_PosTyp"]).lower().startswith("dr")
