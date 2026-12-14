"""9Shift self-update tooling: inspect and update JS (Bun) and Python (uv) deps."""

from nineshift.deps.manager import (
    AuditResult,
    DependencyStatus,
    ToolVersions,
    UpdateResult,
    audit_js,
    bun_outdated,
    bun_update,
    detect_tools,
    parse_outdated_table,
    uv_update,
)

__all__ = [
    "AuditResult",
    "DependencyStatus",
    "ToolVersions",
    "UpdateResult",
    "audit_js",
    "bun_outdated",
    "bun_update",
    "detect_tools",
    "parse_outdated_table",
    "uv_update",
]
