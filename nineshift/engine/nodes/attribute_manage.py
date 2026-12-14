"""``attribute.manage`` - the consolidated attribute node (engine-spec §14).

One table of rows replaces the single-purpose attribute nodes. Each row names an
input column, an output column, an optional value and an optional type; the
**Action is a label inferred from what the row does**, never the execution plan:

* input blank, output blank - the row does nothing;
* output blank, input set - the column is **removed**;
* input blank, output set - a **new** column is created from the value;
* input and output differ - the column is **renamed**, then valued;
* input and output match - the value is **set in place**.

``Set Default Value`` is the one Action the user must choose, because it differs
from ``Set Value`` only in what it does when the column is absent: it creates the
column instead of failing. **Type is applied even when the Action reads Do
Nothing** - every row tags the schema; only value enforcement is
Action-dependent.

Rows are **semantic and ordered**: the fold is applied top to bottom, so a later
row sees the columns an earlier row created or renamed. Values use the shared
value model (:mod:`nineshift.engine.expr`) and compile through
:mod:`nineshift.engine.conditions`, so ``@Fn()``, ``$(Param)`` and
``feature[-1].Attr`` all work here and a typo is caught before the run.
"""

from __future__ import annotations

import re
from typing import Any

from nineshift.engine.adjacency import (
    AdjacencyWindow,
    PerformanceLevel,
    UnresolvedPolicy,
    adjacency_from_params,
    value_adjacent_references,
)
from nineshift.engine.conditions import compile_value, rewrite_adjacent_expression
from nineshift.engine.expr import (
    AttributeValue,
    ConstantValue,
    ExpressionValue,
    FunctionValue,
    NoActionValue,
    Value,
    parse_value,
    suggest_field,
    validate_expression,
)
from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.nodes._sql import quote_ident
from nineshift.engine.nodes._transform import TransformNode
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError
from nineshift.engine.table_param import AttributeAction, infer_action

__all__ = ["AttributeManage"]

#: The shape of one row of the table parameter.
_ROW_COLUMNS = ("input", "output", "value", "type", "action")

#: A constant's text, read as a number when the row declares no type.
_INTEGER = re.compile(r"[+-]?\d+")
_DOUBLE = re.compile(r"[+-]?(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?")

#: A function's declared return type, as a field type.
_RETURN_TYPES: dict[str, FieldType] = {
    "number": FieldType.DOUBLE,
    "integer": FieldType.BIGINT,
    "string": FieldType.VARCHAR,
    "boolean": FieldType.BOOLEAN,
}


class _Row:
    """One parsed row of the table parameter."""

    __slots__ = ("input", "output", "value", "type", "action")

    def __init__(
        self,
        input: str,
        output: str,
        value: Value | None,
        type: FieldType | None,
        action: AttributeAction | None,
    ) -> None:
        self.input = input
        self.output = output
        self.value = value
        self.type = type
        self.action = action

    @property
    def label(self) -> AttributeAction:
        """The inferred Action label (never the plan)."""
        return infer_action(
            self.input or None, self.output or None, self.value, explicit=self.action
        )


class AttributeManage(TransformNode):
    type_id = "attribute.manage"
    display_name = "Manage Attributes"
    category = "transform"
    description = (
        "Set, rename, remove, or default attribute values from one ordered table. "
        "Enabling adjacent features reads rows in an explicit order, so the node "
        "becomes a windowed transform rather than a per-row map."
    )

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "rows": {
                    "type": "array",
                    "x-widget": "rows",
                    "description": "The edits, applied top to bottom. Each row is "
                    "one attribute change; the Action column is inferred from "
                    "what the row does.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "input": {
                                "type": "string",
                                "x-widget": "field",
                                "description": "Existing column to act on. Leave "
                                "blank to create a column.",
                            },
                            "output": {
                                "type": "string",
                                "description": "Column name after the edit. Leave "
                                "blank to remove the input column.",
                            },
                            "value": {
                                "description": "New value: a constant, an "
                                "expression, or another column.",
                            },
                            "type": {
                                "type": "string",
                                "enum": [t.value for t in FieldType],
                                "description": "Logical type applied to the "
                                "column, even when the Action is Do Nothing.",
                            },
                            "action": {
                                "type": "string",
                                "enum": [a.value for a in AttributeAction],
                                "description": "Label only. 'set_default_value' "
                                "is the one Action that must be chosen: it "
                                "creates the column when it is absent.",
                            },
                        },
                        "additionalProperties": False,
                    },
                },
                "null_on_error": {
                    "type": "boolean",
                    "default": False,
                    "description": "Return null plus a warning for numeric edge "
                    "cases instead of the reference's infinity / NaN.",
                },
                "adjacent": {
                    "type": "object",
                    "x-widget": "nested",
                    "description": "Look at rows relative to the one being edited. "
                    "Enabling this changes the node's processing behaviour from "
                    "a per-row map to an ordered window.",
                    "properties": {
                        "enabled": {
                            "type": "boolean",
                            "default": False,
                            "description": "Allow feature[-n].Attr and "
                            "feature[+n].Attr references in values.",
                        },
                        "prior": {
                            "type": "integer",
                            "minimum": 0,
                            "maximum": 100,
                            "default": 0,
                            "description": "How many preceding features may be read.",
                        },
                        "subsequent": {
                            "type": "integer",
                            "minimum": 0,
                            "maximum": 100,
                            "default": 0,
                            "description": "How many following features may be read.",
                        },
                        "performance": {
                            "type": "string",
                            "enum": [p.value for p in PerformanceLevel],
                            "default": PerformanceLevel.BALANCED.value,
                            "description": "How eagerly the window may be "
                            "materialised. Never changes the result.",
                        },
                        "order_by": {
                            "type": "string",
                            "x-widget": "field",
                            "description": "The column that establishes row order. "
                            "Required when adjacent references are used.",
                        },
                        "order_direction": {
                            "type": "string",
                            "enum": ["asc", "desc"],
                            "default": "asc",
                            "description": "Read the window in ascending or "
                            "descending order of the order column.",
                        },
                        "unresolved_policy": {
                            "type": "string",
                            "enum": [p.value for p in UnresolvedPolicy],
                            "default": UnresolvedPolicy.NO_SUBSTITUTION.value,
                            "description": "What an unresolved adjacent reference "
                            "becomes.",
                        },
                        "default_value": {
                            "description": "The value used by the default-value "
                            "and closest-adjacent policies.",
                        },
                    },
                    "required": ["enabled"],
                    "additionalProperties": False,
                },
            },
            "required": ["rows"],
            "additionalProperties": False,
        }

    # -- param readers ----------------------------------------------------
    def _rows(self) -> tuple[_Row, ...]:
        raw = self.params.get("rows")
        if not isinstance(raw, list):
            raise SchemaError(
                f"{self.display_name} needs a 'rows' table",
                field="rows",
                hint="Add at least one row describing the change to make.",
            )
        rows: list[_Row] = []
        for index, item in enumerate(raw):
            if not isinstance(item, dict):
                raise SchemaError(
                    f"Row {index + 1} is not a table row",
                    field="rows",
                    hint="Each row needs 'input', 'output', 'value' and 'type'.",
                )
            rows.append(self._row(item, index))
        return tuple(rows)

    def _row(self, item: dict[str, Any], index: int) -> _Row:
        where = f" in row {index + 1}"
        input_name = _text(item.get("input"))
        output_name = _text(item.get("output"))
        raw_type = _text(item.get("type"))
        raw_action = _text(item.get("action"))

        field_type: FieldType | None = None
        if raw_type:
            try:
                field_type = FieldType(raw_type)
            except ValueError as exc:
                raise SchemaError(
                    f"Unknown field type {raw_type!r}{where}",
                    field="type",
                    hint=f"Use one of: {', '.join(t.value for t in FieldType)}.",
                ) from exc

        action: AttributeAction | None = None
        if raw_action:
            try:
                action = AttributeAction(raw_action)
            except ValueError as exc:
                raise SchemaError(
                    f"Unknown action {raw_action!r}{where}",
                    field="action",
                    hint=f"Use one of: {', '.join(a.value for a in AttributeAction)}.",
                ) from exc

        return _Row(
            input=input_name,
            output=output_name,
            value=_value(item, index),
            type=field_type,
            action=action,
        )

    def _null_on_error(self) -> bool:
        return bool(self.params.get("null_on_error", False))

    def _validate_adjacency(
        self, rows: tuple[_Row, ...], schema: Schema
    ) -> AdjacencyWindow:
        """Parse the window and prove every adjacent reference is legal.

        This runs in ``infer_schema`` and again at the start of ``run``, so a
        bad window is a configuration error with a hint - never a run that
        silently reads the wrong row.
        """
        window = adjacency_from_params(self.params.get("adjacent"))
        references = [
            reference
            for row in rows
            for reference in value_adjacent_references(row.value)
        ]
        if references:
            if not window.enabled:
                raise SchemaError(
                    "A value uses feature[-n] or feature[+n] but adjacent "
                    "features are off",
                    field="adjacent.enabled",
                    hint="Turn on adjacent features, or replace the reference "
                    "with a current-row attribute.",
                )
            window.require_order()
            for reference in references:
                window.check_reference(reference.offset, schema.field_names())
            self._reject_self_reference(rows)
        if window.enabled and window.order_by is not None:
            if schema.get_field(window.order_by) is None:
                suggestion = suggest_field(window.order_by, schema.field_names())
                hint = (
                    f"Did you mean {suggestion.upper()}?"
                    if suggestion is not None
                    else "Available fields: " + ", ".join(schema.field_names())
                )
                raise SchemaError(
                    f"Order column {window.order_by!r} is not in the incoming table",
                    field="adjacent.order_by",
                    hint=hint,
                )
        return window

    def _reject_self_reference(self, rows: tuple[_Row, ...]) -> None:
        """Refuse a row that reads its own target through an adjacent feature.

        Each table row is applied to the whole column in one pass, so that
        value would be the pre-edit neighbour. Computing the fixed point is a
        different engine job; failing here is better than a silently wrong
        cumulative value.
        """
        for index, row in enumerate(rows):
            target = (row.output or row.input).lower()
            if not target:
                continue
            for reference in value_adjacent_references(row.value):
                if reference.offset != 0 and reference.name.lower() == target:
                    raise SchemaError(
                        f"Row {index + 1} reads {target!r} from an adjacent "
                        "feature while assigning it",
                        field="value",
                        hint="Read a different column for an adjacent value. "
                        "A row cannot compute its own running edit in one pass.",
                    )


    # -- schema -----------------------------------------------------------
    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)
        rows = self._rows()
        if not rows:
            raise SchemaError(
                f"{self.display_name} has no rows to apply",
                field="rows",
                hint="Add a row, or remove the node from the graph.",
            )
        window = self._validate_adjacency(rows, in_schema)

        fields = list(in_schema.fields)
        for index, row in enumerate(rows):
            self._check_expression(row, fields, index, in_schema, window)
            fields = self._apply(fields, row, index, in_schema)

        if not fields:
            raise SchemaError(
                "Every column would be removed: the table would have no fields left",
                field="rows",
                hint="Leave at least one column.",
            )
        return {"out": self._rebuild(in_schema, tuple(fields))}

    def _check_expression(
        self,
        row: _Row,
        fields: list[FieldDef],
        index: int,
        in_schema: Schema,
        window: AdjacencyWindow,
    ) -> None:
        """Validate a raw-SQL expression value against the row's schema.

        Mirrors the compile-time check in ``compile_value`` so a typo is a
        red/green error in the inspector, not a run-time surprise. Values
        referencing ``$(Param)`` are skipped: parameters bind at run time,
        so they cannot be judged here.
        """
        value = row.value
        if not isinstance(value, ExpressionValue) or "$(" in value.source:
            return
        fold_schema = self._rebuild(in_schema, tuple(fields))
        source = rewrite_adjacent_expression(value.source, fold_schema, window)
        try:
            validate_expression(source, fold_schema)
        except SchemaError as exc:
            raise SchemaError(
                f"{exc.message} in row {index + 1}",
                field=exc.field or "value",
                hint=exc.hint,
            ) from exc

    def _apply(
        self,
        fields: list[FieldDef],
        row: _Row,
        index: int,
        in_schema: Schema,
    ) -> list[FieldDef]:
        """One fold step: the field list after this row."""
        where = f" in row {index + 1}"
        label = row.label

        if not row.input and not row.output:
            return fields  # Do Nothing

        source = self._find(fields, row.input) if row.input else None
        if row.input and source is None:
            # Set Default Value is the one Action that tolerates an absent column.
            if label is AttributeAction.SET_DEFAULT_VALUE:
                return self._create(fields, row, index, in_schema)
            raise SchemaError(
                f"Column {row.input!r}{where} is not in the table",
                field="input",
                hint=_hint(row.input, fields),
            )

        if not row.output:
            return self._remove(fields, source, row, in_schema)

        target_name = row.output
        if source is not None and target_name.lower() == source.name.lower():
            return self._replace(fields, source, row.value, row, where)

        # A rename may only land on a name it is itself vacating.
        taken = self._find(fields, target_name)
        if taken is not None and (source is None or taken.name != source.name):
            raise SchemaError(
                f"Cannot rename {source.name if source else row.input!r} to "
                f"{target_name!r}{where}: that name is already used",
                field="output",
                hint="Rename or remove that column first, or pick another name.",
            )

        if source is None:
            return self._create(fields, row, index, in_schema)
        return self._replace(
            fields, source, row.value, row, where
        )

    def _create(
        self, fields: list[FieldDef], row: _Row, index: int, schema: Schema
    ) -> list[FieldDef]:
        name = row.output or row.input
        if self._find(fields, name) is not None:
            raise SchemaError(
                f"Column {name!r} already exists",
                field="output",
                hint="Use a row that names it as the input to change it.",
            )
        field_type = row.type or self._value_type(row.value, schema)
        return [*fields, FieldDef(name=name, type=field_type)]

    def _remove(
        self,
        fields: list[FieldDef],
        source: FieldDef | None,
        row: _Row,
        in_schema: Schema,
    ) -> list[FieldDef]:
        assert source is not None  # _apply only calls this with a resolved source
        if in_schema.geometry_field is not None and source.name == in_schema.geometry_field:
            raise SchemaError(
                f"Cannot remove the geometry column {source.name!r}",
                field="output",
                hint="Leave the geometry column alone, or drop it in a node that "
                "is meant to change the shape.",
            )
        return [f for f in fields if f.name != source.name]

    def _replace(
        self,
        fields: list[FieldDef],
        source: FieldDef,
        value: Value | None,
        row: _Row,
        where: str,
    ) -> list[FieldDef]:
        target_type = row.type or source.type
        if source.type is FieldType.GEOMETRY and target_type is not FieldType.GEOMETRY:
            raise SchemaError(
                f"Cannot retype the geometry column {source.name!r}{where}",
                field="type",
                hint="Manage an attribute column, or leave the geometry column alone.",
            )
        if value is not None and isinstance(value, NoActionValue):
            raise SchemaError(
                f"No Action cannot be used where a value is required{where}",
                field="value",
                hint="Clear the value, or choose a constant, null, or expression.",
            )
        renamed = FieldDef(
            name=row.output or source.name,
            type=target_type,
            nullable=source.nullable,
            null_semantics=source.null_semantics,
            crs=source.crs,
            metadata=dict(source.metadata),
        )
        out: list[FieldDef] = []
        for f in fields:
            if f.name == source.name:
                out.append(renamed)
            else:
                out.append(f)
        return out

    def _value_type(self, value: Value | None, schema: Schema | None = None) -> FieldType:
        """The type a value implies when the row does not declare one.

        A constant is text, so the shape of the text decides: ``7`` is an
        integer, ``7.5`` a double, ``true`` a boolean, anything else text - a row
        that means the *string* ``7`` says so with the Type column. A function
        contributes its declared return type, so ``@Div(1, 0)`` is a double
        column rather than a text column holding the word "inf".
        """
        if isinstance(value, ConstantValue):
            text = value.value.strip()
            lowered = text.lower()
            if lowered in ("true", "false"):
                return FieldType.BOOLEAN
            if _INTEGER.match(text):
                return FieldType.INTEGER
            if _DOUBLE.match(text):
                return FieldType.DOUBLE
        if isinstance(value, FunctionValue):
            from nineshift.engine.functions import get_function

            return _RETURN_TYPES.get(get_function(value.name).returns, FieldType.VARCHAR)
        if isinstance(value, AttributeValue) and schema is not None:
            found = schema.get_field(value.name)
            if found is not None:
                return found.type
        return FieldType.VARCHAR

    def _find(self, fields: list[FieldDef], name: str) -> FieldDef | None:
        for f in fields:
            if f.name.lower() == name.lower():
                return f
        return None

    def _rebuild(self, in_schema: Schema, fields: tuple[FieldDef, ...]) -> Schema:
        geom = in_schema.geometry_field
        geom_kept = geom is not None and any(f.name == geom for f in fields)
        return Schema(
            fields=fields,
            geometry_field=geom if geom_kept else None,
            crs=in_schema.crs if geom_kept else None,
            row_count=in_schema.row_count,
            provenance={**in_schema.provenance, "source": self.type_id},
        )

    # -- execution --------------------------------------------------------
    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        src = inputs["in"]
        out_schema = self.infer_schema({"in": src.schema})["out"]
        rows = self._rows()
        null_on_error = self._null_on_error()
        adjacency = self._validate_adjacency(rows, src.schema)

        with registered({"in": src}) as aliases:
            relation = aliases["in"]
            names = list(src.schema.field_names())
            schema = src.schema
            for index, row in enumerate(rows):
                if not row.input and not row.output:
                    continue
                source = self._find_fields(schema, row.input) if row.input else None
                if row.input and source is None:
                    if row.label is AttributeAction.SET_DEFAULT_VALUE:
                        relation, names, schema = self._sql_create(
                            src, relation, names, schema, row, index, null_on_error,
                            adjacency,
                        )
                        continue
                    raise SchemaError(  # pragma: no cover - infer_schema checked
                        f"Column {row.input!r} is not in the table",
                        field="input",
                        hint=_hint(row.input, schema),
                    )
                if not row.output:
                    assert source is not None  # a blank input returns above
                    relation, names, schema = self._sql_remove(
                        src, relation, names, source.name
                    )
                    continue
                relation, names, schema = self._sql_assign(
                    src, relation, names, schema, row, source, index, null_on_error,
                    adjacency,
                )

        return {"out": self._table(src, src.sql(relation), schema=out_schema)}

    def _find_fields(self, schema: Schema, name: str) -> FieldDef | None:
        lowered = name.lower()
        for f in schema.fields:
            if f.name.lower() == lowered:
                return f
        return None

    def _step(self, src: FeatureTable, relation: str, columns: list[str]) -> str:
        """One fold step as a nested SELECT over the previous relation."""
        return f"SELECT {', '.join(columns)} FROM ({relation}) AS t"

    def _sql_remove(
        self,
        src: FeatureTable,
        relation: str,
        names: list[str],
        drop: str,
    ) -> tuple[str, list[str], Schema]:
        kept = [n for n in names if n != drop]
        columns = [quote_ident(n) for n in kept]
        schema = Schema(
            fields=tuple(f for f in src.schema.fields if f.name != drop),
            geometry_field=None,
            crs=None,
            row_count=src.schema.row_count,
            provenance=src.schema.provenance,
        )
        return self._step(src, relation, columns), kept, schema

    def _sql_create(
        self,
        src: FeatureTable,
        relation: str,
        names: list[str],
        schema: Schema,
        row: _Row,
        index: int,
        null_on_error: bool,
        adjacency: AdjacencyWindow,
    ) -> tuple[str, list[str], Schema]:
        engine = src.engine
        name = row.output or row.input
        expression = compile_value(
            row.value, schema, null_on_error=null_on_error, adjacency=adjacency
        )
        field_type = row.type or self._value_type(row.value, schema)
        cast = engine.cast_to(expression, field_type.value)
        columns = [quote_ident(n) for n in names] + [f"{cast} AS {quote_ident(name)}"]
        field = FieldDef(name=name, type=field_type)
        return (
            self._step(src, relation, columns),
            [*names, name],
            Schema(
                fields=(*schema.fields, field),
                geometry_field=schema.geometry_field,
                crs=schema.crs,
                row_count=schema.row_count,
                provenance=schema.provenance,
            ),
        )

    def _sql_assign(
        self,
        src: FeatureTable,
        relation: str,
        names: list[str],
        schema: Schema,
        row: _Row,
        source: FieldDef | None,
        index: int,
        null_on_error: bool,
        adjacency: AdjacencyWindow,
    ) -> tuple[str, list[str], Schema]:
        engine = src.engine
        out_name = row.output
        if row.type is not None:
            target_type = row.type
        elif source is not None:
            target_type = source.type
        else:
            target_type = self._value_type(row.value, schema)

        if row.value is None:
            expression = quote_ident(source.name) if source is not None else "NULL"
        else:
            expression = compile_value(
                row.value, schema, null_on_error=null_on_error, adjacency=adjacency
            )
        cast = engine.cast_to(expression, target_type.value)

        if source is None:
            # A row with no input column creates one; nothing is replaced.
            return (
                self._step(
                    src,
                    relation,
                    [quote_ident(n) for n in names]
                    + [f"{cast} AS {quote_ident(out_name)}"],
                ),
                [*names, out_name],
                Schema(
                    fields=(
                        *schema.fields,
                        FieldDef(name=out_name, type=target_type),
                    ),
                    geometry_field=schema.geometry_field,
                    crs=schema.crs,
                    row_count=schema.row_count,
                    provenance=schema.provenance,
                ),
            )

        columns: list[str] = []
        new_names: list[str] = []
        for name in names:
            if source is not None and name == source.name:
                columns.append(f"{cast} AS {quote_ident(out_name)}")
                new_names.append(out_name)
            else:
                columns.append(quote_ident(name))
                new_names.append(name)

        fields: list[FieldDef] = []
        for f in schema.fields:
            if source is not None and f.name == source.name:
                fields.append(
                    FieldDef(
                        name=out_name,
                        type=target_type,
                        nullable=f.nullable,
                        null_semantics=f.null_semantics,
                        crs=f.crs,
                        metadata=dict(f.metadata),
                    )
                )
            else:
                fields.append(f)
        return (
            self._step(src, relation, columns),
            new_names,
            Schema(
                fields=tuple(fields),
                geometry_field=schema.geometry_field,
                crs=schema.crs,
                row_count=schema.row_count,
                provenance=schema.provenance,
            ),
        )


def _text(raw: Any) -> str:
    """A table cell as text; blank and absent both read as ``''``."""
    if raw is None:
        return ""
    return str(raw).strip()


def _value(item: dict[str, Any], index: int) -> Value | None:
    """The row's value cell, parsed through the shared value model."""
    if "value" not in item:
        return None
    raw = item["value"]
    if raw is None:
        return None
    if isinstance(raw, dict):
        return parse_value(raw)
    if isinstance(raw, str):
        from nineshift.engine.expr import parse_text_value

        return parse_text_value(raw)
    # Constants are stored as text, so a JSON number or boolean is normalised
    # to its literal form; the row's Type column disambiguates "7" the string.
    if raw is True:
        return ConstantValue("true")
    if raw is False:
        return ConstantValue("false")
    if isinstance(raw, (int, float)):
        return ConstantValue(str(raw))
    return parse_value(raw)


def _hint(name: str, schema: Schema | list[FieldDef]) -> str:
    names = (
        schema.field_names()
        if isinstance(schema, Schema)
        else [f.name for f in schema]
    )
    suggestion = suggest_field(name, names)
    if suggestion is not None:
        return f"Did you mean {suggestion.upper()}?"
    return "Available fields: " + ", ".join(names)
