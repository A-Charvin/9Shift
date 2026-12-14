"""Node type implementations.

Node discovery is a scan (see :mod:`nineshift.engine.registry`): every module in
this package is imported and its concrete ``Node`` subclasses registered, so
this package intentionally holds no central import list. Add a node by
dropping a new module here; it is picked up automatically.

The names below are still importable from this package (``from
nineshift.engine.nodes import ReadCsv``) for convenience and test ergonomics, but
they are resolved lazily through the registry rather than eagerly re-exported -
so importing the package stays cheap and there is no list to maintain.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from nineshift.engine.node import Node

__all__: list[str] = []


def __getattr__(name: str) -> type[Node]:
    # Resolve a node class by its CamelCase name from the discovered registry.
    from nineshift.engine import registry

    for cls in registry.list_node_classes():
        if cls.__name__ == name:
            return cls
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    from nineshift.engine import registry

    return sorted(cls.__name__ for cls in registry.list_node_classes())
