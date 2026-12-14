"""End-to-end vertical slice: read -> filter -> create -> write, then cached re-run."""

from __future__ import annotations

import pathlib
import sqlite3

import duckdb
import pytest
import yaml

from nineshift.engine.executor import ExecutionResult, load_workflow, run_workflow
from nineshift.engine.model import load_spatial
from nineshift.engine.peek_cache import clear_peek_cache

WORKFLOW = pathlib.Path(__file__).parents[2] / "workflows" / "vertical_slice.yaml"


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def _run(tmp_path: pathlib.Path, *, cache_dir: pathlib.Path | None = None) -> ExecutionResult:
    data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    # Redirect the output path into tmp_path so tests never clobber the repo.
    for node in data["nodes"]:
        if node["id"] == "write1":
            node["params"]["path"] = str(tmp_path / "vertical_slice.gpkg")
    wf = load_workflow(data)
    return run_workflow(wf, cache_dir=cache_dir)


def test_vertical_slice_produces_valid_gpkg(tmp_path: pathlib.Path) -> None:
    result = _run(tmp_path)
    out_path = tmp_path / "vertical_slice.gpkg"
    assert out_path.exists()
    assert len(result.ran) == 4

    con = duckdb.connect()
    load_spatial(con)
    rel = con.sql(f"SELECT * FROM ST_Read('{out_path.as_posix()}')")
    assert rel.aggregate("count(*)").fetchall()[0][0] == 7
    assert "FULL_ADDRESS" in rel.columns

    # CRS is EPSG:26915.
    conn = sqlite3.connect(str(out_path))
    srs = conn.execute(
        "SELECT organization_coordsys_id FROM gpkg_geometry_columns gc "
        "JOIN gpkg_spatial_ref_sys srs ON gc.srs_id = srs.srs_id"
    ).fetchall()
    conn.close()
    assert srs and srs[0][0] == 26915


def test_vertical_slice_second_run_cached(tmp_path: pathlib.Path) -> None:
    cache_dir = tmp_path / "cache"
    first = _run(tmp_path, cache_dir=cache_dir)
    assert len(first.ran) == 4 and len(first.cached) == 0

    second = _run(tmp_path, cache_dir=cache_dir)
    assert len(second.ran) == 0 and len(second.cached) == 4
    assert (tmp_path / "vertical_slice.gpkg").exists()
