"""Tests for ``GET /nodes``."""

from __future__ import annotations

from fastapi.testclient import TestClient

from nineshift.api.main import app

client = TestClient(app)


def test_root_is_live() -> None:
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json()["name"] == "9Shift API"


def test_api_prefix_alias_serves_the_same_routes() -> None:
    """The built UI calls /api/...; both spellings must answer."""
    plain = client.get("/nodes")
    prefixed = client.get("/api/nodes")
    assert prefixed.status_code == 200
    assert prefixed.json() == plain.json()


def test_nodes_lists_all_builtin_types() -> None:
    resp = client.get("/nodes")
    assert resp.status_code == 200
    body = resp.json()
    assert "nodes" in body
    type_ids = {n["type_id"] for n in body["nodes"]}
    assert {"read.csv", "row.filter", "attribute.manage", "write.geopackage"} <= type_ids


def test_node_describe_has_ports_and_param_schema() -> None:
    body = client.get("/nodes").json()
    read_csv = next(n for n in body["nodes"] if n["type_id"] == "read.csv")
    assert "out" in read_csv["outputs"]
    assert "path" in read_csv["params_schema"]["properties"]
