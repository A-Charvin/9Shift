"""``POST /schema/propagate`` - schema inference without execution.

Wraps :func:`nineshift.engine.executor.infer_only` so the UI can show each node's
predicted output fields (and any errors) as the graph is edited, before a run.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from nineshift.api.schemas import ErrorJson, GraphRequest, PropagateResponse
from nineshift.engine.executor import WorkflowError, infer_only, load_workflow
from nineshift.engine.paths import flow_outputs_dir

__all__ = ["router"]

router = APIRouter(tags=["schema"])


@router.post("/schema/propagate")
def propagate(request: GraphRequest) -> PropagateResponse:
    """Return predicted output schemas keyed by ``node_id:port`` plus per-node errors."""
    try:
        workflow = load_workflow({"nodes": request.nodes, "edges": request.edges})
        result = infer_only(workflow, variables=_with_output_dir(request.params))
    except WorkflowError as exc:
        return PropagateResponse(schemas={}, errors={"_graph": ErrorJson(message=str(exc))})
    return PropagateResponse(
        schemas=result["schemas"],
        errors={nid: ErrorJson(**e) for nid, e in result["errors"].items()},
    )


def _with_output_dir(params: dict[str, Any]) -> dict[str, Any]:
    """Default ``output_dir`` like ``POST /run`` does, so the two agree."""
    variables = dict(params)
    if "output_dir" not in variables:
        variables["output_dir"] = flow_outputs_dir(variables.get("flow_name"))
    return variables
