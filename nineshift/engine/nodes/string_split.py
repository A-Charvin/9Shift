"""``string.split`` / ``string.concat`` - the two string nodes that change shape.

The rest of the string family edits one column in place
(:mod:`nineshift.engine.nodes.string_transform`). These two do not:

``string.split``
    One row in, several rows out. A list column ("a,b,c"), or a fixed-width
    field ("0071234"), becomes one row per part.

    DuckDB's ``unnest`` would do this in a line, but it silently drops a row
    whose value is NULL - ``string_split(NULL, ',')`` is NULL, and unnesting a
    NULL yields zero rows. That is a 10% row loss nobody asked for, so the node
    assigns every input row a **global** sequence number first and splits only
    the non-null ones: a NULL row survives as one row with a NULL part. A
    per-row ``row_number() OVER (PARTITION BY ...)`` would repeat the same number
    across the parts it creates, so the counter is global by construction.

``string.concat``
    Many rows in (columns, constants), one text column out. ``concat`` skips
    NULLs, so a row with a blank middle simply joins its neighbours.

Both preserve the row count and the port's geometry: a split replicates the
geometry (every part carries its row's geometry), and concat is a pure value
change.
"""

from __future__ import annotations

import logging
from typing import Any

from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.nodes._sql import quote_ident, sql_lit
from nineshift.engine.nodes._transform import TransformNode
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError

__all__ = ["StringConcat", "StringSplit"]

logger = logging.getLogger(__name__)


class StringSplit(TransformNode):
    type_id = "string.split"
    display_name = "Split Text"
    category = "transform"
    description = (
        "Split a text column into several rows, by delimiter or by fixed width."
    )

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "field": {
                    "type": "string",
                    "description": "Text column to split.",
                },
                "mode": {
                    "type": "string",
                    "enum": ["delimiter", "widths"],
                    "description": "'delimiter' splits on a character (default ','); "
                    "'widths' slices the value into fixed character counts.",
                },
                "delimiter": {
                    "type": "string",
                    "default": ",",
                    "description": "Separator between parts ('delimiter' mode).",
                },
                "widths": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": "Character counts for each part ('widths' mode), "
                    "e.g. [3, 4] splits '0071234' into '007' and '1234'.",
                },
                "names": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Names for the output columns. In 'delimiter' "
                    "mode this is a single name (default '<field>_part'); in "
                    "'widths' mode one name per width.",
                },
                "drop_source": {
                    "type": "boolean",
                    "default": True,
                    "description": "Drop the column being split. Off keeps it "
                    "alongside the parts.",
                },
            },
            "required": ["field"],
            "additionalProperties": False,
        }

    # -- param readers ----------------------------------------------------
    def _field_param(self) -> str:
        name = self.params.get("field")
        if name is None or not str(name).strip():
            raise SchemaError(
                "Split Text needs a 'field'",
                field="field",
                hint="Name the text column to split.",
            )
        return str(name)

    def _mode(self) -> str:
        mode = str(self.params.get("mode", "delimiter"))
        if mode not in ("delimiter", "widths"):
            raise SchemaError(
                f"Unknown mode {mode!r}",
                field="mode",
                hint="Use 'delimiter' or 'widths'.",
            )
        return mode

    def _delimiter(self) -> str:
        # ``None`` means "not given", which defaults to ','; only an explicitly
        # empty string is an error (a separator that separates nothing).
        if "delimiter" not in self.params:
            return ","
        text = str(self.params.get("delimiter"))
        if text == "":
            raise SchemaError(
                "The delimiter cannot be empty",
                field="delimiter",
                hint="Give the character that separates parts, e.g. ',' or '|'.",
            )
        return text

    def _widths(self) -> list[int]:
        raw = self.params.get("widths")
        if not raw:
            raise SchemaError(
                "Split Text needs 'widths' in 'widths' mode",
                field="widths",
                hint="List the character count of each part, e.g. [3, 4].",
            )
        widths: list[int] = []
        for item in raw:
            try:
                width = int(item)
            except (TypeError, ValueError) as exc:
                raise SchemaError(
                    f"'widths' must be whole numbers, got {item!r}",
                    field="widths",
                    hint="Give positive character counts, e.g. [3, 4].",
                ) from exc
            if width < 1:
                raise SchemaError(
                    f"'widths' must be positive, got {width}",
                    field="widths",
                    hint="A width of 0 or less would never advance through the value.",
                )
            widths.append(width)
        return widths

    def _names(self, field: str) -> list[str]:
        """Output column names: explicit, or derived from the field and mode."""
        raw = self.params.get("names")
        given = [str(n) for n in raw] if raw else []

        if self._mode() == "delimiter":
            name = given[0] if given else f"{field}_part"
            if name.strip() == "":
                raise SchemaError(
                    "The output column name cannot be empty",
                    field="names",
                    hint=f"Give a name, e.g. {field + '_part'!r}.",
                )
            return [name]

        count = len(self._widths())
        if not given:
            return [f"{field}_{i + 1}" for i in range(count)]
        if len(given) != count:
            raise SchemaError(
                f"'names' has {len(given)} entries but 'widths' has {count}",
                field="names",
                hint="Give one name per width, or leave 'names' out to number them.",
            )
        for name in given:
            if name.strip() == "":
                raise SchemaError(
                    "The output column names cannot be empty",
                    field="names",
                    hint="Give every part a name.",
                )
        return given

    # -- schema -----------------------------------------------------------
    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)

        source = in_schema.get_field(self._field_param())
        if source is None:
            from nineshift.engine.expr import suggest_field

            hint = None
            suggestion = suggest_field(self._field_param(), in_schema.field_names())
            if suggestion is not None:
                hint = f"Did you mean {suggestion.upper()}?"
            else:
                hint = "Available fields: " + ", ".join(in_schema.field_names())
            raise SchemaError(
                f"Column {self._field_param()!r} is not in the incoming table",
                field="field",
                hint=hint,
            )
        if source.type is FieldType.GEOMETRY:
            raise SchemaError(
                "Cannot split the geometry column",
                field="field",
                hint="Split an attribute column, not the geometry.",
            )
        # Validate the mode's parameters here, not only in run: a bad delimiter
        # or width list is a config error, so the inspector must show it.
        if self._mode() == "delimiter":
            self._delimiter()
        else:
            self._widths()

        names = self._names(source.name)
        for name in names:
            if name != source.name and in_schema.has_field(name):
                raise SchemaError(
                    f"Column {name!r} already exists",
                    field="names",
                    hint="Pick a different name, or drop the existing column first.",
                )

        drop_source = bool(self.params.get("drop_source", True))
        kept = tuple(f for f in in_schema.fields if f.name != source.name) if drop_source \
            else in_schema.fields
        # Every split part is text: a delimiter part is text, and a fixed-width
        # slice of text is text. Number-shaped parts are cast by the user, the
        # same way a CSV reader hands them over as text.
        new_fields = tuple(FieldDef(name, FieldType.VARCHAR) for name in names)
        out_schema = Schema(
            fields=(*kept, *new_fields),
            geometry_field=in_schema.geometry_field,
            crs=in_schema.crs,
            row_count=in_schema.row_count,
            provenance={**in_schema.provenance, "source": self.type_id},
        )
        return {"out": out_schema}

    # -- execution --------------------------------------------------------
    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        src = inputs["in"]
        out_schema = self.infer_schema({"in": src.schema})["out"]
        # Fanning a value into columns or rows needs UNNEST / string_split.
        src.engine.require("unnest")
        source = src.schema.get_field(self._field_param())
        assert source is not None  # infer_schema already checked
        names = self._names(source.name)

        keep_source = not bool(self.params.get("drop_source", True))
        others = [f.name for f in src.schema.fields if f.name != source.name]

        with registered({"in": src}) as aliases:
            alias = aliases["in"]

            if self._mode() == "widths":
                # Fixed widths: one row per input row already, no fan-out, so the
                # source can simply be replaced by the slices in one select.
                offset = 1
                exprs: list[str] = []
                for width, name in zip(self._widths(), names, strict=True):
                    exprs.append(
                        f"substr({quote_ident(source.name)}, {offset}, {width}) "
                        f"AS {quote_ident(name)}"
                    )
                    offset += width
                base_cols = [quote_ident(n) for n in others]
                if keep_source:
                    base_cols.append(quote_ident(source.name))
                rel = src.sql(
                    f"SELECT {', '.join(base_cols + exprs)} FROM {alias}"
                )
                return {"out": self._table(src, rel, schema=out_schema)}

            # Delimiter mode. ``unnest`` cannot be left to drop a NULL row, so
            # the split happens beside the row, not in front of it: each input
            # row is numbered, the *non-null* values are fanned out under the
            # same number, and the two are LEFT JOINed on that number. A NULL
            # row keeps exactly one row, with a NULL part.
            row_id = "_nineshift_split_rn"
            base_cols = [quote_ident(n) for n in others]
            if keep_source:
                base_cols.append(quote_ident(source.name))
            parts_sql = (
                f"SELECT {row_id}, unnest(string_split({quote_ident(source.name)}, "
                f"{sql_lit(self._delimiter())})) AS {quote_ident(names[0])} "
                f"FROM (SELECT *, row_number() OVER () AS {row_id} FROM {alias}) "
                f"WHERE {quote_ident(source.name)} IS NOT NULL"
            )
            # The base columns come first, then the split part; when nothing else
            # survives (a one-column table with the source dropped) there is no
            # base, and the select is just the part.
            select_cols = [*base_cols, f"p.{quote_ident(names[0])}"]
            rel = src.sql(
                f"SELECT {', '.join(select_cols)} "
                f"FROM (SELECT *, row_number() OVER () AS {row_id} FROM {alias}) b "
                f"LEFT JOIN ({parts_sql}) p ON b.{row_id} = p.{row_id}"
            )

        return {"out": self._table(src, rel, schema=out_schema)}


class StringConcat(TransformNode):
    type_id = "string.concat"
    display_name = "Join Text"
    category = "transform"
    description = (
        "Join several columns, or columns and constants, into one text column."
    )

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "fields": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Columns to join, in order. An entry that is "
                    "not a column name is used as a literal string.",
                },
                "separator": {
                    "type": "string",
                    "description": "Text placed between each part. Default is "
                    "nothing (parts are glued together).",
                },
                "name": {
                    "type": "string",
                    "description": "Name for the new column.",
                },
                "target": {
                    "type": "string",
                    "enum": ["new", "in_place"],
                    "default": "new",
                    "description": "'new' adds 'name' and leaves the originals; "
                    "'in_place' overwrites the first field listed.",
                },
            },
            "required": ["fields", "name"],
            "additionalProperties": False,
        }

    def _fields(self) -> list[str]:
        raw = self.params.get("fields")
        if not raw:
            raise SchemaError(
                "Join Text needs 'fields'",
                field="fields",
                hint="List the columns to join, e.g. [\"HOUSE_NUM\", \"STREET_NAME\"].",
            )
        return [str(f) for f in raw]

    def _name(self) -> str:
        name = self.params.get("name")
        if name is None or not str(name).strip():
            raise SchemaError(
                "Join Text needs a 'name' for the new column",
                field="name",
                hint='Give it a name, e.g. "FULL_ADDRESS".',
            )
        return str(name)

    def _separator(self) -> str:
        return str(self.params.get("separator", ""))

    def _target(self) -> str:
        target = str(self.params.get("target", "new"))
        if target not in ("new", "in_place"):
            raise SchemaError(
                f"Unknown target {target!r}",
                field="target",
                hint="Use 'new' to add a column, or 'in_place' to overwrite the first.",
            )
        return target

    def _partition(self, in_schema: Schema) -> None:
        """Validate ``fields``: at least one real column, and a usable target.

        An entry that names no column is a literal string. That is how a constant
        is expressed - but it means a typo ("STREET_NAME" spelled wrong) becomes
        a silent literal instead of an error, so an entry that is *mostly* a
        column name is refused: the engine would rather ask than guess.
        """
        columns = [e for e in self._fields() if in_schema.has_field(e)]
        if not columns:
            raise SchemaError(
                "None of 'fields' names a column",
                field="fields",
                hint="List at least one existing column. Available fields: "
                + ", ".join(in_schema.field_names()),
            )
        for entry in self._fields():
            if in_schema.has_field(entry):
                continue
            from nineshift.engine.expr import suggest_field

            suggestion = suggest_field(entry, in_schema.field_names())
            if suggestion is not None:
                raise SchemaError(
                    f"{entry!r} is not a column - did you mean {suggestion.upper()}?",
                    field="fields",
                    hint="A typo in 'fields' would be joined as literal text, "
                    "not as the column's values.",
                )
        if self._target() == "in_place" and not in_schema.has_field(self._fields()[0]):
            raise SchemaError(
                f"Cannot join in place onto {self._fields()[0]!r}: it is not a column",
                field="fields",
                hint="The first entry must be the column to overwrite.",
            )

    # -- schema -----------------------------------------------------------
    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)
        self._partition(in_schema)

        if self._target() == "in_place":
            first = in_schema.get_field(self._fields()[0])
            assert first is not None  # _partition checked
            fields = tuple(
                FieldDef(f.name, FieldType.VARCHAR) if f.name == first.name else f
                for f in in_schema.fields
            )
            geom = in_schema.geometry_field
            return {
                "out": Schema(
                    fields=fields,
                    geometry_field=geom,
                    crs=in_schema.crs,
                    row_count=in_schema.row_count,
                    provenance={**in_schema.provenance, "source": self.type_id},
                )
            }

        name = self._name()
        if in_schema.has_field(name):
            raise SchemaError(
                f"Column {name!r} already exists",
                field="name",
                hint="Pick a different name, or use 'in_place' to overwrite.",
            )
        fields = (*in_schema.fields, FieldDef(name, FieldType.VARCHAR))
        geom = in_schema.geometry_field
        return {
            "out": Schema(
                fields=fields,
                geometry_field=geom,
                crs=in_schema.crs,
                row_count=in_schema.row_count,
                provenance={**in_schema.provenance, "source": self.type_id},
            )
        }

    # -- execution --------------------------------------------------------
    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        src = inputs["in"]
        out_schema = self.infer_schema({"in": src.schema})["out"]
        entries = self._entry_sql(src.schema)
        separator = self._separator()

        # concat skips NULLs, so a row with a blank middle simply joins its
        # neighbours; concat_ws is the same with a separator between each part.
        if separator:
            joined = f"concat_ws({sql_lit(separator)}, {', '.join(entries)})"
        else:
            joined = f"concat({', '.join(entries)})"

        with registered({"in": src}) as aliases:
            alias = aliases["in"]
            if self._target() == "in_place":
                first = src.schema.get_field(self._fields()[0])
                assert first is not None  # _partition checked
                rel = src.sql(
                    f"SELECT * REPLACE ({joined} AS {quote_ident(first.name)}) FROM {alias}"
                )
            else:
                rel = src.sql(
                    f"SELECT *, {joined} AS {quote_ident(self._name())} FROM {alias}"
                )

        return {"out": self._table(src, rel, schema=out_schema)}

    def _entry_sql(self, schema: Schema) -> list[str]:
        """One SQL fragment per ``fields`` entry, in the order given.

        A column entry is cast to text (so a number joins without a binder
        error); anything else is a literal string.
        """
        entries: list[str] = []
        for entry in self._fields():
            found = schema.get_field(entry)
            if found is not None:
                entries.append(f"CAST({quote_ident(found.name)} AS VARCHAR)")
            else:
                entries.append(sql_lit(entry))
        return entries
