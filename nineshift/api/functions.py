"""``GET /functions`` - the function registry as data (the node surface).

The expression surface is ``@Name(...)``; this endpoint is the same registry
rendered for a form or an editor, so the two surfaces can never drift apart.
"""

from __future__ import annotations

from fastapi import APIRouter

from nineshift.api.schemas import FunctionsResponse
from nineshift.engine.functions import describe_functions

__all__ = ["router"]

router = APIRouter(tags=["functions"])


@router.get("/functions", response_model=FunctionsResponse)
def list_functions() -> FunctionsResponse:
    """Return every registered function's ``describe()`` output, sorted by name."""
    return FunctionsResponse(functions=describe_functions())
