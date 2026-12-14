"""Tests for output-path handling: endings, folders, and the save endpoints.

Covers the writer base class (extension enforcement, relative-path
resolution into the outputs area, refusal of missing user folders) and the
filesystem endpoints the save dialog uses (mkdir, outputs dir, exists,
flow subfolders).
"""

from __future__ import annotations

import pathlib

import pytest
from fastapi.testclient import TestClient

from nineshift.api import browse
from nineshift.api.main import app
from nineshift.engine import paths
from nineshift.engine.executor import load_workflow, run_workflow
from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes.read_csv import ReadCsv
from nineshift.engine.nodes.write_geojson import WriteGeojson
from nineshift.engine.peek_cache import clear_peek_cache
from nineshift.engine.schema import SchemaError

client = TestClient(app)


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


@pytest.fixture()
def plain_table(tmp_path: pathlib.Path) -> FeatureTable:
    csv = tmp_path / "people.csv"
    csv.write_text("id,name,city\n1,Asha,Pune\n", encoding="utf-8")
    return ReadCsv({"path": str(csv)}).run({})["out"]


@pytest.fixture()
def outputs_root(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    root = tmp_path / "Outputs"
    monkeypatch.setenv(paths.OUTPUTS_ENV_VAR, str(root))
    return root


def test_mismatched_ending_is_refused_before_run(
    tmp_path: pathlib.Path, plain_table: FeatureTable
) -> None:
    writer = WriteGeojson({"path": str(tmp_path / "out.csv")})
    with pytest.raises(SchemaError, match="saves .geojson") as excinfo:
        writer.infer_schema({"in": plain_table.schema})
    assert excinfo.value.field == "path"
    assert excinfo.value.hint


def test_missing_ending_is_completed(
    tmp_path: pathlib.Path, plain_table: FeatureTable
) -> None:
    out = tmp_path / "people_out"
    WriteGeojson({"path": str(out)}).run({"in": plain_table})
    assert (tmp_path / "people_out.geojson").is_file()


def test_missing_user_folder_is_refused_and_not_created(
    tmp_path: pathlib.Path, plain_table: FeatureTable
) -> None:
    missing = tmp_path / "nope"
    writer = WriteGeojson({"path": str(missing / "out.geojson")})
    with pytest.raises(SchemaError, match="does not exist"):
        writer.run({"in": plain_table})
    assert not missing.exists()


def test_relative_output_resolves_under_outputs_root(
    tmp_path: pathlib.Path,
    plain_table: FeatureTable,
    outputs_root: pathlib.Path,
) -> None:
    WriteGeojson({"path": "rel_out.geojson"}).run({"in": plain_table})
    assert (outputs_root / "rel_out.geojson").is_file()
    WriteGeojson({"path": "sub/rel2.geojson"}).run({"in": plain_table})
    assert (outputs_root / "sub" / "rel2.geojson").is_file()


def test_mkdir_creates_one_folder(tmp_path: pathlib.Path) -> None:
    resp = client.post(
        "/system/fs/mkdir", json={"parent": str(tmp_path), "name": "results"}
    )
    assert resp.status_code == 200
    assert (tmp_path / "results").is_dir()


@pytest.mark.parametrize("name", ["../escape", "a/b", "a\\b", "..", "  "])
def test_mkdir_rejects_separators_and_traversal(tmp_path: pathlib.Path, name: str) -> None:
    resp = client.post("/system/fs/mkdir", json={"parent": str(tmp_path), "name": name})
    assert resp.status_code == 400


def test_mkdir_missing_parent_and_file_clash(tmp_path: pathlib.Path) -> None:
    resp = client.post(
        "/system/fs/mkdir",
        json={"parent": str(tmp_path / "gone"), "name": "x"},
    )
    assert resp.status_code == 400
    (tmp_path / "afile").write_text("x", encoding="utf-8")
    resp = client.post(
        "/system/fs/mkdir", json={"parent": str(tmp_path), "name": "afile"}
    )
    assert resp.status_code == 400


def test_outputs_endpoint_creates_per_flow_dir(outputs_root: pathlib.Path) -> None:
    resp = client.get("/system/fs/outputs", params={"flow": "my flow"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["flow"] == "my-flow"
    assert pathlib.Path(body["path"]).is_dir()


def test_outputs_endpoint_sanitizes_flow(outputs_root: pathlib.Path) -> None:
    resp = client.get("/system/fs/outputs", params={"flow": "../evil"})
    assert resp.status_code == 200
    created = pathlib.Path(resp.json()["path"])
    assert created.parent == outputs_root
    assert created.is_dir()


def test_exists_endpoint(tmp_path: pathlib.Path) -> None:
    f = tmp_path / "a.geojson"
    f.write_text("{}", encoding="utf-8")
    yes = client.get("/system/fs/exists", params={"path": str(f)})
    assert yes.json()["exists"] is True
    no = client.get("/system/fs/exists", params={"path": str(tmp_path / "gone")})
    assert no.json()["exists"] is False


def test_flow_saves_into_subfolder(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    flows = tmp_path / "flows"
    monkeypatch.setenv(browse.FLOWS_ENV_VAR, str(flows))
    saved = client.post(
        "/flows/save", json={"name": "proj/my flow", "text": "{}"}
    )
    assert saved.status_code == 200
    assert (flows / "proj" / "my flow.nineshift.json").is_file()

    listed = client.get("/flows/list").json()
    assert "proj/my flow" in [i["name"] for i in listed["items"]]


def test_run_record_carries_writer_output_path(
    tmp_path: pathlib.Path, plain_table: FeatureTable
) -> None:
    out = tmp_path / "people_out.geojson"
    graph = {
        "nodes": [
            {
                "id": "r",
                "type": "read.csv",
                "params": {"path": str(tmp_path / "people.csv")},
            },
            {"id": "w", "type": "write.geojson", "params": {"path": str(out)}},
        ],
        "edges": [{"from": "r", "to": "w", "from_port": "out", "to_port": "in"}],
    }
    result = run_workflow(load_workflow(graph))
    records = {record.node_id: record.to_json() for record in result.records}
    assert records["w"]["output_path"] == str(out)
    assert records["r"]["output_path"] is None
    assert out.is_file()


def test_write_text_endpoint_writes_file(tmp_path: pathlib.Path) -> None:
    target = tmp_path / "export.nineshift.json"
    resp = client.post(
        "/system/fs/write-text", json={"path": str(target), "text": "{}"}
    )
    assert resp.status_code == 200
    assert target.read_text(encoding="utf-8") == "{}"


def test_write_text_refuses_missing_folder_and_directory(tmp_path: pathlib.Path) -> None:
    resp = client.post(
        "/system/fs/write-text",
        json={"path": str(tmp_path / "gone" / "x.json"), "text": "{}"},
    )
    assert resp.status_code == 400
    resp = client.post(
        "/system/fs/write-text", json={"path": str(tmp_path), "text": "{}"}
    )
    assert resp.status_code == 400


def test_reveal_endpoint(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    monkeypatch.setattr(browse, "_reveal_in_file_manager", seen.append)
    target_file = tmp_path / "out.geojson"
    target_file.write_text("{}", encoding="utf-8")

    resp = client.post("/system/fs/reveal", json={"path": str(target_file)})
    assert resp.status_code == 200
    assert seen == [str(target_file)]

    missing = client.post(
        "/system/fs/reveal", json={"path": str(tmp_path / "gone.geojson")}
    )
    assert missing.status_code == 400
    folder = client.post("/system/fs/reveal", json={"path": str(tmp_path)})
    assert folder.status_code == 400
