"""Tests for the filesystem-browse + peek endpoints."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from nineshift.api.browse import suggest_geometry_fields
from nineshift.api.main import app

client = TestClient(app)

CSV = (
    "name,lat,lon,pop\n"
    "Ames,42.03,-93.62,1\n"
    "Boone,42.06,-93.88,2\n"
)


def test_list_dir_lists_dirs_and_files(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    (tmp_path / "data.csv").write_text(CSV, encoding="utf-8")

    resp = client.get("/system/fs/list", params={"path": str(tmp_path)})
    assert resp.status_code == 200
    body = resp.json()
    dir_names = [d["name"] for d in body["dirs"]]
    file_names = [f["name"] for f in body["files"]]
    assert "sub" in dir_names
    assert "data.csv" in file_names
    csv = next(f for f in body["files"] if f["name"] == "data.csv")
    assert csv["ext"] == ".csv"
    assert csv["is_dir"] is False
    # Dirs sort before files, and parent points one level up.
    assert body["path"] == str(tmp_path)
    assert body["parent"] is not None


def test_list_dir_missing_returns_404(tmp_path: Path) -> None:
    resp = client.get("/system/fs/list", params={"path": str(tmp_path / "nope")})
    assert resp.status_code == 404


def test_list_dir_on_file_returns_400(tmp_path: Path) -> None:
    f = tmp_path / "a.csv"
    f.write_text(CSV, encoding="utf-8")
    resp = client.get("/system/fs/list", params={"path": str(f)})
    assert resp.status_code == 400


def test_list_drives_returns_at_least_one_root() -> None:
    resp = client.get("/system/fs/drives")
    assert resp.status_code == 200
    roots = resp.json()["roots"]
    assert len(roots) >= 1
    for root in roots:
        assert root["name"]
        assert root["path"]
        # Every advertised root must actually exist, so the UI never shows a
        # dead drive.
        import os

        assert os.path.exists(root["path"])


def test_peek_detects_delimiter_and_columns(tmp_path: Path) -> None:
    csv = tmp_path / "pts.csv"
    csv.write_text(CSV, encoding="utf-8")

    resp = client.get("/schema/peek", params={"path": str(csv)})
    assert resp.status_code == 200
    body = resp.json()
    assert body["delimiter"] == ","
    names = [f["name"] for f in body["fields"]]
    assert names == ["name", "lat", "lon", "pop"]
    # Types come back as plain strings from the engine.
    assert all(isinstance(f["type"], str) for f in body["fields"])


def test_peek_suggests_geometry_fields(tmp_path: Path) -> None:
    csv = tmp_path / "pts.csv"
    csv.write_text(CSV, encoding="utf-8")
    body = client.get("/schema/peek", params={"path": str(csv)}).json()
    assert body["suggestions"]["y_field"] == "lat"
    assert body["suggestions"]["x_field"] == "lon"


def test_peek_missing_file_returns_404(tmp_path: Path) -> None:
    resp = client.get("/schema/peek", params={"path": str(tmp_path / "gone.csv")})
    assert resp.status_code == 404


def test_suggest_geometry_fields_heuristics() -> None:
    assert suggest_geometry_fields(["LATITUDE", "LONGITUDE"]) == {
        "x_field": "LONGITUDE",
        "y_field": "LATITUDE",
    }
    assert suggest_geometry_fields(["name", "value"]) == {"x_field": None, "y_field": None}
    # Token matching, not substring: everyday names containing the letters
    # x/y (city, salary, text, index) must not be read as coordinates -
    # most files are plain attribute tables with no geometry at all.
    assert suggest_geometry_fields(["id", "name", "city", "salary", "team"]) == {
        "x_field": None,
        "y_field": None,
    }
    assert suggest_geometry_fields(["text", "index", "quantity"]) == {
        "x_field": None,
        "y_field": None,
    }
    # Real coordinate names still match, by whole token.
    assert suggest_geometry_fields(["site_lon", "site_lat"]) == {
        "x_field": "site_lon",
        "y_field": "site_lat",
    }
    assert suggest_geometry_fields(["X", "Y"]) == {"x_field": "X", "y_field": "Y"}
    assert suggest_geometry_fields(["easting", "northing"]) == {
        "x_field": "easting",
        "y_field": "northing",
    }
