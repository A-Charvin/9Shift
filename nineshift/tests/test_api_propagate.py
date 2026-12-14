"""Tests for ``POST /schema/propagate``."""

from __future__ import annotations

import pathlib

from fastapi.testclient import TestClient

from nineshift.api.main import app
from nineshift.engine.peek_cache import clear_peek_cache

client = TestClient(app)
FIXTURES = pathlib.Path(__file__).parent / "fixtures"


def _graph(csv: pathlib.Path) -> dict[str, object]:
    return {
        "nodes": [
            {
                "id": "read1",
                "type": "read.csv",
                "params": {
                    "path": str(csv),
                    "x_field": "LONGITUDE",
                    "y_field": "LATITUDE",
                    "source_crs": 4326,
                },
            },
            {
                "id": "create1",
                "type": "attribute.manage",
                "params": {
                    "rows": [
                        {
                            "output": "FULL_ADDRESS",
                            "value": {
                                "kind": "expression",
                                "source": "HOUSE_NUM || ' ' || STREET_NAME",
                            },
                        }
                    ]
                },
            },
        ],
        "edges": [{"from": "read1", "to": "create1", "from_port": "out", "to_port": "in"}],
        "params": {},
    }


def test_propagate_predicts_fields_without_running() -> None:
    clear_peek_cache()
    resp = client.post("/schema/propagate", json=_graph(FIXTURES / "addresses.csv"))
    assert resp.status_code == 200
    body = resp.json()
    assert body["errors"] == {}
    # read.csv produces an 'out' schema with LONGITUDE/LATITUDE/geometry.
    assert "read1:out" in body["schemas"]
    read_fields = [f["name"] for f in body["schemas"]["read1:out"]["fields"]]
    assert "geometry" in read_fields
    # create1 appends FULL_ADDRESS.
    create_fields = [f["name"] for f in body["schemas"]["create1:out"]["fields"]]
    assert "FULL_ADDRESS" in create_fields


def test_propagate_reports_expression_error_with_hint() -> None:
    clear_peek_cache()
    graph = _graph(FIXTURES / "addresses.csv")
    nodes = graph["nodes"]
    assert isinstance(nodes, list)
    params = nodes[1]["params"]
    assert isinstance(params, dict)
    rows = params["rows"]
    assert isinstance(rows, list)
    rows[0]["value"]["source"] = "HOUSE_NUB || STREET_NAME"  # typo -> hint
    resp = client.post("/schema/propagate", json=graph)
    assert resp.status_code == 200
    body = resp.json()
    assert "create1" in body["errors"]
    assert body["errors"]["create1"]["hint"]


def test_propagate_structural_error_is_reported() -> None:
    resp = client.post("/schema/propagate", json={"nodes": [], "edges": []})
    assert resp.status_code == 200
    body = resp.json()
    assert "_graph" in body["errors"]
