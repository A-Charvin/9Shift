"""Shared plumbing for single-input transforms.

Most of the catalog is a *transform*: one table in, one table out, same row
shape (give or take the columns a node is meant to change). They all repeat the
same three steps - require the ``in`` port, validate against the incoming
schema, and wrap a new relation in a :class:`FeatureTable` that preserves the
spatial metadata (CRS + geometry column) unless the node deliberately changes
it. That lives here so each transform node is only its own logic.

A transform that *does* change the shape (drops the geometry column, reprojects,
builds a new geometry) passes a new ``Schema`` to :meth:`TransformNode._table`;
one that only reorders/renames/retypes columns uses ``Schema.with_fields`` and
lets the spatial metadata ride along.
"""

from __future__ import annotations

from typing import Any, ClassVar

from nineshift.engine.model import FeatureTable
from nineshift.engine.node import Node, PortSpec
from nineshift.engine.schema import Schema, SchemaError

__all__ = ["TransformNode"]


class TransformNode(Node):
    """Base class for one-input / one-output transforms."""

    input_ports: ClassVar[dict[str, PortSpec]] = {"in": PortSpec("in", "Rows")}
    output_ports: ClassVar[dict[str, PortSpec]] = {
        "out": PortSpec("out", "Rows", geometry=True)
    }

    # -- helpers shared by subclasses ------------------------------------
    def _input_schema(self, input_schemas: dict[str, Schema]) -> Schema:
        """The ``in`` schema, or a ``SchemaError`` pointing at the missing port."""
        if "in" not in input_schemas:
            raise SchemaError(
                f"{self.display_name} has no input connected",
                hint="Connect an upstream node to this node's input port.",
            )
        return input_schemas["in"]

    def _table(
        self,
        src: FeatureTable,
        relation: Any,
        *,
        schema: Schema | None = None,
        provenance: dict[str, Any] | None = None,
    ) -> FeatureTable:
        """Wrap ``relation`` in a ``FeatureTable`` carrying ``src``'s spatial setup.

        ``schema`` defaults to ``src.schema`` (so CRS and geometry column ride
        along for transforms that do not change them); pass a new schema when
        the node changes the shape.
        """
        out_schema = schema if schema is not None else src.schema
        return FeatureTable(
            relation=relation,
            schema=out_schema,
            connection=src.connection,
            crs=out_schema.crs,
            geometry_field=out_schema.geometry_field,
            provenance=provenance if provenance is not None else {"source": self.type_id},
        )

    def _require_fields(self, schema: Schema, names: list[str], *, label: str) -> None:
        """Raise a hinted ``SchemaError`` naming the first missing field in ``names``."""
        for name in names:
            if not schema.has_field(name):
                from nineshift.engine.expr import suggest_field

                hint = None
                suggestion = suggest_field(name, schema.field_names())
                if suggestion is not None:
                    hint = f"Did you mean {suggestion.upper()}?"
                else:
                    hint = "Available fields: " + ", ".join(schema.field_names())
                raise SchemaError(
                    f"{label} {name!r} is not in the incoming table",
                    field=label.split("_")[0] if "_" in label else None,
                    hint=hint,
                )
