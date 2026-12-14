"""``row.dedupe`` - drop duplicate rows, optionally on a key.

Real address and parcel data is full of exact or near-exact repeats. This node
keeps the first row for each distinct key (or each distinct *whole row* when no
key is given), which is the usual "collapse to one record per address" step.

Two notes on honesty:

* **Which duplicate survives is arbitrary** without a deterministic ordering.
  When you need "keep the newest", sort upstream with :class:`SortRows` first;
  this node then keeps the first of each run.
* The key columns are *not* removed from the output - the node deduplicates on
  them, it does not project them away (that is :class:`SelectFields`' job).
"""

from __future__ import annotations

import logging
from typing import Any

from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.nodes._sql import quote_ident
from nineshift.engine.nodes._transform import TransformNode
from nineshift.engine.schema import Schema, SchemaError

__all__ = ["DedupeRows"]

logger = logging.getLogger(__name__)


class DedupeRows(TransformNode):
    type_id = "row.dedupe"
    display_name = "Remove Duplicates"
    category = "transform"
    description = "Keep the first row for each distinct key (or each distinct whole row)."

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "columns": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Key columns that define a duplicate. Empty = the whole row.",
                },
            },
            "additionalProperties": False,
        }

    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)
        cols = [str(c) for c in self.params.get("columns") or []]
        if cols:
            self._require_fields(in_schema, cols, label="field")
        # Deduplication never changes the shape.
        return {"out": in_schema}

    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        src = inputs["in"]
        self.infer_schema({"in": src.schema})
        cols = [str(c) for c in self.params.get("columns") or []]

        with registered({"in": src}) as aliases:
            alias = aliases["in"]
            if cols:
                keys = ", ".join(quote_ident(self._resolve(src, c)) for c in cols)
                partition = f"PARTITION BY {keys}"
            else:
                # Whole-row de-dup: partition by every column.
                partition = "PARTITION BY " + ", ".join(quote_ident(c) for c in src.columns())
            # The inner query adds a row-number helper; the outer projection
            # lists the real columns so the helper never reaches the output
            # (an engine without ``* EXCLUDE`` needs the explicit list anyway).
            keep = ", ".join(quote_ident(c) for c in src.schema.field_names())
            rel = src.sql(
                f"SELECT {keep} FROM ("
                f"SELECT *, row_number() OVER ({partition}) AS _nineshift_rn FROM {alias}"
                f") WHERE _nineshift_rn = 1"
            )
        return {"out": self._table(src, rel)}

    def _resolve(self, src: FeatureTable, name: str) -> str:
        for col in src.columns():
            if col.lower() == name.lower():
                return col
        raise SchemaError(  # pragma: no cover - infer_schema already checked
            f"Column {name!r} is not in the incoming table",
            hint="Available fields: " + ", ".join(src.columns()),
        )
