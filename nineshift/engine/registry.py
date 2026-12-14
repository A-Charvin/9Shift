"""Node registry: maps ``type_id`` to node class and powers ``GET /nodes``.

Discovery is a **scan**, not a hand-maintained list. On first use the registry
imports every node module under :mod:`nineshift.engine.nodes` and collects their
:class:`~nineshift.engine.node.Node` subclasses, plus any third-party packages
that advertise 9Shift nodes through the ``nineshift.nodes`` entry-point group.
Dropping a new node module into that package is enough to register it -
no central list to edit.

The registration primitive stays the same either way: a class becomes a node by
being a concrete ``Node`` subclass with a unique ``type_id``.
"""

from __future__ import annotations

import importlib
import inspect
import logging
import pkgutil
from typing import Any

from nineshift.engine.node import Node

__all__ = [
    "get_node_class",
    "list_node_classes",
    "register",
    "registry",
]

logger = logging.getLogger(__name__)

# type_id -> Node subclass
registry: dict[str, type[Node]] = {}

# Entry-point group third-party packages use to advertise node modules.
_ENTRY_POINT_GROUP = "nineshift.nodes"

_discovered = False


def register(node_cls: type[Node]) -> type[Node]:
    """Register a node class under its ``type_id`` (usable as a decorator)."""
    existing = registry.get(node_cls.type_id)
    if existing is not None and existing is not node_cls:
        raise ValueError(
            f"Duplicate node type_id {node_cls.type_id!r}: "
            f"{existing.__module__}.{existing.__name__} and "
            f"{node_cls.__module__}.{node_cls.__name__}"
        )
    registry[node_cls.type_id] = node_cls
    return node_cls


def _iter_node_modules() -> list[str]:
    """Module names to import for discovery: builtins + entry-point packages."""
    from nineshift.engine import nodes as nodes_pkg

    names = [
        f"{nodes_pkg.__name__}.{info.name}"
        for info in pkgutil.iter_modules(nodes_pkg.__path__)
        if not info.name.startswith("_")
    ]

    try:
        from importlib.metadata import entry_points

        for ep in entry_points(group=_ENTRY_POINT_GROUP):
            names.append(ep.value)
    except Exception:  # pragma: no cover - metadata backend differences
        logger.debug("entry-point discovery skipped", exc_info=True)

    return names


def _register_from_module(module: Any) -> None:
    """Register every concrete ``Node`` subclass defined in ``module``.

    A concrete subclass with no ``type_id`` is a shared base for other nodes in
    the module (not a node itself), so it is skipped with a debug note rather
    than breaking discovery for every other node.
    """
    for obj in vars(module).values():
        if not (
            isinstance(obj, type)
            and issubclass(obj, Node)
            and obj is not Node
            and not inspect.isabstract(obj)
            and obj.__module__ == module.__name__
        ):
            continue
        if not getattr(obj, "type_id", None):
            logger.debug(
                "Skipping %s.%s: no type_id (shared base class, not a node)",
                module.__name__,
                obj.__name__,
            )
            continue
        register(obj)


def discover() -> None:
    """Import node modules and populate the registry. Idempotent."""
    global _discovered
    if _discovered:
        return
    for mod_name in _iter_node_modules():
        try:
            module = importlib.import_module(mod_name)
        except Exception:  # pragma: no cover - a broken plugin must not kill discovery
            logger.warning("Failed to import node module %r", mod_name, exc_info=True)
            continue
        _register_from_module(module)
    _discovered = True


def list_node_classes() -> list[type[Node]]:
    discover()
    return list(registry.values())


def get_node_class(type_id: str) -> type[Node]:
    discover()
    try:
        return registry[type_id]
    except KeyError as exc:
        known = ", ".join(sorted(registry))
        raise KeyError(f"Unknown node type {type_id!r} (known: {known})") from exc


def all_schemas() -> list[dict[str, Any]]:
    """Serializable descriptions for every registered node (the ``/nodes`` payload)."""
    return [cls.describe() for cls in list_node_classes()]
