"""9Shift: an open-source, offline-first visual data-transformation engine.

The headless Python API (:func:`nineshift.run`, :func:`nineshift.Workflow`, …) is
exposed lazily so ``import nineshift`` stays cheap; the engine's heavier
dependencies load only when the API is first touched.

>>> import nineshift
>>> wf = nineshift.Workflow().add("w", "write.geopackage", path="out.gpkg")  # doctest: +SKIP
"""

from __future__ import annotations

from typing import Any

__version__ = "0.1.0"

__all__ = [
    "ExecutionResult",
    "FeatureTable",
    "Workflow",
    "__version__",
    "output",
    "propagate",
    "rows",
    "run",
    "run_file",
]

_LAZY = frozenset(
    {
        "ExecutionResult",
        "FeatureTable",
        "Workflow",
        "output",
        "propagate",
        "rows",
        "run",
        "run_file",
    }
)


def __getattr__(name: str) -> Any:
    if name in _LAZY:
        from nineshift import headless

        return getattr(headless, name)
    raise AttributeError(f"module 'nineshift' has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(__all__)
