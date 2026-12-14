"""``field.range_map`` - bucket a numeric column into labelled ranges.

Classifies each row by comparing a numeric column against one or more
user-defined ranges, and adds a new text column naming the range it fell into.
This is the "classify by value band" job: turn a continuous measure (traffic
count, elevation, population) into ordered buckets you can symbolise or group by.

Design follows the reference parameter model for this operation:

* **Inclusive ranges.** A value equal to a boundary matches that range.
* **First match wins, in table order.** When a value could match more than one
  range (e.g. ``0-100`` and ``100-200`` both contain ``100``), the range listed
  first is used. Order is the order of the ``ranges`` array.
* **Open-ended ranges.** A blank ``lo`` matches anything below ``hi``; a blank
  ``hi`` matches anything above ``lo``; both blank matches everything.
* **Default for non-matches.** A value matching no range gets the ``default``
  label, which may be left blank (yielding NULL).
* **Numeric source only, no expressions** - a non-numeric column is a hard error
  with a hint, not a silent cast.

The node never coerces: an unknown column, a non-numeric source, an empty range
table, or a missing label all raise :class:`SchemaError` with a fixable hint.
"""

from __future__ import annotations

import logging
from typing import Any

from nineshift.engine.expr import suggest_field
from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.nodes._sql import quote_ident, sql_lit
from nineshift.engine.nodes._transform import TransformNode
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError

__all__ = ["FieldRangeMap"]

logger = logging.getLogger(__name__)

#: Types whose values can be compared against numeric ranges.
_NUMERIC_TYPES = {FieldType.INTEGER, FieldType.BIGINT, FieldType.DOUBLE}


def _blank(value: Any) -> bool:
    """True when a param value is absent or an empty/whitespace string."""
    return value is None or (isinstance(value, str) and not value.strip())


def _as_range_list(raw: Any) -> list[dict[str, Any]]:
    """Normalise the ``ranges`` param into a list of row dicts."""
    if raw is None:
        return []
    if isinstance(raw, dict):
        return [raw]
    return [row for row in raw if isinstance(row, dict)]


class FieldRangeMap(TransformNode):
    type_id = "field.range_map"
    display_name = "Map Ranges"
    category = "transform"
    description = (
        "Classify a numeric column into labelled ranges, adding a range-label column."
    )

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "field": {
                    "type": "string",
                    "description": "The numeric column to classify.",
                },
                "name": {
                    "type": "string",
                    "description": "Name of the new range-label column to add.",
                },
                "ranges": {
                    "type": "array",
                    "description": "The ranges, tested in order. The first whose "
                    "bounds contain the value (inclusive) names the result.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "lo": {
                                "type": ["number", "null"],
                                "description": "Lower bound (inclusive). Blank = "
                                "open-ended below.",
                            },
                            "hi": {
                                "type": ["number", "null"],
                                "description": "Upper bound (inclusive). Blank = "
                                "open-ended above.",
                            },
                            "label": {
                                "type": "string",
                                "description": "Label stored for rows in this range.",
                            },
                        },
                        "required": ["label"],
                        "additionalProperties": False,
                    },
                },
                "default": {
                    "type": ["string", "null"],
                    "description": "Label for rows matching no range. Blank = NULL.",
                },
            },
            "required": ["field", "name", "ranges"],
            "additionalProperties": False,
        }

    # -- param readers ----------------------------------------------------
    def _field(self) -> str:
        name = self.params.get("field")
        if _blank(name):
            raise SchemaError(
                f"{self.display_name} needs a 'field' to classify",
                field="field",
                hint="Name the numeric column to bucket, e.g. \"DAILY_TRAFFIC\".",
            )
        return str(name)

    def _name(self) -> str:
        name = self.params.get("name")
        if _blank(name):
            raise SchemaError(
                f"{self.display_name} needs a 'name' for the range-label column",
                field="name",
                hint='Give the new column a name, e.g. "TRAFFIC_BAND".',
            )
        return str(name)

    def _ranges(self) -> list[dict[str, Any]]:
        rows = _as_range_list(self.params.get("ranges"))
        if not rows:
            raise SchemaError(
                f"{self.display_name} needs at least one range",
                field="ranges",
                hint="Add a row with a 'label' and at least one of 'lo' / 'hi'.",
            )
        return rows

    def _default_expr(self) -> str:
        """SQL for the no-match label: a literal, or NULL when blank."""
        default = self.params.get("default")
        if _blank(default):
            return "NULL"
        return sql_lit(str(default))

    # -- validation -------------------------------------------------------
    def _real_numeric(self, schema: Schema) -> FieldDef:
        """The source column, insisting it exists and is numeric."""
        name = self._field()
        found = schema.get_field(name)
        if found is None:
            hint: str | None = None
            suggestion = suggest_field(name, schema.field_names())
            if suggestion is not None:
                hint = f"Did you mean {suggestion.upper()}?"
            else:
                hint = "Available fields: " + ", ".join(schema.field_names())
            raise SchemaError(
                f"Column {name!r} is not in the incoming table",
                field="field",
                hint=hint,
            )
        if found.type not in _NUMERIC_TYPES:
            allowed = ", ".join(t.value for t in sorted(_NUMERIC_TYPES, key=lambda t: t.value))
            raise SchemaError(
                f"{self.display_name} needs a numeric column; {found.name!r} is "
                f"{found.type.value}",
                field="field",
                hint=f"Use a column of type {allowed}, or cast it first.",
            )
        return found

    def _guard_new_name(self, schema: Schema, new_name: str) -> None:
        taken = schema.get_field(new_name)
        if taken is not None:
            raise SchemaError(
                f"Column {new_name!r} already exists",
                field="name",
                hint="Pick a different name for the range-label column.",
            )

    # -- schema -----------------------------------------------------------
    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)
        self._real_numeric(in_schema)
        new_name = self._name()
        self._guard_new_name(in_schema, new_name)
        self._ranges()  # presence + shape check

        out_fields = (*in_schema.fields, FieldDef(name=new_name, type=FieldType.VARCHAR))
        return {
            "out": Schema(
                fields=out_fields,
                geometry_field=in_schema.geometry_field,
                crs=in_schema.crs,
                row_count=in_schema.row_count,
                provenance={**in_schema.provenance, "source": self.type_id},
            )
        }

    # -- execution --------------------------------------------------------
    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        src = inputs["in"]
        out_schema = self.infer_schema({"in": src.schema})["out"]
        source = self._real_numeric(src.schema)
        new_name = self._name()

        with registered({"in": src}) as aliases:
            alias = aliases["in"]
            rel = src.sql(self._sql(alias, source.name, new_name, out_schema.field_names()))

        return {"out": self._table(src, rel, schema=out_schema)}

    def _sql(
        self,
        alias: str,
        source_name: str,
        new_name: str,
        out_columns: list[str],
    ) -> str:
        """Build the classify-and-attach SQL.

        Strategy: a ``ranges`` CTE holds the ordered bounds; a LEFT JOIN keeps
        every source row and attaches the first matching range's label; rows
        matching no range fall back to the Default label. A row_number key
        preserves input row order through the join and is projected away.

        "First match wins" is a window function in a subquery filtered by
        ``WHERE rn = 1`` rather than a ``QUALIFY`` clause: ``QUALIFY`` is a
        DuckDB convenience with no equivalent in most engines, and the subquery
        form runs everywhere. The LEFT JOIN is deliberate - a value matching no
        range must still emit its row carrying the Default label.
        """
        col = quote_ident(source_name)
        ranges_values = self._ranges_values()
        default = self._default_expr()
        row_id = "__range_rowid"
        projection = ", ".join(quote_ident(c) for c in out_columns)

        return (
            f"WITH ranges(ord, lo, hi, label) AS (VALUES {ranges_values}), "
            f"src AS (SELECT *, row_number() OVER () AS {row_id} FROM {alias}), "
            f"matched AS ("
            f"SELECT {row_id}, {quote_ident(new_name)} FROM ("
            f"SELECT s.{row_id} AS {row_id}, r.label AS {quote_ident(new_name)}, "
            f"row_number() OVER (PARTITION BY s.{row_id} ORDER BY r.ord) AS rn "
            f"FROM src s LEFT JOIN ranges r "
            f"ON (r.lo IS NULL OR s.{col} >= r.lo) "
            f"AND (r.hi IS NULL OR s.{col} <= r.hi)"
            f") WHERE rn = 1"
            f") "
            f"SELECT {projection}, "
            f"COALESCE(m.{quote_ident(new_name)}, {default}) AS {quote_ident(new_name)} "
            f"FROM src s JOIN matched m ON s.{row_id} = m.{row_id}"
        )

    def _ranges_values(self) -> str:
        """Render the ``ranges`` array as the body of a ``VALUES`` clause."""
        parts: list[str] = []
        for ord, row in enumerate(self._ranges()):
            lo = self._num_bound(row, "lo")
            hi = self._num_bound(row, "hi")
            label = row.get("label")
            if _blank(label):
                raise SchemaError(
                    f"Range #{ord + 1} has no 'label'",
                    field="ranges",
                    hint="Every range needs a label to store for matching rows.",
                )
            parts.append(f"({ord}, {lo}, {hi}, {sql_lit(str(label))})")
        return ", ".join(parts)

    @staticmethod
    def _num_bound(row: dict[str, Any], key: str) -> str:
        """A bound as a SQL numeric literal, or ``NULL`` when blank."""
        value = row.get(key)
        if _blank(value):
            return "NULL"
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise SchemaError(
                f"Range bound {key!r} must be a number, got {value!r}",
                field="ranges",
                hint=f"Use a number for {key!r}, or leave it blank for open-ended.",
            )
        return str(value)
