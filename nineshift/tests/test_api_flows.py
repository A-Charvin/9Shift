"""Tests for the flow save/load/delete endpoints."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nineshift.api import browse
from nineshift.api.main import app

client = TestClient(app)

FLOW = {
    "format": "nineshift-flow",
    "version": 1,
    "name": "MN Address Points",
    "saved_at": "2026-11-18T12:00:00.000Z",
    "graph": {
        "nodes": [
            {"id": "read_1", "type": "read.csv", "params": {"path": "a.csv"}},
        ],
        "edges": [],
    },
    "layout": {"nodes": {"read_1": {"x": 10, "y": 20}}},
}


@pytest.fixture()
def flows_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the flow directory at a temp dir so tests never touch home."""
    target = tmp_path / "flows"
    monkeypatch.setenv(browse.FLOWS_ENV_VAR, str(target))
    return target


def test_save_then_list_then_read(flows_dir: Path) -> None:
    saved = client.post(
        "/flows/save",
        json={"name": "MN Address Points", "text": json.dumps(FLOW)},
    )
    assert saved.status_code == 200
    path = saved.json()["path"]
    # The extension is added once, and the name is kept readable.
    assert path.endswith("MN Address Points.nineshift.json")

    listed = client.get("/flows/list")
    assert listed.status_code == 200
    names = [i["name"] for i in listed.json()["items"]]
    assert names == ["MN Address Points"]

    read = client.get("/flows/read", params={"path": path})
    assert read.status_code == 200
    assert json.loads(read.json()["text"])["name"] == "MN Address Points"


def test_list_is_empty_before_any_save(flows_dir: Path) -> None:
    body = client.get("/flows/list").json()
    assert body["items"] == []


def test_save_accepts_a_name_that_already_has_the_suffix(flows_dir: Path) -> None:
    saved = client.post(
        "/flows/save",
        json={"name": "flow.nineshift.json", "text": json.dumps(FLOW)},
    )
    assert saved.status_code == 200
    assert saved.json()["path"].endswith("flow.nineshift.json")
    # Only one file, not "flow.nineshift.json.nineshift.json".
    assert len(list(flows_dir.iterdir())) == 1


def test_save_rejects_a_path_traversal_name(flows_dir: Path) -> None:
    saved = client.post(
        "/flows/save",
        json={"name": "../../escaped", "text": json.dumps(FLOW)},
    )
    assert saved.status_code == 200
    # It was flattened into the flows directory, not written outside it.
    assert not (flows_dir.parent.parent / "escaped.nineshift.json").exists()
    assert (flows_dir / "escaped.nineshift.json").exists()


def test_save_rejects_a_blank_name() -> None:
    saved = client.post("/flows/save", json={"name": "   ", "text": "{}"})
    assert saved.status_code == 400


def test_read_missing_flow_returns_404(flows_dir: Path) -> None:
    resp = client.get("/flows/read", params={"path": str(flows_dir / "nope.json")})
    assert resp.status_code == 404


def test_delete_removes_the_file(flows_dir: Path) -> None:
    path = client.post(
        "/flows/save",
        json={"name": "temp", "text": json.dumps(FLOW)},
    ).json()["path"]

    deleted = client.request("DELETE", "/flows", params={"path": path})
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert not Path(path).exists()


def test_delete_refuses_a_file_outside_the_flow_dir(
    flows_dir: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "important.csv"
    outside.write_text("a,b\n1,2\n", encoding="utf-8")
    resp = client.request("DELETE", "/flows", params={"path": str(outside)})
    assert resp.status_code == 400
    # The file survived.
    assert outside.exists()


def test_delete_missing_flow_returns_404(flows_dir: Path) -> None:
    resp = client.request("DELETE", "/flows", params={"path": str(flows_dir / "gone.json")})
    assert resp.status_code == 404
