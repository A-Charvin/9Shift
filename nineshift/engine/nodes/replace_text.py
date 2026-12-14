"""``field.replace`` - find and replace text in a column.

The single most common manual cleanup in address data: ``"STREET"`` → ``"St"``,
``"ROAD"`` → ``"Rd"``, trimming a stray suffix. This node does a *literal*
find/replace (not a pattern), because a literal is what a non-coder means by
"replace this with that"; regex-based rewriting is ``string.transform``'s job.

Matching is case-insensitive by default - the address-cleanup default - with an
option to make it exact. Under the hood an insensitive match uses
``regexp_replace`` with the search text escaped, so a ``.`` or ``*`` in the
find string is treated literally, not as a wildcard.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.nodes._sql import quote_ident, sql_lit
from nineshift.engine.nodes._transform import TransformNode
from nineshift.engine.schema import FieldType, Schema, SchemaError

__all__ = ["ReplaceText"]

logger = logging.getLogger(__name__)


class ReplaceText(TransformNode):
    type_id = "field.replace"
    display_name = "Find & Replace"
    category = "transform"
    description = "Replace literal text in a column, optionally case-insensitively."

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "field": {"type": "string", "description": "Text column to edit."},
                "find": {"type": "string", "description": "Literal text to find."},
                "replace": {"type": "string", "description": "Replacement text."},
                "case_sensitive": {
                    "type": "boolean",
                    "default": False,
                    "description": "Match case exactly (default is case-insensitive).",
                },
            },
            "required": ["field", "find", "replace"],
            "additionalProperties": False,
        }

    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)
        name = str(self.params["field"])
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
        if existing.type is not FieldType.VARCHAR:
            raise SchemaError(
                f"Column {name!r} is {existing.type.value}, not text",
                field="field",
                hint="Find & Replace works on text columns; cast it to varchar first.",
            )
        # Values change, the shape does not.
        return {"out": in_schema}

    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        src = inputs["in"]
        self.infer_schema({"in": src.schema})
        name = str(self.params["field"])
        find = str(self.params["find"])
        replace = str(self.params["replace"])
        case_sensitive = bool(self.params.get("case_sensitive", False))

        real_name = src.schema.get_field(name).name  # type: ignore[union-attr]

        # The case-insensitive path passes the 'gi' flags to regexp_replace.
        if not case_sensitive:
            src.engine.require("regexp_replace_flags")

        if case_sensitive:
            expr = f"replace({quote_ident(real_name)}, {sql_lit(find)}, {sql_lit(replace)})"
        else:
            # regexp_replace with an escaped literal pattern + 'gi' for insensitive.
            # Escape regex metacharacters in the find text so it stays literal.
            pattern = re.escape(find).replace("'", "''")
            # regexp_replace treats backslashes in the replacement specially;
            # escape them so the replacement text is inserted literally.
            repl = replace.replace("\\", "\\\\").replace("'", "''")
            expr = (
                f"regexp_replace({quote_ident(real_name)}, '{pattern}', '{repl}', 'gi')"
            )

        with registered({"in": src}) as aliases:
            rel = src.sql(
                f"SELECT * REPLACE ({expr} AS {quote_ident(real_name)}) FROM {aliases['in']}"
            )
        return {"out": self._table(src, rel)}
