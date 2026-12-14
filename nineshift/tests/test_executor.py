"""Tests for the executor: topological order, cycles, param substitution, cache."""

from __future__ import annotations

import pathlib

import pytest

from nineshift.engine.executor import (
    NodeRunError,
    Workflow,
    WorkflowError,
    infer_only,
    load_workflow,
    run_workflow,
)


def _wf(data: dict[str, object]) -> Workflow:
    return load_workflow(data)


def _csv_reader(path: str) -> dict[str, object]:
    """A ``read.csv`` node that builds geometry from the fixture's X/Y columns.

    Writers need a geometry column; a bare ``read.csv`` has none and is now
    refused upstream rather than silently written with NULL geometry.
    """
    return {
        "id": "r",
        "type": "read.csv",
        "params": {
            "path": path,
            "x_field": "LONGITUDE",
            "y_field": "LATITUDE",
            "source_crs": 4326,
        },
    }


def test_topological_order_and_run(addresses_csv: pathlib.Path, tmp_path: pathlib.Path) -> None:
    out_path = tmp_path / "o.gpkg"
    wf = _wf(
        {
            "nodes": [
                _csv_reader(str(addresses_csv)),
                {
                    "id": "w",
                    "type": "write.geopackage",
                    "params": {"path": str(out_path)},
                },
            ],
            "edges": [{"from": "r", "to": "w", "from_port": "out", "to_port": "in"}],
        }
    )
    result = run_workflow(wf)
    assert out_path.exists()
    assert "r" in result.ran and "w" in result.ran


def test_default_ports_when_edge_omits_them(
    addresses_csv: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """An edge with no from_port/to_port resolves each node's own default port.

    Regression guard: the source port must come from the *source* node's class,
    not the target's (the two used to disagree, so port-less edges failed).
    """
    out_path = tmp_path / "o.gpkg"
    wf = _wf(
        {
            "nodes": [
                _csv_reader(str(addresses_csv)),
                {
                    "id": "w",
                    "type": "write.geopackage",
                    "params": {"path": str(out_path)},
                },
            ],
            "edges": [{"from": "r", "to": "w"}],
        }
    )
    result = run_workflow(wf)
    assert out_path.exists()
    assert "r" in result.ran and "w" in result.ran


def test_cycle_raises() -> None:
    wf = _wf(
        {
            "nodes": [
                {"id": "a", "type": "row.filter", "params": {"expression": "1=1"}},
                {"id": "b", "type": "row.filter", "params": {"expression": "1=1"}},
            ],
            "edges": [
                {"from": "a", "to": "b", "to_port": "in"},
                {"from": "b", "to": "a", "to_port": "in"},
            ],
        }
    )
    with pytest.raises(WorkflowError):
        run_workflow(wf)


def test_param_substitution(addresses_csv: pathlib.Path, tmp_path: pathlib.Path) -> None:
    out_path = tmp_path / "o.gpkg"
    reader = _csv_reader("${csv}")
    wf = _wf(
        {
            "nodes": [
                reader,
                {
                    "id": "w",
                    "type": "write.geopackage",
                    "params": {"path": str(out_path)},
                },
            ],
            "edges": [{"from": "r", "to": "w", "from_port": "out", "to_port": "in"}],
        }
    )
    run_workflow(wf, variables={"csv": str(addresses_csv)})
    assert out_path.exists()


def test_undefined_param_raises(addresses_csv: pathlib.Path) -> None:
    wf = _wf(
        {
            "nodes": [
                {"id": "r", "type": "read.csv", "params": {"path": "${missing}"}},
            ],
            "edges": [],
        }
    )
    with pytest.raises(WorkflowError):
        run_workflow(wf, variables={})


def test_second_run_is_cached(addresses_csv: pathlib.Path, tmp_path: pathlib.Path) -> None:
    out_path = tmp_path / "o.gpkg"
    wf = _wf(
        {
            "nodes": [
                _csv_reader(str(addresses_csv)),
                {
                    "id": "w",
                    "type": "write.geopackage",
                    "params": {"path": str(out_path)},
                },
            ],
            "edges": [{"from": "r", "to": "w", "from_port": "out", "to_port": "in"}],
        }
    )
    cache_dir = tmp_path / "cache"
    first = run_workflow(wf, cache_dir=cache_dir)
    assert len(first.ran) == 2
    assert len(first.cached) == 0

    second = run_workflow(wf, cache_dir=cache_dir)
    assert len(second.ran) == 0
    assert len(second.cached) == 2
    # Output still exists and is valid.
    assert out_path.exists()


def test_infer_only_reports_errors(addresses_csv: pathlib.Path) -> None:
    wf = _wf(
        {
            "nodes": [
                {"id": "r", "type": "read.csv", "params": {"path": str(addresses_csv)}},
                {
                    "id": "f",
                    "type": "row.filter",
                    "params": {"expression": "STAE = 'MN'"},
                },
            ],
            "edges": [{"from": "r", "to": "f", "from_port": "out", "to_port": "in"}],
        }
    )
    result = infer_only(wf)
    assert "f" in result["errors"]
    assert "STATE" in result["errors"]["f"]["hint"]


def test_run_records_report_status_rows_and_timing(
    addresses_csv: pathlib.Path,
) -> None:
    """Every node yields one ordered record with status, rows per port, timing."""
    wf = _wf(
        {
            "nodes": [
                {"id": "r", "type": "read.csv", "params": {"path": str(addresses_csv)}},
                {
                    "id": "f",
                    "type": "row.filter",
                    "params": {"expression": "STATE = 'MN'", "emit_failed": True},
                },
            ],
            "edges": [{"from": "r", "to": "f", "from_port": "out", "to_port": "in"}],
        }
    )
    result = run_workflow(wf)

    assert [record.node_id for record in result.records] == ["r", "f"]
    read, filt = result.records
    assert read.status == "ran"
    assert read.rows == {"out": 10}
    assert read.duration_ms >= 0
    assert read.cache_key

    assert filt.status == "ran"
    # The filter reports both output ports honestly; together they cover all rows.
    assert set(filt.rows) == {"passed", "failed"}
    assert sum(filt.rows.values()) == 10

    assert result.total_ms >= 0
    summary = result.summary()
    assert summary["ran"] == 2
    assert summary["cached"] == 0
    assert summary["failed"] == 0
    assert summary["not_run"] == 0


def test_cached_run_records_stay_informative(
    addresses_csv: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """Cached nodes still report row counts and timing, not just 'skipped'."""
    wf = _wf(
        {
            "nodes": [
                {"id": "r", "type": "read.csv", "params": {"path": str(addresses_csv)}},
                {
                    "id": "c",
                    "type": "attribute.manage",
                    "params": {
                        "rows": [
                            {
                                "output": "FULL",
                                "value": {"kind": "expression", "source": "'x'"},
                            }
                        ]
                    },
                },
            ],
            "edges": [{"from": "r", "to": "c", "from_port": "out", "to_port": "in"}],
        }
    )
    cache_dir = tmp_path / "cache"
    run_workflow(wf, cache_dir=cache_dir)
    second = run_workflow(wf, cache_dir=cache_dir)

    assert [record.status for record in second.records] == ["cached", "cached"]
    assert second.records[0].rows == {"out": 10}
    assert second.records[1].rows == {"out": 10}
    assert second.summary()["cached"] == 2
    assert second.summary()["ran"] == 0


def test_failed_node_record_marks_downstream_not_run(addresses_csv: pathlib.Path) -> None:
    """A failure is recorded and the not-yet-run downstream nodes say why."""
    wf = _wf(
        {
            "nodes": [
                {"id": "r", "type": "read.csv", "params": {"path": "missing.csv"}},
                {"id": "w", "type": "write.geopackage", "params": {"path": "out.gpkg"}},
            ],
            "edges": [{"from": "r", "to": "w", "from_port": "out", "to_port": "in"}],
        }
    )
    with pytest.raises(NodeRunError) as excinfo:
        run_workflow(wf)

    exc = excinfo.value
    assert exc.message
    assert exc.hint
    assert [record.node_id for record in exc.result.records] == ["r", "w"]
    failed, skipped = exc.result.records
    assert failed.status == "failed"
    assert failed.message == exc.message
    assert skipped.status == "not_run"
    assert "r failed" in (skipped.message or "")
    assert exc.result.summary()["failed"] == 1
    assert exc.result.summary()["not_run"] == 1


def test_infer_only_marks_downstream_upstream_error(addresses_csv: pathlib.Path) -> None:
    wf = _wf(
        {
            "nodes": [
                {"id": "r", "type": "read.csv", "params": {"path": str(addresses_csv)}},
                {"id": "f", "type": "row.filter", "params": {"expression": "STAE = 'MN'"}},
                {"id": "c", "type": "row.filter", "params": {"expression": "STATE = 'MN'"}},
            ],
            "edges": [
                {"from": "r", "to": "f", "from_port": "out", "to_port": "in"},
                {"from": "f", "to": "c", "from_port": "passed", "to_port": "in"},
            ],
        }
    )
    result = infer_only(wf)
    assert "f" in result["errors"]
    # Downstream of the errored filter is marked with an upstream error.
    assert "c" in result["errors"]
    assert result["errors"]["c"]["message"] == "Upstream node has an error"
