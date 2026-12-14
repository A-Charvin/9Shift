"""Node contract: the ABC every node type implements, plus port specs.

A node is a pure-ish transformation over the schema contract:

* :meth:`Node.infer_schema` is *pure* (cached peeks only), *total* (every output
  port yields a ``Schema`` or a ``SchemaError`` is raised), and *symmetric* with
  :meth:`Node.run` - ``run`` builds its output schema by calling
  ``infer_schema`` (brief §2.5).
* :meth:`Node.run` executes the transformation, returning new
  ``FeatureTable`` instances.
"""

from __future__ import annotations

import copy
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar

import jsonschema

from nineshift.engine.schema import Schema, SchemaError

if TYPE_CHECKING:  # avoid import cycle at runtime
    from nineshift.engine.model import FeatureTable

__all__ = ["Node", "PortSpec"]

SchemaMap = dict[str, "Schema"]
TableMap = dict[str, "FeatureTable"]


@dataclass(frozen=True)
class PortSpec:
    """Describes one input or output port of a node."""

    name: str
    label: str = ""
    # Multiple upstream edges may feed this input (fan-in).
    accepts_multiple: bool = False
    # Port carries a geometry column (UI draws a badge).
    geometry: bool = False
    # An input port that may be left unconnected (engine-spec §10).
    optional: bool = False
    # A port that carries rejected features + rejection_code.
    rejection: bool = False

    def __post_init__(self) -> None:
        if not self.label:
            object.__setattr__(self, "label", self.name)


class Node(ABC):
    """Base class for all node types.

    Subclasses set the ``ClassVar`` metadata and implement ``infer_schema`` /
    ``run``. Parameters are validated against ``params_schema()`` on
    construction, so an invalid node config fails loudly and early with a
    user-facing hint.
    """

    type_id: ClassVar[str]
    display_name: ClassVar[str]
    category: ClassVar[str] = "general"
    description: ClassVar[str] = ""
    #: True for a node kept only so old flows still load; the palette hides it
    #: in favour of the consolidated node that replaces it (engine-spec §14).
    deprecated: ClassVar[bool] = False
    input_ports: ClassVar[dict[str, PortSpec]] = {}
    output_ports: ClassVar[dict[str, PortSpec]] = {}

    def __init__(self, params: dict[str, Any] | None = None) -> None:
        resolved = dict(params or {})
        self._validate_params(resolved)
        self.params = resolved

    # -- parameter contract ----------------------------------------------
    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        """A JSON Schema for this node's ``params`` object.

        Subclasses override. Consumed by the ``/nodes`` API to render the UI
        inspector form.
        """
        return {"type": "object", "properties": {}, "additionalProperties": True}

    def _validate_params(self, params: dict[str, Any]) -> None:
        try:
            jsonschema.validate(params, self.params_schema())
        except jsonschema.ValidationError as exc:
            path = ".".join(str(p) for p in exc.absolute_path) or "(root)"
            raise SchemaError(
                f"Invalid parameter {path!r}: {exc.message}",
                field=path,
                hint="Check the node's parameter form.",
            ) from exc

    # -- port contract ----------------------------------------------------
    @classmethod
    def describe(cls) -> dict[str, Any]:
        """Serializable description for the ``/nodes`` API."""
        return {
            "type_id": cls.type_id,
            "display_name": cls.display_name,
            "category": cls.category,
            "description": cls.description,
            "deprecated": cls.deprecated,
            "params_schema": with_widget_hints(cls.params_schema()),
            "inputs": {name: _port_json(p) for name, p in cls.input_ports.items()},
            "outputs": {name: _port_json(p) for name, p in cls.output_ports.items()},
        }

    # -- the two halves of the contract ----------------------------------
    @abstractmethod
    def infer_schema(self, input_schemas: SchemaMap) -> SchemaMap:
        """Pure schema propagation. Returns ``{output_port: Schema}``.

        Must not mutate inputs or perform I/O beyond cached peeks. Raise
        :class:`SchemaError` (with ``hint``) on invalid configuration.
        """
        raise NotImplementedError

    @abstractmethod
    def run(self, inputs: TableMap) -> TableMap:
        """Execute the node. Returns ``{output_port: FeatureTable}``.

        Implementations should call ``infer_schema`` to obtain the output
        schema so the two halves cannot drift apart.
        """
        raise NotImplementedError

    # -- optional input / run-once (engine-spec §10) ----------------------
    @classmethod
    def optional_input_ports(cls) -> dict[str, PortSpec]:
        """Input ports that may be left unconnected."""
        return {name: spec for name, spec in cls.input_ports.items() if spec.optional}

    @classmethod
    def run_once_capable(cls) -> bool:
        """True when every input is optional, so the node can run with no data."""
        return bool(cls.input_ports) and all(p.optional for p in cls.input_ports.values())

    def runs_once(self, inputs: TableMap) -> bool:
        """True when this execution is the no-input run-once mode."""
        return self.run_once_capable() and not inputs


# -- presentation hints (``x-widget``) ------------------------------------
#
# The inspector renders from hints the engine declares, not from name lists
# in the UI (audit §7.2). A node MAY declare ``"x-widget"`` on any property
# (or nested column) in its ``params_schema``; declared hints always win.
# Known widgets: ``path``, ``expression``, ``function``, ``field`` (one
# existing column), ``fields`` (a list of columns), ``nested`` (object with
# ``properties``), ``object-map`` (free key/value map), ``rows`` (generic
# array-of-objects table), ``sort`` (the field+direction row editor) and
# ``output-path`` (a SAVE destination; writers also declare ``x-extensions``
# with their accepted file endings, first one the default).
#
# ``with_widget_hints`` fills in hints a node did not declare, so the legacy
# catalog works during migration. The name sets below are that legacy shim -
# they live engine-side, next to the schemas they describe, and new nodes
# should declare ``x-widget`` explicitly instead of relying on them.
_SPECIAL_WIDGETS: dict[str, str] = {
    "path": "path",
    "expression": "expression",
    "function": "function",
}
_SINGLE_FIELD_PARAMS = frozenset(
    {
        "field",
        "x_field",
        "y_field",
        "left_field",
        "right_field",
        "output_field",
        "geometry_wkt_field",
        "arg1",
        "arg2",
        "input",
        "output",
        "from",
        "order_by",
    }
)
_FIELD_LIST_PARAMS = frozenset({"fields", "columns"})


def _structural_widget(prop: dict[str, Any]) -> str | None:
    """Widget implied by a property's shape alone (no name involved)."""
    if prop.get("type") == "object":
        return "nested" if prop.get("properties") else "object-map"
    if prop.get("type") == "array":
        items = prop.get("items")
        if isinstance(items, dict) and items.get("type") == "object":
            columns = items.get("properties") or {}
            if set(columns) == {"field", "ascending"}:
                return "sort"
            return "rows"
    return None


def _legacy_widget(name: str, prop: dict[str, Any]) -> str | None:
    if name in _SPECIAL_WIDGETS:
        return _SPECIAL_WIDGETS[name]
    if name in _SINGLE_FIELD_PARAMS and prop.get("type") == "string":
        return "field"
    if name in _FIELD_LIST_PARAMS:
        return "fields"
    return _structural_widget(prop)


def _augment_property(name: str, prop: Any) -> None:
    if not isinstance(prop, dict):
        return
    if "x-widget" not in prop:
        widget = _legacy_widget(name, prop)
        if widget is not None:
            prop["x-widget"] = widget
    properties = prop.get("properties")
    if isinstance(properties, dict):
        for child_name, child in properties.items():
            _augment_property(str(child_name), child)
    items = prop.get("items")
    if isinstance(items, dict):
        item_properties = items.get("properties")
        if isinstance(item_properties, dict):
            for child_name, child in item_properties.items():
                _augment_property(str(child_name), child)


def with_widget_hints(schema: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of ``schema`` with missing ``x-widget`` hints filled.

    Hints a node declared itself are never overwritten, and the node's own
    ``params_schema()`` result is not mutated (validation still sees exactly
    what the node declared).
    """
    result = copy.deepcopy(schema)
    properties = result.get("properties")
    if isinstance(properties, dict):
        for name, prop in properties.items():
            _augment_property(str(name), prop)
    return result


def _port_json(port: PortSpec) -> dict[str, Any]:
    return {
        "name": port.name,
        "label": port.label,
        "accepts_multiple": port.accepts_multiple,
        "geometry": port.geometry,
        "optional": port.optional,
        "rejection": port.rejection,
    }
