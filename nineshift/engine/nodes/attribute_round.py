"""``attribute.round`` - round numeric columns to a number of decimals.

Rounding is one of those operations every ETL flow needs and every engine gets
subtly differently, so the node is explicit about three things:

* **How many decimals.** ``decimals`` may be negative, which rounds to tens,
  hundreds and so on (``-2`` turns 1234 into 1200).
* **Which way.** ``nearest`` is the familiar half-up rounding, ``up`` is
  ceiling, ``down`` is floor. The choice is per node, not per column.
* **What happens to nulls.** They stay null. Rounding is not a place to invent
  values, so the three states stay three states.

The arithmetic is done by scaling, rounding, and scaling back
(``round(x * 10^d) / 10^d``), which DuckDB evaluates in double precision. The
column keeps its logical type: rounding a ``double`` yields a ``double``, and a
``number`` stays a ``number``.
"""

from __future__ import annotations

import logging
from typing import Any

from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.nodes._sql import quote_ident
from nineshift.engine.nodes._transform import TransformNode
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError

__all__ = ["AttributeRound"]

logger = logging.getLogger(__name__)

_ROUNDING = {
    "nearest": "round({scaled})",
    "up": "ceil({scaled})",
    "down": "floor({scaled})",
}

_NUMERIC = frozenset(
    {
        FieldType.INTEGER,
        FieldType.BIGINT,
        FieldType.DOUBLE,
        FieldType.NUMBER,
    }
)


class AttributeRound(TransformNode):
    type_id = "attribute.round"
    display_name = "Round Attributes"
    category = "transform"
    description = "Round numeric columns to a number of decimals."

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "fields": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Numeric columns to round.",
                },
                "decimals": {
                    "type": "integer",
                    "description": "Decimal places; negative rounds to tens, hundreds, ...",
                    "default": 0,
                },
                "rounding": {
                    "type": "string",
                    "enum": sorted(_ROUNDING),
                    "description": "Which way to round.",
                    "default": "nearest",
                },
            },
            "required": ["fields"],
            "additionalProperties": False,
        }

    # -- schema -----------------------------------------------------------
    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)
        for name in self._fields():
            self._require_numeric(in_schema, name)
        # Rounding never changes a type, so the schema passes through.
        return {
            "out": Schema(
                fields=in_schema.fields,
                geometry_field=in_schema.geometry_field,
                crs=in_schema.crs,
                row_count=in_schema.row_count,
                provenance={**in_schema.provenance, "source": self.type_id},
            )
        }

    def _require_numeric(self, in_schema: Schema, name: str) -> FieldDef:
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
        if field.type not in _NUMERIC:
            raise SchemaError(
                f"Column {name!r} is a {field.type.value}, which cannot be rounded",
                field="fields",
                hint="Rounding needs a numeric column; cast it first with Cast Field.",
            )
        return field

    # -- execution --------------------------------------------------------
    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        src = inputs["in"]
        schema = self.infer_schema({"in": src.schema})["out"]
        decimals = int(self.params.get("decimals", 0))
        rounding = str(self.params.get("rounding", "nearest"))

        scale = 10.0**decimals
        template = _ROUNDING[rounding]
        replacements: dict[str, str] = {}
        for name in self._fields():
            real = src.schema.get_field(name).name  # type: ignore[union-attr]
            column = quote_ident(real)
            scaled = f"({column} * {scale!r})"
            replacements[real] = f"({template.format(scaled=scaled)} / {scale!r})"

        with registered({"in": src}) as aliases:
            rel = src.sql(
                src.engine.select_replacing(
                    aliases["in"], src.schema.field_names(), replacements
                )
            )
        return {"out": self._table(src, rel, schema=schema)}

    def _fields(self) -> list[str]:
        raw: list[Any] = self.params.get("fields") or []
        return [str(name) for name in raw]
