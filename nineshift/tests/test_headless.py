"""Headless Python API: build a graph in code, run it, read results back."""

from __future__ import annotations

import pathlib

import pytest
import yaml

import nineshift
from nineshift.engine.executor import Workflow as EngineWorkflow
from nineshift.engine.peek_cache import clear_peek_cache
from nineshift.engine.schema import SchemaError
from nineshift.headless import Workflow, output, propagate, rows, run, run_file


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def _slice(tmp_path: pathlib.Path, addresses_csv: pathlib.Path) -> Workflow:
    """Build the read -> filter -> create -> write slice entirely in Python."""
    return (
        Workflow()
        .add(
            "read1",
            "read.csv",
            path=str(addresses_csv),
            x_field="LONGITUDE",
            y_field="LATITUDE",
            source_crs=4326,
        )
        .add(
            "filter1",
            "row.filter",
            expression="STREET_NAME IS NOT NULL AND LATITUDE IS NOT NULL",
            emit_failed=False,
        )
        .add(
            "create1",
            "attribute.manage",
            rows=[
                {
                    "output": "FULL_ADDRESS",
                    "value": {
                        "kind": "expression",
                        "source": "HOUSE_NUM || ' ' || STREET_NAME",
                    },
                }
            ],
        )
        .add("write1", "write.geopackage", path=str(tmp_path / "slice.gpkg"), target_crs=26915)
        .connect("read1", "filter1")
        .connect("filter1", "create1", from_port="passed")
        .connect("create1", "write1")
    )


def test_builder_runs_and_writes_gpkg(tmp_path: pathlib.Path, addresses_csv: pathlib.Path) -> None:
    result = run(_slice(tmp_path, addresses_csv))

    out_path = tmp_path / "slice.gpkg"
    assert out_path.exists()
    assert len(result.ran) == 4

    data = rows(result, "write1")
    assert len(data) == 7  # 10 - 2 blank STREET_NAME - 1 missing LATITUDE
    assert "FULL_ADDRESS" in data[0]


def test_rows_reads_intermediate_node(tmp_path: pathlib.Path, addresses_csv: pathlib.Path) -> None:
    result = run(_slice(tmp_path, addresses_csv))
    created = rows(result, "create1")
    assert len(created) == 7
    assert set(created[0]) >= {"ADDRESS_ID", "HOUSE_NUM", "STREET_NAME", "FULL_ADDRESS"}


def test_output_selects_named_port(tmp_path: pathlib.Path, addresses_csv: pathlib.Path) -> None:
    result = run(_slice(tmp_path, addresses_csv))
    passed = output(result, "filter1", "passed")
    assert passed.count() == 7
    # The default port for the single-output create node needs no name.
    assert output(result, "create1").count() == 7


def test_run_accepts_plain_dict(tmp_path: pathlib.Path, addresses_csv: pathlib.Path) -> None:
    graph = _slice(tmp_path, addresses_csv).to_dict()
    result = run(graph)
    assert len(result.ran) == 4


def test_run_accepts_engine_workflow(tmp_path: pathlib.Path, addresses_csv: pathlib.Path) -> None:
    engine_wf: EngineWorkflow = _slice(tmp_path, addresses_csv).to_engine()
    result = run(engine_wf)
    assert len(result.ran) == 4


def test_run_file(tmp_path: pathlib.Path, addresses_csv: pathlib.Path) -> None:
    data = _slice(tmp_path, addresses_csv).to_dict()
    wf_path = tmp_path / "wf.yaml"
    wf_path.write_text(yaml.safe_dump(data), encoding="utf-8")

    result = run_file(wf_path)
    assert len(result.ran) == 4
    assert (tmp_path / "slice.gpkg").exists()


def test_run_with_variables(tmp_path: pathlib.Path, addresses_csv: pathlib.Path) -> None:
    wf = (
        Workflow()
        .add(
            "read1",
            "read.csv",
            path="${src}",
            x_field="LONGITUDE",
            y_field="LATITUDE",
            source_crs=4326,
        )
        .add("write1", "write.geopackage", path="${dst}", target_crs=26915)
        .connect("read1", "write1")
    )
    out = tmp_path / "variablized.gpkg"
    result = run(wf, variables={"src": str(addresses_csv), "dst": str(out)})
    assert len(result.ran) == 2
    assert out.exists()


def test_propagate_reports_schemas(tmp_path: pathlib.Path, addresses_csv: pathlib.Path) -> None:
    preview = propagate(_slice(tmp_path, addresses_csv))
    assert "errors" in preview and "schemas" in preview
    # The write node's input port schema is present under "<id>:<port>".
    assert any(key.startswith("create1:") for key in preview["schemas"])


def test_duplicate_node_id_is_rejected() -> None:
    with pytest.raises(ValueError, match="Duplicate node id"):
        Workflow().add("a", "read.csv").add("a", "row.filter")


def test_bad_expression_surfaces_schema_error(
    tmp_path: pathlib.Path, addresses_csv: pathlib.Path
) -> None:
    wf = (
        Workflow()
        .add("read1", "read.csv", path=str(addresses_csv))
        .add("filter1", "row.filter", expression="STAE = 'MN'")
        .connect("read1", "filter1")
    )
    with pytest.raises(SchemaError):
        run(wf)


def test_public_api_is_lazily_exposed() -> None:
    # The package re-exports the headless surface without importing it eagerly.
    assert nineshift.Workflow is Workflow
    assert nineshift.run is run
    assert nineshift.__version__
