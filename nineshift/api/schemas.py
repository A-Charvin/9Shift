"""Pydantic request/response models for the 9Shift API."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

__all__ = [
    "ErrorJson",
    "FunctionsResponse",
    "GraphRequest",
    "NodeRunJson",
    "NodesResponse",
    "PreviewColumnJson",
    "PreviewRowsJson",
    "PropagateResponse",
    "RunResponse",
    "RunSummaryJson",
    "StatusResponse",
]


class GraphRequest(BaseModel):
    """A full graph payload: nodes, edges, and optional workflow variables."""

    nodes: list[dict[str, Any]] = Field(default_factory=list)
    edges: list[dict[str, Any]] = Field(default_factory=list)
    params: dict[str, Any] = Field(default_factory=dict)


class ErrorJson(BaseModel):
    message: str
    field: str | None = None
    hint: str | None = None


class PropagateResponse(BaseModel):
    schemas: dict[str, dict[str, Any]] = Field(default_factory=dict)
    errors: dict[str, ErrorJson] = Field(default_factory=dict)


class NodesResponse(BaseModel):
    nodes: list[dict[str, Any]] = Field(default_factory=list)


class FunctionsResponse(BaseModel):
    functions: list[dict[str, Any]] = Field(default_factory=list)


class RunResponse(BaseModel):
    job_id: str
    status: str


class NodeRunJson(BaseModel):
    """One node's outcome in a run: status, rows per output port, and timing."""

    node_id: str
    node_type: str
    status: str
    duration_ms: float = 0.0
    rows: dict[str, int] = Field(default_factory=dict)
    cache_key: str | None = None
    message: str | None = None
    hint: str | None = None
    #: File a writer node wrote ("Show in folder"); None otherwise.
    output_path: str | None = None


class RunSummaryJson(BaseModel):
    ran: int = 0
    cached: int = 0
    failed: int = 0
    not_run: int = 0
    total_ms: float = 0.0


class StatusResponse(BaseModel):
    job_id: str
    status: str
    log: list[str] = Field(default_factory=list)
    error: str | None = None
    error_hint: str | None = None
    nodes: list[NodeRunJson] = Field(default_factory=list)
    summary: RunSummaryJson | None = None


class PreviewColumnJson(BaseModel):
    name: str
    type: str


class PreviewRowsJson(BaseModel):
    """A small JSON preview of one output port (no Arrow dependency in the UI)."""

    node_id: str
    port: str
    total_rows: int
    columns: list[PreviewColumnJson] = Field(default_factory=list)
    rows: list[list[Any]] = Field(default_factory=list)
    truncated: bool = False
