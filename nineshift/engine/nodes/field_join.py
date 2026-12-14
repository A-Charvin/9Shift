"""``join.field`` - match left rows to right rows by equal field values.

The relational join: attach a lookup table's columns to your data by a shared
key. A county-code reference table brings the county *name* onto each address; a
list of valid street names tags rows that are (and are not) on file. It is the
attribute-join counterpart to :class:`~nineshift.engine.nodes.spatial_join.SpatialJoin`,
and it is what a *reference-table domain check* is built from - join the code
column against an authoritative list, then gate the rows where the lookup came
back empty.

Two fields name the match: a ``left_field`` from the left table and a
``right_field`` from the right one (they need not share a name). By default the
right table's columns are added alongside the left's; a right name that
collides with a left one is prefixed ``right_`` so nothing is overwritten.
"""

from __future__ import annotations

import logging
from typing import Any

from nineshift.engine.nodes._join import JoinNode
from nineshift.engine.schema import Schema, SchemaError

__all__ = ["FieldJoin"]

logger = logging.getLogger(__name__)


class FieldJoin(JoinNode):
    type_id = "join.field"
    display_name = "Join by Field"
    category = "transform"
    description = "Match rows to a lookup table by equal field values."

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "left_field": {
                    "type": "string",
                    "description": "Field in the left (main) table to match on.",
                },
                "right_field": {
                    "type": "string",
                    "description": "Field in the right (lookup) table to match against.",
                },
                "how": {
                    "type": "string",
                    "enum": ["inner", "left"],
                    "default": "inner",
                    "description": "'inner' keeps only matched rows; 'left' keeps "
                    "every left row and fills blanks where there is no match.",
                },
            },
            "required": ["left_field", "right_field"],
            "additionalProperties": False,
        }

    def _require_field(self, schema: Schema, name: str, side: str) -> None:
        if not schema.has_field(name):
            from nineshift.engine.expr import suggest_field

            suggestion = suggest_field(name, schema.field_names())
            if suggestion is not None:
                hint = f"Did you mean {suggestion.upper()}?"
            else:
                hint = "Available fields: " + ", ".join(schema.field_names())
            raise SchemaError(
                f"{side} field {name!r} is not in the {side} table",
                field="left_field" if side == "left" else "right_field",
                hint=hint,
            )

    def _on(self, left: Schema, right: Schema) -> str:
        left_field = str(self.params["left_field"])
        right_field = str(self.params["right_field"])
        self._require_field(left, left_field, "left")
        self._require_field(right, right_field, "right")
        return f"l.{self._col(left_field)} = r.{self._col(right_field)}"

    def _join_keyword(self) -> str:
        return "LEFT JOIN" if str(self.params.get("how", "inner")) == "left" else "JOIN"
