"""Tests for the typer CLI (exercised via the Typer test runner)."""

from __future__ import annotations

import pathlib

import pytest
from typer.testing import CliRunner

from nineshift.cli import app
from nineshift.engine.peek_cache import clear_peek_cache

runner = CliRunner()
WORKFLOW = pathlib.Path(__file__).parents[2] / "workflows" / "vertical_slice.yaml"


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def test_nodes_lists_registered_types() -> None:
    result = runner.invoke(app, ["nodes"])
    assert result.exit_code == 0
    assert "read.csv" in result.stdout
    assert "row.filter" in result.stdout
    assert "attribute.manage" in result.stdout
    assert "write.geopackage" in result.stdout


def test_propagate_emits_json() -> None:
    result = runner.invoke(app, ["propagate", str(WORKFLOW)])
    assert result.exit_code == 0
    assert '"schemas"' in result.stdout
    assert '"errors"' in result.stdout


def test_run_executes(tmp_path: pathlib.Path) -> None:
    import yaml

    data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    for node in data["nodes"]:
        if node["id"] == "write1":
            node["params"]["path"] = str(tmp_path / "cli.gpkg")
    wf_path = tmp_path / "wf.yaml"
    wf_path.write_text(yaml.safe_dump(data), encoding="utf-8")

    result = runner.invoke(app, ["run", str(wf_path), "--cache-dir", str(tmp_path / "c")])
    assert result.exit_code == 0
    assert (tmp_path / "cli.gpkg").exists()
    assert "Done" in result.stdout
