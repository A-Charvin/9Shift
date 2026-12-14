"""Tests for node discovery (nineshift.engine.registry).

Discovery is a scan, not a hand-kept list: importing every node module under
``nineshift.engine.nodes`` (plus ``nineshift.nodes`` entry points) must populate
the registry with exactly the concrete ``Node`` subclasses, and a newly added
module must be picked up with no central edit. These tests pin that contract.
"""

from __future__ import annotations

import pytest

from nineshift.engine import registry
from nineshift.engine.node import Node


def test_discovery_finds_all_builtin_nodes() -> None:
    classes = registry.list_node_classes()
    ids = {c.type_id for c in classes}
    # A representative spread across categories.
    assert {"read.csv", "attribute.manage", "row.filter", "geometry.buffer",
            "write.geopackage", "validate.attributes"} <= ids
    # Every discovered class is a concrete Node subclass.
    for cls in classes:
        assert issubclass(cls, Node)
        assert cls.type_id in registry.registry


def test_discovery_is_idempotent() -> None:
    first = registry.list_node_classes()
    second = registry.list_node_classes()
    assert {c.type_id for c in first} == {c.type_id for c in second}


def test_get_node_class_unknown_raises_with_known_list() -> None:
    with pytest.raises(KeyError) as excinfo:
        registry.get_node_class("does.not.exist")
    assert "does.not.exist" in str(excinfo.value)


def test_duplicate_type_id_is_rejected() -> None:
    from nineshift.engine.node import SchemaMap, TableMap

    class FakeA(Node):
        type_id = "test.dup"

        def infer_schema(self, input_schemas: SchemaMap) -> SchemaMap:
            return {}

        def run(self, inputs: TableMap) -> TableMap:
            return {}

    class FakeB(Node):
        type_id = "test.dup"

        def infer_schema(self, input_schemas: SchemaMap) -> SchemaMap:
            return {}

        def run(self, inputs: TableMap) -> TableMap:
            return {}

    registry.register(FakeA)
    with pytest.raises(ValueError, match="Duplicate node type_id"):
        registry.register(FakeB)
    # cleanup so other tests see a clean registry
    registry.registry.pop("test.dup", None)


def test_scan_registers_any_node_subclass_in_a_module() -> None:
    """The scanner registers every concrete Node subclass defined in a module.

    This is the seam that makes a dropped-in node self-registering: a
    new module only has to define a Node subclass; discovery does the rest.
    """
    import sys
    import types

    from nineshift.engine.node import SchemaMap, TableMap
    from nineshift.engine.nodes._transform import TransformNode

    mod = types.ModuleType("nineshift_probe_module")

    class TmpProbe(TransformNode):
        type_id = "test.tmp_probe"
        display_name = "Temp Probe"
        category = "transform"

        def infer_schema(self, input_schemas: SchemaMap) -> SchemaMap:
            return {"out": self._input_schema(input_schemas)}

        def run(self, inputs: TableMap) -> TableMap:
            return {"out": inputs["in"]}

    TmpProbe.__module__ = mod.__name__
    mod.TmpProbe = TmpProbe  # type: ignore[attr-defined]
    sys.modules[mod.__name__] = mod

    try:
        registry._register_from_module(mod)
        assert registry.registry["test.tmp_probe"] is TmpProbe
    finally:
        registry.registry.pop("test.tmp_probe", None)
        sys.modules.pop(mod.__name__, None)
