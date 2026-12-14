"""``attribute.function`` - apply a registry function to a value (engine-spec §12).

The function registry has two surfaces: the expression surface (``@Name(...)``)
and this node. The node is the discoverable form: pick a function by name, give
it an input column (or a literal) and up to two more arguments, and it writes
the result to a new column (or in place). Because the function is compiled
through the same :mod:`nineshift.engine.conditions` path as an expression, the
node and the expression editor can never disagree about what a function does.

Only value-producing functions with a portable SQL form are offered here;
feature-mutating and assignable-only entries are rejected with a hint, because
this node produces a value, it does not mutate geometry or depend on the target
column's name.
"""

from __future__ import annotations

import logging
from typing import Any

from nineshift.engine.conditions import compile_value
from nineshift.engine.expr import (
    AttributeValue,
    FunctionValue,
    Value,
    suggest_field,
)
from nineshift.engine.functions import FunctionContext, get_function
from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.nodes._sql import quote_ident
from nineshift.engine.nodes._transform import TransformNode
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError

__all__ = ["AttributeFunction"]

logger = logging.getLogger(__name__)

#: Registry return types that map to a logical field type.
_RETURN_TYPES: dict[str, FieldType] = {
    "number": FieldType.DOUBLE,
    "integer": FieldType.BIGINT,
    "string": FieldType.VARCHAR,
    "boolean": FieldType.BOOLEAN,
    "date": FieldType.DATE,
    "timestamp": FieldType.TIMESTAMP,
}


class AttributeFunction(TransformNode):
    type_id = "attribute.function"
    display_name = "Apply Function"
    category = "transform"
    description = (
        "Apply a function from the shared registry to a column or value and "
        "write the result to a new (or the same) column."
    )

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "function": {
                    "type": "string",
                    "description": "Registry function name, e.g. UpperCase, Add, "
                    "Year. See GET /functions for the full list.",
                },
                "field": {
                    "type": "string",
                    "description": "Input column for the first argument. Leave "
                    "blank to use 'arg1' as a literal first argument.",
                },
                "arg1": {
                    "description": "First argument when 'field' is blank: a "
                    "literal, or another column name.",
                },
                "arg2": {
                    "description": "Second argument: a literal or a column name.",
                },
                "target": {
                    "type": "string",
                    "enum": ["new", "in_place"],
                    "default": "new",
                    "description": "'new' adds 'name'; 'in_place' overwrites "
                    "'field'.",
                },
                "name": {
                    "type": "string",
                    "description": "Name for the new column when 'target' is 'new'.",
                },
                "null_on_error": {
                    "type": "boolean",
                    "default": False,
                    "description": "Return null plus a warning for numeric edge "
                    "cases instead of infinity / NaN.",
                },
            },
            "required": ["function"],
            "additionalProperties": False,
        }

    # -- param readers ----------------------------------------------------
    def _function(self) -> FunctionValue:
        name = self.params.get("function")
        if name is None or not str(name).strip():
            raise SchemaError(
                f"{self.display_name} needs a 'function'",
                field="function",
                hint="Pick a function by name, e.g. UpperCase or Add.",
            )
        spec = get_function(str(name))
        if spec.context is not FunctionContext.VALUE:
            raise SchemaError(
                f"{spec.name} cannot be used in {self.display_name}",
                field="function",
                hint=spec.description
                or "This function mutates the feature or is assignable-only; "
                "use it where that behaviour is supported.",
            )
        if spec.sql_template is None:
            raise SchemaError(
                f"{spec.name} has no portable SQL form",
                field="function",
                hint="Pick a value-producing function with a SQL template.",
            )
        return FunctionValue(spec.name, self._args(spec.min_args, spec.max_args))

    def _args(self, min_args: int, max_args: int | None) -> tuple[Value, ...]:
        """Build the argument list from 'field'/'arg1'/'arg2'.

        The first argument is the 'field' column when given, else 'arg1' (a
        literal or a column). 'arg2' is the second argument. Missing arguments
        are simply omitted; the registry's own arity check fires with a hint if
        too few are supplied.
        """
        args: list[Value] = []
        field = self.params.get("field")
        if field is not None and str(field).strip():
            args.append(AttributeValue(str(field)))
        elif self.params.get("arg1") is not None:
            args.append(self._value(self.params["arg1"]))
        if self.params.get("arg2") is not None:
            args.append(self._value(self.params["arg2"]))
        _ = (min_args, max_args)  # arity is enforced by _function_sql
        return tuple(args)

    def _value(self, raw: Any) -> Value:
        """A literal or column reference from a table cell."""
        text = str(raw)
        # A bare identifier that names a column is a reference; anything else is
        # a literal. This mirrors the expression editor's disambiguation.
        from nineshift.engine.expr import parse_text_value

        parsed = parse_text_value(text)
        return parsed

    def _target(self) -> str:
        target = str(self.params.get("target", "new"))
        if target not in ("new", "in_place"):
            raise SchemaError(
                f"Unknown target {target!r}",
                field="target",
                hint="Use 'new' to add a column, or 'in_place' to overwrite 'field'.",
            )
        return target

    def _new_name(self) -> str:
        name = self.params.get("name")
        if name is None or not str(name).strip():
            raise SchemaError(
                f"{self.display_name} needs a 'name' for the new column",
                field="name",
                hint='Give the new column a name, e.g. "CITY_UPPER".',
            )
        return str(name)

    def _null_on_error(self) -> bool:
        return bool(self.params.get("null_on_error", False))

    # -- schema -----------------------------------------------------------
    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)
        function = self._function()

        # Validate the field reference exists (a literal first arg needs no field).
        field = self.params.get("field")
        if field is not None and str(field).strip():
            self._real(in_schema, str(field))

        target = self._target()
        if target == "in_place":
            if not (field and str(field).strip()):
                raise SchemaError(
                    "'in_place' needs a 'field' to overwrite",
                    field="field",
                    hint="Name the column to overwrite, or use 'new' with a 'name'.",
                )
            return {"out": self._result_schema(in_schema, in_schema.fields)}

        new_name = self._new_name()
        if in_schema.has_field(new_name):
            raise SchemaError(
                f"Column {new_name!r} already exists",
                field="name",
                hint="Pick a different name, or use 'in_place'.",
            )
        ftype = _RETURN_TYPES.get(get_function(function.name).returns, FieldType.VARCHAR)
        fields = (*in_schema.fields, FieldDef(name=new_name, type=ftype, nullable=True))
        return {"out": self._result_schema(in_schema, fields)}

    def _real(self, schema: Schema, name: str) -> FieldDef:
        found = schema.get_field(name)
        if found is None:
            suggestion = suggest_field(name, schema.field_names())
            hint = (
                f"Did you mean {suggestion.upper()}?"
                if suggestion is not None
                else "Available fields: " + ", ".join(schema.field_names())
            )
            raise SchemaError(
                f"Column {name!r} is not in the incoming table",
                field="field",
                hint=hint,
            )
        return found

    def _result_schema(self, in_schema: Schema, fields: tuple[FieldDef, ...]) -> Schema:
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
        function = self._function()

        with registered({"in": src}) as aliases:
            alias = aliases["in"]
            expr = compile_value(
                function,
                src.schema,
                null_on_error=self._null_on_error(),
            )
            target = self._target()
            if target == "in_place":
                field = str(self.params["field"])
                real = self._real(src.schema, field).name
                rel = src.sql(
                    src.engine.select_replacing(
                        alias, src.schema.field_names(), {real: expr}
                    )
                )
            else:
                new_name = self._new_name()
                rel = src.sql(f"SELECT *, {expr} AS {quote_ident(new_name)} FROM {alias}")

        return {"out": self._table(src, rel, schema=out_schema)}
