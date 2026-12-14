"""``string.extract`` - pull parts out of a text column with a regex.

The companion to ``string.split``: where splitting cuts on a delimiter, this
node *searches*. One pattern, any number of capture groups, one new column per
group. It is the node you reach for when an address arrives as one line and the
house number, the street name and the ZIP have to become separate attributes.

Two rules keep it honest:

* **The pattern is RE2.** Constructs RE2 cannot run - look-ahead, look-behind,
  backreferences, atomic groups, conditionals - are refused when the node is
  configured, with the offending construct named, rather than failing later
  inside the engine.
* **No match is null, not an error.** A row that does not match gets nulls in
  the new columns. That is a data fact, not a failure, and the three states
  stay three states. ``required`` flips it: a row that must match and does not
  is a hard error naming the row.

The new columns are appended after the incoming ones and typed as text, because
a capture group is text; cast afterwards if a number is wanted.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.nodes._sql import quote_ident, sql_lit
from nineshift.engine.nodes._transform import TransformNode
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError

__all__ = ["StringExtract"]

logger = logging.getLogger(__name__)

#: RE2 cannot run these, so the editor must refuse them (engine-spec §12).
_UNSUPPORTED = {
    r"\(\?=": "look-ahead (?=...)",
    r"\(\?<!": "look-behind (?<!...)",
    r"\(\?>": "atomic groups (?>...)",
    r"\(\?\(": "conditional patterns (?()|)",
    r"\\[1-9]": "backreferences inside the pattern (\\1)",
}


class StringExtract(TransformNode):
    type_id = "string.extract"
    display_name = "Extract with Regex"
    category = "transform"
    description = "Pull capture groups out of a text column into new columns."

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "field": {"type": "string", "description": "Text column to search."},
                "pattern": {
                    "type": "string",
                    "description": "RE2 pattern; each capture group becomes a column.",
                },
                "outputs": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Name for each capture group, in order.",
                },
                "required": {
                    "type": "boolean",
                    "default": False,
                    "description": "Refuse the run when a row does not match.",
                },
            },
            "required": ["field", "pattern", "outputs"],
            "additionalProperties": False,
        }

    # -- schema -----------------------------------------------------------
    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)
        field = in_schema.get_field(str(self.params["field"]))
        if field is None:
            from nineshift.engine.expr import suggest_field

            name = str(self.params["field"])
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

        names = self._outputs()
        groups = self._group_count()
        if len(names) != groups:
            raise SchemaError(
                f"The pattern has {groups} capture group(s) but "
                f"{len(names)} output name(s) were given",
                field="outputs",
                hint="Give one output name per capture group, in order.",
            )
        clashes = [n for n in names if in_schema.has_field(n)]
        if clashes:
            raise SchemaError(
                f"Output column {clashes[0]!r} already exists",
                field="outputs",
                hint="Pick a name that is not already in the table.",
            )

        out_fields = tuple(in_schema.fields) + tuple(
            FieldDef(name=name, type=FieldType.VARCHAR) for name in names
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
        pattern = str(self.params["pattern"])
        names = self._outputs()
        real = src.schema.get_field(str(self.params["field"])).name  # type: ignore[union-attr]
        column = quote_ident(real)

        if bool(self.params.get("required", False)):
            self._check_required(src, column, pattern)

        with registered({"in": src}) as aliases:
            projections = [quote_ident(n) for n in src.schema.field_names()]
            for index, name in enumerate(names, start=1):
                # regexp_extract returns '' for a non-match; the node's contract
                # is null, so the empty string is folded back to null.
                expr = (
                    f"NULLIF(regexp_extract({column}, {sql_lit(pattern)}, {index}), '')"
                )
                projections.append(f"{expr} AS {quote_ident(name)}")
            rel = src.sql(
                f"SELECT {', '.join(projections)} FROM ({aliases['in']}) AS t"
            )
        return {"out": self._table(src, rel, schema=schema)}

    def _check_required(self, src: FeatureTable, column: str, pattern: str) -> None:
        """A row that must match and does not is a hard error, not a null."""
        with registered({"in": src}) as aliases:
            bad = src.sql(
                f"SELECT count(*) FROM ({aliases['in']}) AS t "
                f"WHERE {column} IS NOT NULL "
                f"AND NOT regexp_matches({column}, {sql_lit(pattern)})"
            ).fetchall()
        count = int(bad[0][0]) if bad else 0
        if count:
            raise SchemaError(
                f"{count} row(s) do not match the pattern",
                field="pattern",
                hint="Clear the required switch to let non-matching rows through "
                "with nulls, or fix the pattern.",
            )

    # -- params -----------------------------------------------------------
    def _outputs(self) -> list[str]:
        raw: list[Any] = self.params.get("outputs") or []
        return [str(name) for name in raw]

    def _group_count(self) -> int:
        pattern = str(self.params["pattern"])
        self._refuse_unsupported(pattern)
        try:
            return re.compile(pattern).groups
        except re.error as exc:
            raise SchemaError(
                f"The pattern is not valid: {exc}",
                field="pattern",
                hint="9Shift runs RE2 patterns; check the bracket and group "
                "balance.",
            ) from exc

    @staticmethod
    def _refuse_unsupported(pattern: str) -> None:
        for needle, label in _UNSUPPORTED.items():
            if re.search(needle, pattern):
                raise SchemaError(
                    f"The pattern uses {label}, which the engine cannot run",
                    field="pattern",
                    hint="Rewrite the pattern without it; 9Shift runs the RE2 "
                    "dialect.",
                )
