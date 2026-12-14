"""``GET /nodes`` - list registered node types with their param schemas."""

from __future__ import annotations

from fastapi import APIRouter

from nineshift.api.schemas import NodesResponse
from nineshift.engine.registry import all_schemas

__all__ = ["router"]

router = APIRouter(tags=["nodes"])


@router.get("/nodes", response_model=NodesResponse)
def list_nodes() -> NodesResponse:
    """Return every registered node type's ``describe()`` output."""
    return NodesResponse(nodes=all_schemas())
