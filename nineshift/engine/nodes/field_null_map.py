"""``field.null_map`` - reconcile null / empty / missing across a table.

The same "no value here" idea is spelled three different ways depending on where
the data came from: a CSV reader may turn ``NA`` into NULL, a database may give
you an empty string, and a format that omits trailing fields may not have the
column at all. This node makes that representation consistent, which is what you
need before a join, a comparison, or a write to a format with different rules.

Three *sources* can be matched (a row is mapped when its value is any of these):

* **null** - the value is NULL;
* **empty** - the value is an empty string (only meaningful for text columns);
* **missing** - the column is not present on the table at all.

And four *targets* can be applied to a match:

* **null** - set the value to NULL;
* **empty** - set the value to an empty string (text columns only);
* **missing** - drop the column entirely;
* **value** - set the value to a literal.

Two more ways to match, both optional and both from the reference parameter
model: an exact **string** to compare against, and a **regex** the value must
contain (case-sensitive).

Design notes that the reference makes explicit and that are easy to get wrong:

* **"missing" is per-column, not per-row.** A column is either present on the
  table or it is not, so mapping *to* missing drops the column for every row.
  Mapping *from* missing therefore only fires for columns you name that are not
  there - and a row cannot "be missing" a column another row has.
* **Empty-string tests are text-only.** Comparing a numeric column to ``''``
  raises a conversion error in DuckDB rather than returning false, so the node
  refuses to apply an empty test or an empty target to a non-text column, with a
  hint, instead of emitting SQL that fails at run time.
* **The column list is required.** There is deliberately no "all columns" mode:
  "all" cannot include missing columns (they are not enumerable), and silently
  skipping them is exactly the trap the reference warns about.

Everything is validated at construction (JSON Schema) and again in
``infer_schema``, so a bad rule fails before the graph runs.
"""

from __future__ import annotations

import logging
from typing import Any

from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.nodes._sql import quote_ident, sql_lit
from nineshift.engine.nodes._transform import TransformNode
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError

__all__ = ["FieldNullMap"]

logger = logging.getLogger(__name__)

#: Sources: what a value is tested against.
_SOURCES = ("null", "empty", "missing", "string", "regex")

#: Targets: what a matching value becomes.
_TARGETS = ("null", "empty", "missing", "value")

#: Types for which an empty-string test or target is meaningful.
_TEXT_TYPES = {FieldType.VARCHAR}


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


class FieldNullMap(TransformNode):
    type_id = "field.null_map"
    display_name = "Map Nulls"
    category = "transform"
    description = (
        "Convert between null, empty, and missing values in selected columns."
    )

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "fields": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "description": "The columns to process. Required: there is no "
                    "'all columns' mode, because missing columns cannot be "
                    "enumerated.",
                },
                "if_is": {
                    "type": "array",
                    "items": {"type": "string", "enum": list(_SOURCES)},
                    "description": "Match a value that is any of these. 'missing' "
                    "only fires for a named column that is not on the table.",
                },
                "if_string": {
                    "type": ["string", "null"],
                    "description": "Also match this exact string value.",
                },
                "if_regex": {
                    "type": ["string", "null"],
                    "description": "Also match a value containing this regex "
                    "(case-sensitive).",
                },
                "map_to": {
                    "type": "string",
                    "enum": list(_TARGETS),
                    "description": "What a matching value becomes.",
                },
                "new_value": {
                    "type": ["string", "number", "boolean", "null"],
                    "description": "The literal used when map_to is 'value'.",
                },
            },
            "required": ["fields", "if_is", "map_to"],
            "additionalProperties": False,
        }

    # -- param readers ----------------------------------------------------
    def _fields(self) -> list[str]:
        raw = self.params.get("fields")
        if not isinstance(raw, list) or not raw:
            raise SchemaError(
                f"{self.display_name} needs at least one column in 'fields'",
                field="fields",
                hint='Name the columns to process, e.g. ["NOTES", "CITY"].',
            )
        names: list[str] = []
        for item in raw:
            if _blank(item):
                raise SchemaError(
                    f"{self.display_name} has a blank column name in 'fields'",
                    field="fields",
                    hint="Every entry in 'fields' must be a column name.",
                )
            names.append(str(item))
        return names

    def _sources(self) -> list[str]:
        return [str(s) for s in (self.params.get("if_is") or [])]

    def _target(self) -> str:
        return str(self.params.get("map_to"))

    def _if_string(self) -> str | None:
        value = self.params.get("if_string")
        return None if value is None else str(value)

    def _if_regex(self) -> str | None:
        value = self.params.get("if_regex")
        return None if value is None else str(value)

    def _new_value(self) -> str:
        value = self.params.get("new_value")
        if value is None:
            raise SchemaError(
                f"{self.display_name} needs a 'new_value' when map_to is 'value'",
                field="new_value",
                hint="Supply the literal to set, or choose a different map_to.",
            )
        return sql_lit(str(value))

    # -- validation -------------------------------------------------------
    def _resolve(self, schema: Schema, name: str) -> FieldDef | None:
        """The field, or ``None`` when it is legitimately absent (missing)."""
        return schema.get_field(name)

    def _require_text(self, field: FieldDef, what: str) -> None:
        if field.type not in _TEXT_TYPES:
            raise SchemaError(
                f"{self.display_name} cannot {what} column {field.name!r}: it is "
                f"{field.type.value}, not text",
                field="fields",
                hint="An empty string only exists on a text column. Cast it first, "
                "or drop the 'empty' rule.",
            )

    def _validate_rules(self, schema: Schema) -> None:
        sources = self._sources()
        target = self._target()
        if not sources and self._if_string() is None and self._if_regex() is None:
            raise SchemaError(
                f"{self.display_name} has no rule to match on",
                field="if_is",
                hint="Pick at least one of null / empty / missing, or set "
                "'if_string' or 'if_regex'.",
            )
        if target == "value":
            self._new_value()  # presence check

        for name in self._fields():
            field = self._resolve(schema, name)
            if field is None:
                # Absent column: only 'missing' can match it, and only 'missing'
                # or 'value' can be a target that makes sense.
                if "missing" not in sources and self._if_string() is None:
                    continue  # nothing to do for this column; not an error
                continue
            if "empty" in sources:
                self._require_text(field, "test for an empty string in")
            if target == "empty":
                self._require_text(field, "set to an empty string")

    # -- schema -----------------------------------------------------------
    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)
        self._validate_rules(in_schema)
        target = self._target()

        present: list[FieldDef] = []
        dropped: list[str] = []
        for name in self._fields():
            field = self._resolve(in_schema, name)
            if field is None:
                continue  # already missing; nothing to add or drop
            if target == "missing":
                dropped.append(field.name)
                continue
            if target == "null":
                present.append(
                    FieldDef(
                        name=field.name,
                        type=field.type,
                        nullable=True,
                        null_semantics=field.null_semantics,
                        crs=field.crs,
                        metadata=field.metadata,
                    )
                )
            else:  # empty or value: type is unchanged
                present.append(field)

        dropped_lower = {n.lower() for n in dropped}
        kept = [f for f in in_schema.fields if f.name.lower() not in dropped_lower]
        replaced = {f.name.lower(): f for f in present}
        out_fields = tuple(replaced.get(f.name.lower(), f) for f in kept)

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
        self._validate_rules(src.schema)

        target = self._target()
        sources = set(self._sources())
        if_string = self._if_string()
        if_regex = self._if_regex()

        with registered({"in": src}) as aliases:
            alias = aliases["in"]
            rel = src.sql(
                self._sql(
                    src,
                    alias,
                    target,
                    sources,
                    if_string,
                    if_regex,
                )
            )

        return {"out": self._table(src, rel, schema=out_schema)}

    def _sql(
        self,
        src: FeatureTable,
        alias: str,
        target: str,
        sources: set[str],
        if_string: str | None,
        if_regex: str | None,
    ) -> str:
        """Build the projection.

        Each named column that exists becomes either a DROP (target 'missing')
        or a CASE expression; columns that do not exist are simply not
        projected, which is what "map to missing" means for them.
        """
        keep: list[str] = []
        drop: list[str] = []
        assignments: dict[str, str] = {}

        for name in self._fields():
            field = src.schema.get_field(name)
            if field is None:
                continue
            if target == "missing":
                drop.append(field.name)
                continue
            assignments[field.name] = self._case_for(field, target, sources, if_string, if_regex)
            keep.append(field.name)

        # Start from every column, drop the ones mapped to missing, then replace
        # the rest. The backend renders each shape.
        base = src.engine.select_excluding(alias, src.schema.field_names(), drop)
        if not assignments:
            return base
        # select_replacing takes an alias; the excluding projection has none, so
        # wrap it and project from the subquery.
        inner = f"({base}) AS __nullmap"
        return src.engine.select_replacing(inner, src.schema.field_names(), assignments)

    def _case_for(
        self,
        field: FieldDef,
        target: str,
        sources: set[str],
        if_string: str | None,
        if_regex: str | None,
    ) -> str:
        """The CASE expression replacing one column's values."""
        col = quote_ident(field.name)
        tests: list[str] = []

        if "null" in sources:
            tests.append(f"{col} IS NULL")
        if "empty" in sources:
            tests.append(f"{col} = ''")
        if if_string is not None:
            tests.append(f"{col} = {sql_lit(if_string)}")
        if if_regex is not None:
            # regexp_matches is the predicate form; 'contains' is the default.
            tests.append(f"regexp_matches({col}, {sql_lit(if_regex)})")

        if not tests:
            # No source can match this column (e.g. only 'missing' was given and
            # the column exists): leave it untouched.
            return col

        result = self._target_expr(field, target)
        condition = " OR ".join(tests)
        return f"CASE WHEN {condition} THEN {result} ELSE {col} END"

    def _target_expr(self, field: FieldDef, target: str) -> str:
        if target == "null":
            return "NULL"
        if target == "empty":
            return "''"
        # target == 'value'
        return self._new_value()
