"""Run endpoints: async job submission, status polling, and Arrow preview.

``POST /run`` starts a workflow on a background thread and returns a job id.
``GET /run/{job_id}`` reports status and a captured log. ``GET /preview`` streams
a finished node's output as an Arrow IPC stream for the UI to render.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from typing import Any

import pyarrow as pa
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse

from nineshift.api.jobs import job_store
from nineshift.api.schemas import (
    GraphRequest,
    PreviewColumnJson,
    PreviewRowsJson,
    RunResponse,
    StatusResponse,
)
from nineshift.engine.executor import WorkflowError, load_workflow
from nineshift.engine.model import FeatureTable
from nineshift.engine.paths import flow_outputs_dir

__all__ = ["router"]

router = APIRouter(tags=["run"])


@router.post("/run", response_model=RunResponse, status_code=202)
def start_run(request: GraphRequest) -> RunResponse:
    """Validate the graph, then execute it on a background thread."""
    try:
        workflow = load_workflow({"nodes": request.nodes, "edges": request.edges})
    except WorkflowError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    job = job_store.create()
    job_store.start(job, workflow, _with_output_dir(request.params))
    return RunResponse(job_id=job.id, status=job.status)


def _with_output_dir(params: dict[str, Any]) -> dict[str, Any]:
    """Default the ``output_dir`` workflow variable to the per-flow folder.

    Writer paths the UI rewrote as ``${output_dir}/name`` need the variable
    defined at run and at schema propagation alike; an explicit client
    value always wins.
    """
    variables = dict(params)
    if "output_dir" not in variables:
        variables["output_dir"] = flow_outputs_dir(variables.get("flow_name"))
    return variables


@router.get("/run/{job_id}", response_model=StatusResponse)
def run_status(job_id: str) -> StatusResponse:
    """Report a job's current status and captured log."""
    job = job_store.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"No job with id {job_id!r}")
    return StatusResponse(**job.to_status_json())


@router.get("/preview/{job_id}/{node_id}")
def preview(job_id: str, node_id: str, port: str = "out") -> StreamingResponse:
    """Stream a finished node's output port as an Arrow IPC stream."""
    table = _preview_table(job_id, node_id, port)
    return _arrow_stream(table)


@router.get("/preview/{job_id}/{node_id}/rows", response_model=PreviewRowsJson)
def preview_rows(
    job_id: str,
    node_id: str,
    port: str = "out",
    limit: int = Query(50, ge=1, le=500),
) -> PreviewRowsJson:
    """Return a small JSON preview of one output port for the results table.

    The Arrow endpoint above stays the programmatic/headless path; this one
    deliberately needs no Arrow parser in the UI (no new JS dependency).
    """
    table = _preview_table(job_id, node_id, port)
    arrow = _as_arrow_table(table)
    total = arrow.num_rows
    limited = arrow.slice(0, limit) if limit < total else arrow
    columns = [
        PreviewColumnJson(name=field.name, type=str(field.type)) for field in arrow.schema
    ]
    names = [field.name for field in arrow.schema]
    rows = [
        [_json_value(record.get(name)) for name in names] for record in limited.to_pylist()
    ]
    return PreviewRowsJson(
        node_id=node_id,
        port=port,
        total_rows=total,
        columns=columns,
        rows=rows,
        truncated=total > limit,
    )


def _preview_table(job_id: str, node_id: str, port: str) -> FeatureTable:
    job = job_store.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"No job with id {job_id!r}")
    if job.result is None:
        raise HTTPException(
            status_code=409,
            detail=f"Job {job_id!r} is {job.status}; preview needs a finished run.",
        )
    table = job.result.tables.get((node_id, port))
    if table is None:
        raise HTTPException(
            status_code=404,
            detail=f"Node {node_id!r} has no output on port {port!r}.",
        )
    return table


def _as_arrow_table(table: FeatureTable) -> pa.Table:
    arrow_obj = table.to_arrow()
    if isinstance(arrow_obj, pa.RecordBatchReader):
        return arrow_obj.read_all()
    return arrow_obj


def _json_value(value: Any) -> Any:
    """Coerce one Arrow value into something JSON can carry unchanged."""
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, bytes | bytearray | memoryview):
        return f"<{len(bytes(value))} bytes>"
    return str(value)


def _arrow_stream(table: FeatureTable) -> StreamingResponse:
    # duckdb may return a Table or a RecordBatchReader depending on version.
    arrow_table = _as_arrow_table(table)

    def _gen() -> Iterator[bytes]:
        sink = pa.BufferOutputStream()
        with pa.ipc.new_stream(sink, arrow_table.schema) as writer:
            writer.write_table(arrow_table)
        yield sink.getvalue().to_pybytes()

    return StreamingResponse(
        _gen(),
        media_type="application/vnd.apache.arrow.stream",
        headers={"Content-Disposition": 'attachment; filename="preview.arrow"'},
    )
