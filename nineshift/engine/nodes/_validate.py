"""Shared plumbing for validation gates.

A validation gate passes its input through unchanged when the data is clean and
raises a hinted :class:`SchemaError` when it is not. The executor surfaces that
as a failed node (the rows after it are marked *not run*), so a gate is a hard
stop with a fixable reason - never a silent coercion.

The split between the two halves of the node contract matters here:

* ``infer_schema`` is *pure*, so it can only catch **configuration** mistakes -
  a field that does not exist, a domain check on a missing column. It returns
  the identity schema (a gate never changes the shape).
* the **data** check lives in ``run``: whether a value is actually missing, out
  of range, or duplicated cannot be known from the schema alone, and
  ``infer_schema`` is forbidden from touching rows.

The hint is the product: a failing gate says how many rows are wrong, shows an
example, and names the node that fixes it.
"""

from __future__ import annotations

from typing import Any, ClassVar

from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes._transform import TransformNode
from nineshift.engine.schema import Schema

__all__ = ["ValidationNode"]


class ValidationNode(TransformNode):
    """One-in / one-out gate: identity schema, data check in ``run``."""

    input_ports: ClassVar[dict[str, Any]] = TransformNode.input_ports
    output_ports: ClassVar[dict[str, Any]] = TransformNode.output_ports

    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)
        self._check_config(in_schema)
        # A gate never changes the shape; clean rows pass straight through.
        return {"out": in_schema}

    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        src = inputs["in"]
        out_schema = self.infer_schema({"in": src.schema})["out"]
        self._validate(src)
        return {"out": self._table(src, src.relation, schema=out_schema)}

    def _check_config(self, schema: Schema) -> None:
        """Pure configuration check, run during inference. Default: nothing."""

    def _validate(self, src: FeatureTable) -> None:
        """Data check, run during execution. Raise a hinted ``SchemaError`` on failure."""
        raise NotImplementedError
