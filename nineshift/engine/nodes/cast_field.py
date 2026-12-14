"""``field.cast`` - change a column's logical type.

The fix for the spreadsheet/CSV reality that a ZIP code, a house number, or a
FIPS code arrives as text and needs to be a number (or vice versa) before a
sort, a join, or a range check will behave. The cast happens in SQL
(``CAST(col AS TYPE)``) and the schema's ``FieldDef`` is rewritten to match, so
``infer_schema`` and ``run`` agree on the new type.

Casting is not always legal (text like ``"Main St"`` cannot become an integer).
The node does not try to predict every failure - DuckDB raises at run time - but
it *does* refuse a cast that would destroy the geometry column, since a
geometry cannot become a number and remain the port's geometry.
"""

from __future__ import annotations

import logging
from typing import Any

from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.nodes._sql import quote_ident
from nineshift.engine.nodes._transform import TransformNode
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError

__all__ = ["CastField"]

logger = logging.getLogger(__name__)


class CastField(TransformNode):
    type_id = "field.cast"
    display_name = "Cast Field"
    category = "transform"
    description = "Change a column's type (e.g. text → integer)."

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "field": {"type": "string", "description": "Column to retype."},
                "type": {
                    "type": "string",
                    "enum": [t.value for t in FieldType],
                    "description": "New logical type for the column.",
                },
            },
            "required": ["field", "type"],
            "additionalProperties": False,
        }

    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)
        name = str(self.params["field"])
        target = self._target_type()

        existing = in_schema.get_field(name)
        if existing is None:
            from nineshift.engine.expr import suggest_field

            hint = None
            suggestion = suggest_field(name, in_schema.field_names())
            if suggestion is not None:
                hint = f"Did you mean {suggestion.upper()}?"
            else:
                hint = "Available fields: " + ", ".join(in_schema.field_names())
            raise SchemaError(
                f"Column {name!r} is not in the incoming table",
                field="field",
                hint=hint,
            )

        if existing.type is FieldType.GEOMETRY and target is not FieldType.GEOMETRY:
            raise SchemaError(
                "Cannot cast the geometry column to a non-geometry type",
                field="type",
                hint="Cast an attribute column, or leave the geometry column alone.",
            )

        new_field = FieldDef(
            name=existing.name,
            type=target,
            nullable=existing.nullable,
            null_semantics=existing.null_semantics,
            crs=existing.crs,
            metadata=dict(existing.metadata),
        )
        out_fields = tuple(
            new_field if f.name == existing.name else f for f in in_schema.fields
        )
        # Casting the geometry column to geometry is a no-op; any other cast of
        # an attribute column leaves the port's geometry exactly as it was.
        out_schema = Schema(
            fields=out_fields,
            geometry_field=in_schema.geometry_field,
            crs=in_schema.crs,
            row_count=in_schema.row_count,
            provenance={**in_schema.provenance, "source": self.type_id},
        )
        return {"out": out_schema}

    def _target_type(self) -> FieldType:
        raw = str(self.params["type"])
        try:
            return FieldType(raw)
        except ValueError as exc:
            raise SchemaError(
                f"Unknown field type {raw!r}",
                field="type",
                hint=f"Use one of: {', '.join(t.value for t in FieldType)}.",
            ) from exc

    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        src = inputs["in"]
        out_schema = self.infer_schema({"in": src.schema})["out"]
        name = str(self.params["field"])
        target = self._target_type()

        real_name = src.schema.get_field(name).name  # type: ignore[union-attr]
        cast = src.engine.cast_to(quote_ident(real_name), target.value)
        with registered({"in": src}) as aliases:
            # The backend renders the in-place replace and knows the type name.
            rel = src.sql(
                src.engine.select_replacing(
                    aliases["in"], src.schema.field_names(), {real_name: cast}
                )
            )
        return {"out": self._table(src, rel, schema=out_schema)}
