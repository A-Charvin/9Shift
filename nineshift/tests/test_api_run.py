"""Tests for the async run endpoints: POST /run, GET /run/{id}, GET /preview."""

from __future__ import annotations

import pathlib
import time
from typing import Any

import pyarrow as pa
from fastapi.testclient import TestClient

from nineshift.api.jobs import job_store
from nineshift.api.main import app
from nineshift.engine.peek_cache import clear_peek_cache

client = TestClient(app)
FIXTURES = pathlib.Path(__file__).parent / "fixtures"


def _graph(csv: pathlib.Path, out_gpkg: pathlib.Path) -> dict[str, object]:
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
                "id": "write1",
                "type": "write.geopackage",
                "params": {"path": str(out_gpkg), "target_crs": 26915},
            },
        ],
        "edges": [{"from": "read1", "to": "write1", "from_port": "out", "to_port": "in"}],
        "params": {},
    }


def _await_success(job_id: str, timeout: float = 60.0) -> dict[str, Any]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        resp = client.get(f"/run/{job_id}")
        body: dict[str, Any] = resp.json()
        if body["status"] in ("success", "error"):
            return body
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} did not finish in time")


def test_run_executes_and_writes_output(tmp_path: pathlib.Path) -> None:
    clear_peek_cache()
    out_gpkg = tmp_path / "api_out.gpkg"
    resp = client.post("/run", json=_graph(FIXTURES / "addresses.csv", out_gpkg))
    assert resp.status_code == 202
    job_id = resp.json()["job_id"]
    assert resp.json()["status"] in ("pending", "running")

    body = _await_success(job_id)
    assert body["status"] == "success", body
    assert out_gpkg.exists()


def test_run_status_reports_node_records_and_summary(tmp_path: pathlib.Path) -> None:
    clear_peek_cache()
    out_gpkg = tmp_path / "records.gpkg"
    job_id = client.post("/run", json=_graph(FIXTURES / "addresses.csv", out_gpkg)).json()[
        "job_id"
    ]
    body = _await_success(job_id)
    assert body["status"] == "success", body

    nodes = body["nodes"]
    assert [n["node_id"] for n in nodes] == ["read1", "write1"]
    assert all(n["status"] == "ran" for n in nodes)
    assert nodes[0]["rows"] == {"out": 10}
    assert nodes[0]["duration_ms"] >= 0
    assert nodes[0]["cache_key"]

    summary = body["summary"]
    assert summary["ran"] == 2
    assert summary["cached"] == 0
    assert summary["total_ms"] >= 0
    # The captured log includes the per-node verbose lines.
    assert any("ran read1" in line for line in body["log"])


def test_run_status_404_for_unknown_job() -> None:
    resp = client.get("/run/does-not-exist")
    assert resp.status_code == 404


def test_run_rejects_invalid_graph() -> None:
    resp = client.post("/run", json={"nodes": [], "edges": []})
    assert resp.status_code == 422


def test_preview_streams_arrow(tmp_path: pathlib.Path) -> None:
    clear_peek_cache()
    out_gpkg = tmp_path / "preview_out.gpkg"
    resp = client.post("/run", json=_graph(FIXTURES / "addresses.csv", out_gpkg))
    job_id = resp.json()["job_id"]
    body = _await_success(job_id)
    assert body["status"] == "success", body

    resp = client.get(f"/preview/{job_id}/read1", params={"port": "out"})
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/vnd.apache.arrow.stream")
    # The body must decode as an Arrow IPC stream.
    reader = pa.ipc.open_stream(pa.py_buffer(resp.content))
    table = reader.read_all()
    assert table.num_rows == 10


def test_preview_404_for_unknown_job() -> None:
    resp = client.get("/preview/missing/read1")
    assert resp.status_code == 404


def test_preview_unknown_port_404(tmp_path: pathlib.Path) -> None:
    clear_peek_cache()
    out_gpkg = tmp_path / "port_out.gpkg"
    job_id = client.post("/run", json=_graph(FIXTURES / "addresses.csv", out_gpkg)).json()[
        "job_id"
    ]
    _await_success(job_id)
    resp = client.get(f"/preview/{job_id}/read1", params={"port": "nope"})
    assert resp.status_code == 404


def test_run_reports_error_status() -> None:
    clear_peek_cache()
    graph = _graph(FIXTURES / "addresses.csv", pathlib.Path("out/should_not_matter.gpkg"))
    nodes = graph["nodes"]
    assert isinstance(nodes, list)
    # Force a failure: read.csv with a missing file path.
    nodes[0]["params"]["path"] = "does/not/exist.csv"
    job_id = client.post("/run", json=graph).json()["job_id"]
    body = _await_success(job_id)
    assert body["status"] == "error"
    assert body["error"]
    # The failed node and the blocked downstream node are both in the log.
    by_id = {n["node_id"]: n for n in body["nodes"]}
    assert by_id["read1"]["status"] == "failed"
    assert by_id["read1"]["message"] == body["error"]
    assert by_id["write1"]["status"] == "not_run"
    assert "read1 failed" in by_id["write1"]["message"]
    assert body["summary"]["failed"] == 1
    assert body["summary"]["not_run"] == 1


def test_preview_rows_json(tmp_path: pathlib.Path) -> None:
    clear_peek_cache()
    out_gpkg = tmp_path / "rows.gpkg"
    job_id = client.post("/run", json=_graph(FIXTURES / "addresses.csv", out_gpkg)).json()[
        "job_id"
    ]
    _await_success(job_id)

    resp = client.get(f"/preview/{job_id}/read1/rows", params={"limit": 4})
    assert resp.status_code == 200
    body = resp.json()
    assert body["node_id"] == "read1"
    assert body["port"] == "out"
    assert body["total_rows"] == 10
    assert body["truncated"] is True
    assert len(body["rows"]) == 4
    names = [c["name"] for c in body["columns"]]
    assert "ADDRESS_ID" in names
    assert all(c["type"] for c in body["columns"])

    full = client.get(f"/preview/{job_id}/read1/rows", params={"limit": 50}).json()
    assert full["total_rows"] == 10
    assert len(full["rows"]) == 10
    assert full["truncated"] is False


def test_preview_rows_404_for_unknown_port(tmp_path: pathlib.Path) -> None:
    clear_peek_cache()
    out_gpkg = tmp_path / "rows_port.gpkg"
    job_id = client.post("/run", json=_graph(FIXTURES / "addresses.csv", out_gpkg)).json()[
        "job_id"
    ]
    _await_success(job_id)
    resp = client.get(f"/preview/{job_id}/read1/rows", params={"port": "nope"})
    assert resp.status_code == 404


def test_preview_rows_409_until_run_finishes() -> None:
    job = job_store.create()
    resp = client.get(f"/preview/{job.id}/read1/rows")
    assert resp.status_code == 409
