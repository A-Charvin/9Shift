"""``string.concatenate`` - join columns and constants into one text column.

The node that builds a single line from parts: house number, street name and
unit into one address line, or a county and a state into one label.

The only real decision is what a null part does, and the node makes it
explicit rather than guessing:

* ``skip_nulls`` off (the default) - a null anywhere makes the whole result
  null. This is SQL's own rule and it is the honest one: a missing part means
  the whole value is unknown.
* ``skip_nulls`` on - null and empty parts are dropped and the rest are joined,
  which is what you want when the unit designator is usually absent.

The separator is literal text and may be empty. The output column is always
text, even when every input is a number.
"""

from __future__ import annotations

import logging
from typing import Any

from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.nodes._sql import quote_ident, sql_lit
from nineshift.engine.nodes._transform import TransformNode
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError

__all__ = ["StringConcatenate"]

logger = logging.getLogger(__name__)


class StringConcatenate(TransformNode):
    type_id = "string.concatenate"
    display_name = "Concatenate Values"
    category = "transform"
    description = "Join columns and constants into one text column."

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "fields": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Columns to join, in order.",
                },
                "separator": {
                    "type": "string",
                    "description": "Literal text placed between the parts.",
                    "default": " ",
                },
                "output": {
                    "type": "string",
                    "description": "Name of the new column.",
                },
                "skip_nulls": {
                    "type": "boolean",
                    "default": False,
                    "description": "Drop null and empty parts instead of "
                    "making the whole result null.",
                },
            },
            "required": ["fields", "output"],
            "additionalProperties": False,
        }

    # -- schema -----------------------------------------------------------
    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)
        names = self._fields()
        if not names:
            raise SchemaError(
                "No columns were given to concatenate",
                field="fields",
                hint="Pick at least one column, or use Manage Attributes to set "
                "a constant value.",
            )
        for name in names:
            self._require_field(in_schema, name)

        output = str(self.params["output"])
        if in_schema.has_field(output):
            raise SchemaError(
                f"Output column {output!r} already exists",
                field="output",
                hint="Pick a name that is not already in the table.",
            )

        out_fields = tuple(in_schema.fields) + (
            FieldDef(name=output, type=FieldType.VARCHAR),
        )
        out_schema = Schema(
            fields=out_fields,
            geometry_field=in_schema.geometry_field,
            crs=in_schema.crs,
            row_count=in_schema.row_count,
            provenance={**in_schema.provenance, "source": self.type_id},
        )
        return {"out": out_schema}

    def _require_field(self, in_schema: Schema, name: str) -> FieldDef:
        from nineshift.engine.expr import suggest_field

        field = in_schema.get_field(name)
        if field is None:
            suggestion = suggest_field(name, in_schema.field_names())
            hint = (
                f"Did you mean {suggestion.upper()}?"
                if suggestion is not None
                else "Available fields: " + ", ".join(in_schema.field_names())
            )
            raise SchemaError(
                f"Column {name!r} is not in the incoming table",
                field="fields",
                hint=hint,
            )
        return field

    # -- execution --------------------------------------------------------
    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        src = inputs["in"]
        schema = self.infer_schema({"in": src.schema})["out"]
        separator = str(self.params.get("separator", " "))
        output = str(self.params["output"])
        skip_nulls = bool(self.params.get("skip_nulls", False))

        parts = [
            quote_ident(src.schema.get_field(name).name)  # type: ignore[union-attr]
            for name in self._fields()
        ]
        if skip_nulls:
            # concat_ws drops nulls; empty strings are folded to null first so
            # that "no unit" does not leave a stray separator. The cast is what
            # makes that comparison legal for a numeric column.
            cleaned = [f"NULLIF(CAST({p} AS VARCHAR), '')" for p in parts]
            expr = f"concat_ws({sql_lit(separator)}, {', '.join(cleaned)})"
        else:
            joined = f" || {sql_lit(separator)} || ".join(parts)
            expr = f"({joined})"

        with registered({"in": src}) as aliases:
            projections = [quote_ident(n) for n in src.schema.field_names()]
            projections.append(f"{expr} AS {quote_ident(output)}")
            rel = src.sql(
                f"SELECT {', '.join(projections)} FROM ({aliases['in']}) AS t"
            )
        return {"out": self._table(src, rel, schema=schema)}

    def _fields(self) -> list[str]:
        raw: list[Any] = self.params.get("fields") or []
        return [str(name) for name in raw]
