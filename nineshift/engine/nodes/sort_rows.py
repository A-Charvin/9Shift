"""``row.sort`` - order rows by one or more columns.

Order is the thing a lazy relation can express but a wrong ``ORDER BY`` makes
silent: sorting a ZIP code stored as text puts ``"10021"`` after ``"9999"``.
The node validates every sort field against the incoming schema (with a
did-you-mean hint) so a typo fails before any data moves, and passes the
``ORDER BY`` straight through to DuckDB so collation and NULL ordering are the
engine's, not a reimplementation.
"""

from __future__ import annotations

import logging
from typing import Any

from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.nodes._sql import quote_ident
from nineshift.engine.nodes._transform import TransformNode
from nineshift.engine.schema import Schema, SchemaError

__all__ = ["SortRows"]

logger = logging.getLogger(__name__)


class SortRows(TransformNode):
    type_id = "row.sort"
    display_name = "Sort Rows"
    category = "transform"
    description = "Order rows by one or more columns, each ascending or descending."

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "sort": {
                    "type": "array",
                    "description": "Ordered list of sort keys.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "field": {"type": "string"},
                            "ascending": {"type": "boolean", "default": True},
                        },
                        "required": ["field"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["sort"],
            "additionalProperties": False,
        }

    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)
        keys = self._sort_keys()
        for key in keys:
            if not in_schema.has_field(str(key["field"])):
                from nineshift.engine.expr import suggest_field

                bad = str(key["field"])
                hint = None
                suggestion = suggest_field(bad, in_schema.field_names())
                if suggestion is not None:
                    hint = f"Did you mean {suggestion.upper()}?"
                else:
                    hint = "Available fields: " + ", ".join(in_schema.field_names())
                raise SchemaError(
                    f"Cannot sort by {bad!r}: it is not in the incoming table",
                    field="sort",
                    hint=hint,
                )
        # Sorting never changes the shape; the schema rides along unchanged.
        return {"out": in_schema}

    def _sort_keys(self) -> list[dict[str, Any]]:
        raw = self.params.get("sort") or []
        if not raw:
            raise SchemaError(
                "No sort keys given",
                field="sort",
                hint="Add at least one field to sort by.",
            )
        return [dict(k) for k in raw]

    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        src = inputs["in"]
        self.infer_schema({"in": src.schema})
        keys = self._sort_keys()

        order = []
        for key in keys:
            name = self._resolve(src, str(key["field"]))
            direction = "ASC" if key.get("ascending", True) else "DESC"
            order.append(f"{quote_ident(name)} {direction}")
        order_by = ", ".join(order)

        with registered({"in": src}) as aliases:
            rel = src.sql(f"SELECT * FROM {aliases['in']} ORDER BY {order_by}")
        return {"out": self._table(src, rel)}

    def _resolve(self, src: FeatureTable, name: str) -> str:
        for col in src.columns():
            if col.lower() == name.lower():
                return col
        raise SchemaError(  # pragma: no cover - infer_schema already checked
            f"Column {name!r} is not in the incoming table",
            hint="Available fields: " + ", ".join(src.columns()),
        )
