"""System endpoints: toolchain versions and in-app dependency updates.

``GET  /system/dependencies``          - toolchain versions + outdated JS/Python deps + audit
``POST /system/dependencies/update``   - apply upgrades (JS via Bun, Python via uv)

This is the backend behind the Phase 4 "Dependencies" panel: it keeps the JS
(Bun) and Python (uv) dependencies current *from within the app*. Updates are
two-tier - the default applies only in-semver-range upgrades (safe); ``latest``
in the request body opts into crossing major versions.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter
from pydantic import BaseModel

from nineshift.deps import manager

__all__ = ["router"]

router = APIRouter(prefix="/system", tags=["system"])
logger = logging.getLogger(__name__)


class UpdateRequest(BaseModel):
    """Which ecosystems to update and whether to allow major-version bumps.

    Both ecosystems default to ``False`` so an update is always explicitly
    requested - a bare POST is a no-op rather than a surprise upgrade.
    """

    javascript: bool = False
    python: bool = False
    latest: bool = False


@router.get("/dependencies")
def get_dependencies() -> dict[str, object]:
    """Report toolchain versions, outdated UI packages, and audit status."""
    tools = manager.detect_tools()

    outdated: list[dict[str, object]] = []
    outdated_error: str | None = None
    try:
        outdated = [
            {
                "name": d.name,
                "current": d.current,
                "update": d.update,
                "latest": d.latest,
                "is_dev": d.is_dev,
                "is_major_behind": d.is_major_behind,
            }
            for d in manager.bun_outdated()
        ]
    except (RuntimeError, FileNotFoundError) as exc:
        outdated_error = str(exc)
        logger.warning("bun outdated failed: %s", exc)

    try:
        audit = manager.audit_js().to_json()
    except (RuntimeError, FileNotFoundError) as exc:  # pragma: no cover - defensive
        audit = {"ok": False, "summary": str(exc), "vulnerabilities": 0, "log": []}

    return {
        "tools": tools.to_json(),
        "javascript": {"outdated": outdated, "error": outdated_error, "audit": audit},
        "python": {
            "note": "Python deps are managed by uv; run an update to upgrade uv.lock.",
        },
    }


@router.post("/dependencies/update")
def update_dependencies(request: UpdateRequest) -> dict[str, object]:
    """Apply dependency upgrades. Returns per-ecosystem results with logs."""
    results: dict[str, object] = {}

    if request.javascript:
        try:
            results["javascript"] = manager.bun_update(latest=request.latest).to_json()
        except FileNotFoundError as exc:
            results["javascript"] = {"ok": False, "command": "bun update", "error": str(exc)}

    if request.python:
        results["python"] = manager.uv_update().to_json()

    return {"applied": results}
