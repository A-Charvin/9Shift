"""Where 9Shift keeps files the user did not give an exact home.

Saved flows live in ``~/9Shift/Flows`` (see ``nineshift/api/browse.py``).
Run outputs typed as a bare relative name (``out.geojson``) used to resolve
against the server's working directory -- in dev, the repo root, which
surprised everyone. They now resolve under ``~/9Shift/Outputs``, optionally
per flow (``~/9Shift/Outputs/<flow-name>/``), which the app creates on
demand: it is the app's own managed area, unlike user-chosen folders, which
must already exist (see ``VectorWriter._copy``).
"""

from __future__ import annotations

import os
import re

__all__ = [
    "OUTPUTS_ENV_VAR",
    "flow_outputs_dir",
    "is_under_outputs_root",
    "outputs_root",
    "sanitize_flow_segment",
]

#: Environment override for the outputs root (tests, portable installs).
OUTPUTS_ENV_VAR = "NINESHIFT_OUTPUTS_DIR"

_UNSAFE_SEGMENT_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WHITESPACE = re.compile(r"\s+")


def outputs_root() -> str:
    """The directory relative output paths resolve under."""
    override = os.environ.get(OUTPUTS_ENV_VAR)
    if override:
        return os.path.abspath(os.path.expanduser(override))
    return os.path.join(os.path.expanduser("~"), "9Shift", "Outputs")


def sanitize_flow_segment(name: str | None) -> str:
    """One safe folder segment for a flow name (``"my flow"`` -> ``"my-flow"``)."""
    cleaned = _UNSAFE_SEGMENT_CHARS.sub("-", (name or "").strip())
    cleaned = _WHITESPACE.sub("-", cleaned).strip(".-")
    return cleaned[:80] or "Untitled"


def flow_outputs_dir(flow_name: str | None) -> str:
    """The per-flow outputs folder. Returned, not created -- callers decide."""
    return os.path.join(outputs_root(), sanitize_flow_segment(flow_name))


def is_under_outputs_root(path: str) -> bool:
    """True when ``path`` is inside the outputs root (app-managed area)."""
    root = os.path.abspath(outputs_root())
    target = os.path.abspath(path)
    try:
        return os.path.commonpath([root, target]) == root
    except ValueError:  # different drives on Windows
        return False
