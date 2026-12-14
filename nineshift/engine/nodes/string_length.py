"""``string.length`` - measure a text column into a new integer column.

Two measures, because they answer different questions: ``characters`` counts
what a person sees, ``bytes`` counts what the file stores. They differ the
moment a value holds anything outside ASCII, which is exactly when a fixed-width
export starts failing.

A null input gives a null length. There is nothing to measure, and inventing a
zero would quietly turn "unknown" into "empty".
"""

from __future__ import annotations

import logging
from typing import Any

from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.nodes._sql import quote_ident
from nineshift.engine.nodes._transform import TransformNode
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError

__all__ = ["StringLength"]

logger = logging.getLogger(__name__)

_UNITS = {"characters": "length({0})", "bytes": "strlen({0})"}


class StringLength(TransformNode):
    type_id = "string.length"
    display_name = "Measure Text Length"
    category = "transform"
    description = "Count the characters or bytes in a text column."

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "field": {"type": "string", "description": "Text column to measure."},
                "output": {"type": "string", "description": "New column for the count."},
                "unit": {
                    "type": "string",
                    "enum": sorted(_UNITS),
                    "default": "characters",
                    "description": "Count characters or bytes.",
                },
            },
            "required": ["field", "output"],
            "additionalProperties": False,
        }

    # -- schema -----------------------------------------------------------
    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)
        name = str(self.params["field"])
        field = in_schema.get_field(name)
        if field is None:
            from nineshift.engine.expr import suggest_field

            suggestion = suggest_field(name, in_schema.field_names())
            hint = (
                f"Did you mean {suggestion.upper()}?"
                if suggestion is not None
                else "Available fields: " + ", ".join(in_schema.field_names())
            )
            raise SchemaError(
                f"Column {name!r} is not in the incoming table",
                field="field",
                hint=hint,
            )
        if field.type is not FieldType.VARCHAR and field.type is not FieldType.CHAR:
            raise SchemaError(
                f"Column {name!r} is a {field.type.value}, not text",
                field="field",
                hint="Measuring length needs a text column; cast it first with "
                "Cast Field.",
            )

        output = str(self.params["output"])
        if in_schema.has_field(output):
            raise SchemaError(
                f"Output column {output!r} already exists",
                field="output",
                hint="Pick a name that is not already in the table.",
            )

        out_fields = tuple(in_schema.fields) + (
            FieldDef(name=output, type=FieldType.BIGINT),
        )
        out_schema = Schema(
            fields=out_fields,
            geometry_field=in_schema.geometry_field,
            crs=in_schema.crs,
            row_count=in_schema.row_count,
            provenance={**in_schema.provenance, "source": self.type_id},
        )
        return {"out": out_schema}

    # -- execution --------------------------------------------------------
    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        src = inputs["in"]
        schema = self.infer_schema({"in": src.schema})["out"]
        real = src.schema.get_field(str(self.params["field"])).name  # type: ignore[union-attr]
        output = str(self.params["output"])
        function = _UNITS[str(self.params.get("unit", "characters"))]

        with registered({"in": src}) as aliases:
            projections = [quote_ident(n) for n in src.schema.field_names()]
            measure = function.format(quote_ident(real))
            projections.append(f"{measure} AS {quote_ident(output)}")
            rel = src.sql(
                f"SELECT {', '.join(projections)} FROM ({aliases['in']}) AS t"
            )
        return {"out": self._table(src, rel, schema=schema)}
