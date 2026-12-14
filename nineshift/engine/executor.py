"""Execution orchestration: topological sort, param substitution, per-node cache.

The executor walks the graph in dependency order, wiring each node's input
``FeatureTable``s from the outputs of its upstream nodes. Every node output is
cached on disk keyed by ``(node_type, resolved_params, input_keys, engine)`` so
re-running an unchanged graph is effectively instant (brief §2.6).
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from nineshift.engine.cache import NodeCache
from nineshift.engine.model import FeatureTable
from nineshift.engine.node import Node
from nineshift.engine.registry import get_node_class
from nineshift.engine.schema import Schema, SchemaError

__all__ = [
    "ExecutionResult",
    "NodeRunError",
    "NodeRunRecord",
    "Workflow",
    "WorkflowError",
    "infer_only",
    "load_workflow",
    "run_workflow",
]

logger = logging.getLogger(__name__)

_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


class WorkflowError(Exception):
    """Raised for structurally invalid workflows (bad edges, cycles)."""


@dataclass
class Workflow:
    """A parsed workflow graph."""

    nodes: list[dict[str, Any]]
    edges: list[dict[str, Any]]

    def node_by_id(self, node_id: str) -> dict[str, Any]:
        for n in self.nodes:
            if n.get("id") == node_id:
                return n
        raise WorkflowError(f"No node with id {node_id!r}")


@dataclass
class NodeRunRecord:
    """One line of the verbose run log: what happened to one node.

    ``status`` is ``ran`` (executed), ``cached`` (loaded from cache), ``failed``
    (raised), or ``not_run`` (skipped because an earlier node failed). ``rows``
    maps each output port to its row count, so multi-output nodes (a filter's
    passed/failed ports) are reported honestly.
    """

    node_id: str
    node_type: str
    status: str
    duration_ms: float = 0.0
    rows: dict[str, int] = field(default_factory=dict)
    cache_key: str | None = None
    message: str | None = None
    hint: str | None = None
    #: File a writer node wrote (from its output provenance), so the UI can
    #: offer "Show in folder". None for every other node and on failure.
    output_path: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "node_type": self.node_type,
            "status": self.status,
            "duration_ms": round(self.duration_ms, 2),
            "rows": dict(self.rows),
            "cache_key": self.cache_key,
            "message": self.message,
            "hint": self.hint,
            "output_path": self.output_path,
        }


@dataclass
class ExecutionResult:
    """Outputs of a workflow run: each ``(node_id, port)`` -> ``FeatureTable``."""

    tables: dict[tuple[str, str], FeatureTable] = field(default_factory=dict)
    cache_keys: dict[str, str] = field(default_factory=dict)
    ran: set[str] = field(default_factory=set)
    cached: set[str] = field(default_factory=set)
    records: list[NodeRunRecord] = field(default_factory=list)
    total_ms: float = 0.0

    def summary(self) -> dict[str, float]:
        """Counts per status plus wall-clock time, for the UI's run header."""
        counts = {"ran": 0, "cached": 0, "failed": 0, "not_run": 0}
        for record in self.records:
            if record.status in counts:
                counts[record.status] += 1
        return {
            "ran": counts["ran"],
            "cached": counts["cached"],
            "failed": counts["failed"],
            "not_run": counts["not_run"],
            "total_ms": round(self.total_ms, 2),
        }


class NodeRunError(SchemaError):
    """A node failed during ``run``.

    Subclasses :class:`SchemaError` so callers keep using the established
    user-facing ``message``/``hint`` contract, while carrying the partial
    :class:`ExecutionResult` so the run log can still report which nodes
    succeeded and which never got a chance to run.
    """

    def __init__(
        self,
        message: str,
        *,
        field: str | None = None,
        hint: str | None = None,
        result: ExecutionResult,
    ) -> None:
        super().__init__(message, field=field, hint=hint)
        self.result = result


def load_workflow(data: dict[str, Any]) -> Workflow:
    nodes = data.get("nodes")
    edges = data.get("edges", [])
    if not isinstance(nodes, list) or not nodes:
        raise WorkflowError("Workflow must contain a non-empty 'nodes' list")
    for node in nodes:
        if "id" not in node or "type" not in node:
            raise WorkflowError(f"Each node needs 'id' and 'type': {node!r}")
    return Workflow(nodes=nodes, edges=edges)


# -- param substitution ---------------------------------------------------
def _substitute(value: Any, variables: dict[str, Any]) -> Any:
    if isinstance(value, str):
        def repl(match: re.Match[str]) -> str:
            name = match.group(1)
            if name not in variables:
                raise WorkflowError(f"Undefined parameter ${{{name}}}")
            return str(variables[name])

        return _VAR.sub(repl, value)
    if isinstance(value, dict):
        return {k: _substitute(v, variables) for k, v in value.items()}
    if isinstance(value, list):
        return [_substitute(v, variables) for v in value]
    return value


# -- graph helpers --------------------------------------------------------
def _topological_order(workflow: Workflow) -> list[str]:
    ids = [n["id"] for n in workflow.nodes]
    id_set = set(ids)
    indegree = {node_id: 0 for node_id in ids}
    adjacency: dict[str, list[str]] = {node_id: [] for node_id in ids}

    for edge in workflow.edges:
        src = _edge_end(edge, ("from", "source"))
        dst = _edge_end(edge, ("to", "target"))
        if src not in id_set:
            raise WorkflowError(f"Edge references unknown source node {src!r}")
        if dst not in id_set:
            raise WorkflowError(f"Edge references unknown target node {dst!r}")
        adjacency[src].append(dst)
        indegree[dst] += 1

    # Kahn's algorithm (stable: preserve declaration order among ready nodes).
    ready = [node_id for node_id in ids if indegree[node_id] == 0]
    order: list[str] = []
    while ready:
        current = ready.pop(0)
        order.append(current)
        for nxt in adjacency[current]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                ready.append(nxt)

    if len(order) != len(ids):
        cyclic = [node_id for node_id in ids if node_id not in order]
        raise WorkflowError(f"Workflow contains a cycle involving: {', '.join(cyclic)}")
    return order


def _edge_end(edge: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        if key in edge:
            return str(edge[key])
    raise WorkflowError(f"Edge is missing one of {keys}: {edge!r}")


def _port(edge: dict[str, Any], keys: tuple[str, ...], default: str | None) -> str | None:
    for key in keys:
        if key in edge:
            return str(edge[key])
    return default


# -- execution ------------------------------------------------------------
def run_workflow(
    workflow: Workflow,
    *,
    variables: dict[str, Any] | None = None,
    cache_dir: str | os.PathLike[str] | None = None,
) -> ExecutionResult:
    variables = variables or {}
    order = _topological_order(workflow)
    cache = NodeCache(cache_dir) if cache_dir is not None else None  # type: ignore[arg-type]

    result = ExecutionResult()
    started = time.perf_counter()
    output_keys: dict[tuple[str, str], str] = {}

    # Pre-index incoming edges per node.
    incoming: dict[str, list[dict[str, Any]]] = {node_id: [] for node_id in order}
    for edge in workflow.edges:
        incoming[_edge_end(edge, ("to", "target"))].append(edge)

    for index, node_id in enumerate(order):
        node_def = workflow.node_by_id(node_id)
        node_type = str(node_def["type"])
        raw_params = node_def.get("params", {}) or {}
        params = _substitute(raw_params, variables)
        node_cls = get_node_class(node_type)
        node_started = time.perf_counter()

        # Gather inputs + their cache keys.
        input_tables: dict[str, FeatureTable] = {}
        input_keys: list[str] = []
        for edge in incoming[node_id]:
            src_id = _edge_end(edge, ("from", "source"))
            src_port = _port(edge, ("from_port", "source_port", "sourceHandle"), None)
            dst_port = _port(edge, ("to_port", "target_port", "targetHandle"), None)
            if src_port is None:
                src_cls = node_cls_of(src_id, workflow)
                src_port = _default_port(src_cls, src_id, workflow, outputs=True)
            if dst_port is None:
                dst_port = _default_port(node_cls, node_id, workflow, outputs=False)
            assert src_port is not None and dst_port is not None
            input_tables[dst_port] = result.tables[(src_id, src_port)]
            input_keys.append(output_keys[(src_id, src_port)])

        # Compute per-output cache keys.
        base_key = (
            cache.compute_key(node_type, params, input_keys)
            if cache is not None
            else hashlib.sha256(
                (node_type + repr(sorted(params.items())) + "|".join(sorted(input_keys))).encode()
            ).hexdigest()
        )
        result.cache_keys[node_id] = base_key
        out_ports = list(node_cls.output_ports.keys())
        port_keys = {
            port: hashlib.sha256(f"{base_key}|{port}".encode()).hexdigest()
            for port in out_ports
        }

        # Decide whether we can load from cache instead of running.
        fully_cached = (
            cache is not None
            and all(cache.has(pk) for pk in port_keys.values())
            and not _stale_sink(node_cls, node_type, params, port_keys, cache)
        )

        if fully_cached and cache is not None:
            logger.debug("cache hit for node %s", node_id)
            result.cached.add(node_id)
            rows: dict[str, int] = {}
            loaded: list[FeatureTable] = []
            for port in out_ports:
                pk = port_keys[port]
                table = cache.load(pk)
                result.tables[(node_id, port)] = table
                output_keys[(node_id, port)] = pk
                rows[port] = _count_rows(node_id, port, table)
                loaded.append(table)
            duration_ms = (time.perf_counter() - node_started) * 1000
            result.records.append(
                NodeRunRecord(
                    node_id=node_id,
                    node_type=node_type,
                    status="cached",
                    duration_ms=duration_ms,
                    rows=rows,
                    cache_key=base_key,
                    output_path=_record_output_path(loaded),
                )
            )
            logger.info(
                "cached %s (%s): %s in %.1f ms",
                node_id,
                node_type,
                _rows_label(rows),
                duration_ms,
            )
            continue

        # Run the node. Construction is inside the try because params are
        # validated in the node's constructor and can raise SchemaError.
        logger.debug("running node %s (%s)", node_id, node_type)
        try:
            instance: Node = node_cls(params)
            outputs = instance.run(input_tables)
        except SchemaError as exc:
            duration_ms = (time.perf_counter() - node_started) * 1000
            _record_failure(
                result,
                order[index + 1 :],
                workflow,
                node_id=node_id,
                node_type=node_type,
                message=exc.message,
                hint=exc.hint,
                duration_ms=duration_ms,
                base_key=base_key,
                started=started,
            )
            raise NodeRunError(
                exc.message,
                field=exc.field,
                hint=exc.hint,
                result=result,
            ) from exc
        except Exception as exc:
            duration_ms = (time.perf_counter() - node_started) * 1000
            message = f"Node {node_id!r} ({node_type}) failed: {exc}"
            hint = "Check the node's parameters and inputs."
            _record_failure(
                result,
                order[index + 1 :],
                workflow,
                node_id=node_id,
                node_type=node_type,
                message=message,
                hint=hint,
                duration_ms=duration_ms,
                base_key=base_key,
                started=started,
            )
            raise NodeRunError(message, hint=hint, result=result) from exc

        result.ran.add(node_id)
        rows = {}
        for port, table in outputs.items():
            out_key: str | None = port_keys.get(port)
            if out_key is None:  # pragma: no cover - node produced an undeclared port
                out_key = hashlib.sha256(f"{base_key}|{port}".encode()).hexdigest()
            result.tables[(node_id, port)] = table
            output_keys[(node_id, port)] = out_key
            rows[port] = _count_rows(node_id, port, table)
            if cache is not None:
                cache.store(out_key, table)

        duration_ms = (time.perf_counter() - node_started) * 1000
        result.records.append(
            NodeRunRecord(
                node_id=node_id,
                node_type=node_type,
                status="ran",
                duration_ms=duration_ms,
                rows=rows,
                cache_key=base_key,
                output_path=_record_output_path(outputs.values()),
            )
        )
        logger.info(
            "ran %s (%s): %s in %.1f ms",
            node_id,
            node_type,
            _rows_label(rows),
            duration_ms,
        )

    result.total_ms = (time.perf_counter() - started) * 1000
    return result


def _rows_label(rows: dict[str, int]) -> str:
    if not rows:
        return "no output"
    return ", ".join(f"{port} {count} rows" for port, count in rows.items())


def _record_output_path(tables: Iterable[FeatureTable]) -> str | None:
    """The file a writer node wrote, from its output provenance (if any)."""
    for table in tables:
        raw = table.provenance.get("path")
        if isinstance(raw, str) and raw:
            return raw
    return None


def _count_rows(node_id: str, port: str, table: FeatureTable) -> int:
    """Row count for one output port. A count failure must not fail the run."""
    try:
        return table.count()
    except Exception as exc:  # noqa: BLE001 - logging/limits must not break a run
        logger.warning("could not count rows for %s:%s: %s", node_id, port, exc)
        return 0


def _record_failure(
    result: ExecutionResult,
    remaining_ids: list[str],
    workflow: Workflow,
    *,
    node_id: str,
    node_type: str,
    message: str,
    hint: str | None,
    duration_ms: float,
    base_key: str,
    started: float,
) -> None:
    """Record the failing node and mark the rest of the order as not run."""
    result.records.append(
        NodeRunRecord(
            node_id=node_id,
            node_type=node_type,
            status="failed",
            duration_ms=duration_ms,
            cache_key=base_key,
            message=message,
            hint=hint,
        )
    )
    result.cache_keys.setdefault(node_id, base_key)
    for remaining_id in remaining_ids:
        remaining_def = workflow.node_by_id(remaining_id)
        result.records.append(
            NodeRunRecord(
                node_id=remaining_id,
                node_type=str(remaining_def["type"]),
                status="not_run",
                message=f"Not run: {node_id} failed first.",
            )
        )
    result.total_ms = (time.perf_counter() - started) * 1000
    logger.info(
        "failed %s (%s) after %.1f ms: %s%s",
        node_id,
        node_type,
        duration_ms,
        message,
        f" ({hint})" if hint else "",
    )


def _stale_sink(
    node_cls: type[Node],
    node_type: str,
    params: dict[str, Any],
    port_keys: dict[str, str],
    cache: NodeCache,
) -> bool:
    """A sink is stale (must re-run) if its output file was removed."""
    if node_type == "write.geopackage":
        path = params.get("path")
        if isinstance(path, str) and not os.path.exists(path):
            return True
    return False


def _default_port(
    node_cls: type[Node],
    node_id: str,
    workflow: Workflow,
    *,
    outputs: bool,
) -> str | None:
    ports = node_cls.output_ports if outputs else node_cls.input_ports
    if not ports:
        return None
    return next(iter(ports))


def infer_only(workflow: Workflow, variables: dict[str, Any] | None = None) -> dict[str, Any]:
    """Propagate schemas without executing (used by the API in Phase 3)."""
    variables = variables or {}
    order = _topological_order(workflow)
    incoming: dict[str, list[dict[str, Any]]] = {node_id: [] for node_id in order}
    for edge in workflow.edges:
        incoming[_edge_end(edge, ("to", "target"))].append(edge)

    schemas: dict[str, Schema] = {}
    errors: dict[str, Any] = {}
    # node_id -> {port: Schema}
    node_outputs: dict[str, dict[str, Schema]] = {}

    for node_id in order:
        node_def = workflow.node_by_id(node_id)
        node_type = str(node_def["type"])
        params = _substitute(node_def.get("params", {}) or {}, variables)
        node_cls = get_node_class(node_type)

        input_schemas: dict[str, Schema] = {}
        upstream_error = False
        for edge in incoming[node_id]:
            src_id = _edge_end(edge, ("from", "source"))
            src_port = _port(edge, ("from_port", "source_port", "sourceHandle"), None)
            dst_port = _port(edge, ("to_port", "target_port", "targetHandle"), None)
            if src_port is None:
                src_cls = node_cls_of(src_id, workflow)
                src_port = _default_port(src_cls, src_id, workflow, outputs=True)
            if dst_port is None:
                dst_port = _default_port(node_cls, node_id, workflow, outputs=False)
            if src_id in errors:
                upstream_error = True
                continue
            assert src_port is not None and dst_port is not None
            produced = node_outputs.get(src_id, {})
            if src_port in produced:
                input_schemas[dst_port] = produced[src_port]

        if upstream_error:
            errors[node_id] = SchemaError(
                "Upstream node has an error",
                hint="Fix the upstream node first.",
            ).to_json()
            continue

        try:
            instance: Node = node_cls(params)
            outputs = instance.infer_schema(input_schemas)
        except SchemaError as exc:
            errors[node_id] = exc.to_json()
            continue
        except Exception as exc:  # noqa: BLE001 - surface as user-facing error
            errors[node_id] = SchemaError(
                f"Could not infer schema: {exc}",
                hint="Check the node's configuration.",
            ).to_json()
            continue

        node_outputs[node_id] = outputs
        for port, schema in outputs.items():
            schemas[f"{node_id}:{port}"] = schema

    return {
        "schemas": {key: schema.to_json() for key, schema in schemas.items()},
        "errors": errors,
    }


def node_cls_of(node_id: str, workflow: Workflow) -> type[Node]:
    node_def = workflow.node_by_id(node_id)
    return get_node_class(str(node_def["type"]))
