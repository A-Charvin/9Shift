"""Headless Python API - build and run 9Shift workflows with no GUI.

This is the scripted-authoring path (brief §10): import ``nineshift``, describe a
graph in Python (or load one from a dict / YAML file), run it through the same
engine the desktop UI uses, and read results back as Arrow or plain Python rows
- no server and no canvas required. It is a first-class surface for automation,
CI, and scheduled batch jobs.

Example
-------
>>> import nineshift
>>> wf = (
...     nineshift.Workflow()
...     .add("read1", "read.csv", path="addresses.csv",
...          x_field="LONGITUDE", y_field="LATITUDE", source_crs=4326)
...     .add("write1", "write.geopackage", path="out.gpkg", target_crs=26915)
...     .connect("read1", "write1")
... )
>>> result = nineshift.run(wf)               # doctest: +SKIP
>>> nineshift.rows(result, "write1")         # doctest: +SKIP
[{'ADDRESS_ID': 1, 'FULL_ADDRESS': '...'}, ...]

The builder is optional sugar: :func:`run` also accepts a plain graph ``dict``
(``{"nodes": [...], "edges": [...]}``) or an already-parsed
``nineshift.engine.executor.Workflow``.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, TypeAlias, cast

import yaml

from nineshift.engine.executor import (
    ExecutionResult,
    infer_only,
    load_workflow,
    run_workflow,
)
from nineshift.engine.executor import (
    Workflow as EngineWorkflow,
)
from nineshift.engine.model import FeatureTable

__all__ = [
    "ExecutionResult",
    "FeatureTable",
    "Workflow",
    "output",
    "propagate",
    "rows",
    "run",
    "run_file",
]

logger = logging.getLogger(__name__)


class Workflow:
    """Fluent builder for a workflow graph.

    Nodes are added with :meth:`add` (keyword arguments become the node's
    params) and wired with :meth:`connect`. Ports may be omitted on a
    connection, in which case the engine uses each node type's default
    input/output port - enough for linear graphs; name them explicitly for
    multi-port nodes such as ``row.filter`` (passed/failed).
    """

    def __init__(
        self,
        nodes: list[dict[str, Any]] | None = None,
        edges: list[dict[str, Any]] | None = None,
    ) -> None:
        self._nodes: list[dict[str, Any]] = list(nodes or [])
        self._edges: list[dict[str, Any]] = list(edges or [])

    def add(self, node_id: str, node_type: str, **params: Any) -> Workflow:
        """Append a node; keyword arguments become its params. Returns self."""
        if any(node["id"] == node_id for node in self._nodes):
            raise ValueError(f"Duplicate node id {node_id!r}")
        self._nodes.append({"id": node_id, "type": node_type, "params": params})
        return self

    def connect(
        self,
        source: str,
        target: str,
        *,
        from_port: str | None = None,
        to_port: str | None = None,
    ) -> Workflow:
        """Add an edge from ``source`` to ``target``. Returns self."""
        edge: dict[str, Any] = {"from": source, "to": target}
        if from_port is not None:
            edge["from_port"] = from_port
        if to_port is not None:
            edge["to_port"] = to_port
        self._edges.append(edge)
        return self

    def to_dict(self) -> dict[str, Any]:
        """The plain ``{nodes, edges}`` mapping the engine consumes."""
        return {"nodes": list(self._nodes), "edges": list(self._edges)}

    def to_engine(self) -> EngineWorkflow:
        """Parse this builder into the engine's validated ``Workflow``."""
        return load_workflow(self.to_dict())


Graph: TypeAlias = Workflow | dict[str, Any] | EngineWorkflow


def _as_engine(graph: Graph) -> EngineWorkflow:
    if isinstance(graph, EngineWorkflow):
        return graph
    if isinstance(graph, Workflow):
        return graph.to_engine()
    if isinstance(graph, dict):
        return load_workflow(graph)
    raise TypeError(f"Unsupported graph type: {type(graph).__name__}")


def run(
    graph: Graph,
    *,
    variables: dict[str, Any] | None = None,
    cache_dir: str | Path | None = None,
) -> ExecutionResult:
    """Execute a workflow and return its :class:`ExecutionResult`.

    ``graph`` may be a :class:`Workflow` builder, a plain graph ``dict``, or a
    parsed engine ``Workflow``. ``variables`` substitutes ``${name}`` params;
    ``cache_dir`` enables the on-disk node cache so a re-run is instant.
    """
    return run_workflow(
        _as_engine(graph),
        variables=variables,
        cache_dir=str(cache_dir) if cache_dir is not None else None,
    )


def run_file(
    path: str | Path,
    *,
    variables: dict[str, Any] | None = None,
    cache_dir: str | Path | None = None,
) -> ExecutionResult:
    """Load a workflow YAML file and run it (the headless CLI equivalent)."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a valid workflow mapping")
    return run_workflow(
        load_workflow(data),
        variables=variables,
        cache_dir=str(cache_dir) if cache_dir is not None else None,
    )


def propagate(graph: Graph, *, variables: dict[str, Any] | None = None) -> dict[str, Any]:
    """Propagate output schemas without executing (``{schemas, errors}``)."""
    return infer_only(_as_engine(graph), variables)


def output(result: ExecutionResult, node_id: str, port: str | None = None) -> FeatureTable:
    """Return one node's output :class:`FeatureTable`.

    With ``port`` omitted, a single-output node returns its only table; a
    multi-output node falls back to a conventional primary port (``out`` /
    ``passed`` / ``result`` / ``geometry``), else the first declared port.
    """
    if port is not None:
        key = (node_id, port)
        if key not in result.tables:
            available = sorted(p for (node, p) in result.tables if node == node_id)
            raise KeyError(f"No output for {node_id!r}:{port}. Available: {available}")
        return result.tables[key]

    candidates = [p for (node, p) in result.tables if node == node_id]
    if not candidates:
        raise KeyError(f"No outputs produced for node {node_id!r}")
    if len(candidates) == 1:
        return result.tables[(node_id, candidates[0])]
    for preferred in ("out", "passed", "result", "geometry"):
        if preferred in candidates:
            return result.tables[(node_id, preferred)]
    return result.tables[(node_id, candidates[0])]


def rows(result: ExecutionResult, node_id: str, port: str | None = None) -> list[dict[str, Any]]:
    """Read a node's output as a list of row dicts (materializes the table)."""
    arrow = output(result, node_id, port).to_arrow()
    # DuckDB 2.0's relation.arrow() yields a RecordBatchReader; normalise to a
    # Table (same as the API's /preview endpoint) before converting to rows.
    table = arrow.read_all() if hasattr(arrow, "read_all") else arrow
    return cast("list[dict[str, Any]]", table.to_pylist())
