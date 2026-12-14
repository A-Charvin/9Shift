"""The condition IR and its compilation to SQL (engine-spec §5).

A condition is a tree of clauses joined by ``AND`` / ``OR`` / ``NOT``. Clauses
are numbered top-down, which is what the reference's Composite Expression
refers to (``((1 AND 2) OR 3)``).

Compilation produces a boolean SQL expression suitable for ``WHERE`` or a
``CASE WHEN``. The null-collapse rule is the load-bearing part: missing, null,
and empty all compare as the empty string, so ``''`` orders before every real
value. Existence operators (``Attribute Is Null`` and friends) deliberately do
**not** collapse them.

Regex is RE2 (the dialect DuckDB executes). See
:mod:`nineshift.engine.functions` for the documented subset.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from nineshift.engine.adjacency import (
    AdjacencyWindow,
    UnresolvedPolicy,
    expression_adjacent_references,
)
from nineshift.engine.expr import (
    AttributeValue,
    ConditionalValue,
    ConstantValue,
    ExpressionValue,
    FunctionValue,
    NoActionValue,
    NullValue,
    ParameterValue,
    Value,
    parse_value,
    validate_expression,
)
from nineshift.engine.functions import unsupported_regex_construct
from nineshift.engine.nodes._sql import quote_ident, sql_lit
from nineshift.engine.schema import Schema, SchemaError

__all__ = [
    "And",
    "Clause",
    "ClauseRef",
    "ComparisonMode",
    "CompiledCondition",
    "Condition",
    "Not",
    "Operator",
    "Or",
    "compile_case",
    "compile_condition",
    "compile_value",
    "compile_where",
    "condition_from_json",
    "condition_to_json",
    "parse_composite",
    "to_composite",
    "validate_clause",
]


class ComparisonMode(StrEnum):
    """The table-wide comparison mode (Tester §"Comparison Mode")."""

    AUTOMATIC = "automatic"
    NUMERIC = "numeric"
    CASE_SENSITIVE = "case_sensitive"
    CASE_INSENSITIVE = "case_insensitive"
    DATE_TIME = "date_time"
    PER_TEST = "per_test"


class Operator(StrEnum):
    """The clause operators, including the attribute-only existence tests."""

    EQ = "="
    NE = "!="
    LT = "<"
    GT = ">"
    LE = "<="
    GE = ">="
    IN_RANGE = "in_range"
    IN = "in"
    LIKE = "like"
    CONTAINS = "contains"
    BEGINS_WITH = "begins_with"
    ENDS_WITH = "ends_with"
    CONTAINS_REGEX = "contains_regex"
    TYPE_IS = "type_is"
    ENCODABLE_IN = "encodable_in"
    HAS_VALUE = "has_value"
    IS_NULL = "is_null"
    IS_EMPTY = "is_empty"
    IS_MISSING = "is_missing"


@dataclass(frozen=True)
class Clause:
    """One comparison: ``left <operator> right``, with an optional per-test mode."""

    left: Value
    op: Operator
    right: Value | None = None
    mode: ComparisonMode | None = None


@dataclass(frozen=True)
class ClauseRef:
    """A reference to a numbered clause (0-based; displayed as ``index + 1``)."""

    index: int


@dataclass(frozen=True)
class Not:
    child: Condition


@dataclass(frozen=True)
class And:
    children: tuple[Condition, ...]


@dataclass(frozen=True)
class Or:
    children: tuple[Condition, ...]


Condition = Clause | ClauseRef | Not | And | Or

_BINARY_OPS = {
    Operator.EQ,
    Operator.NE,
    Operator.LT,
    Operator.GT,
    Operator.LE,
    Operator.GE,
}
_VALUE_OPS = _BINARY_OPS | {
    Operator.IN_RANGE,
    Operator.IN,
    Operator.LIKE,
    Operator.CONTAINS,
    Operator.BEGINS_WITH,
    Operator.ENDS_WITH,
    Operator.CONTAINS_REGEX,
    Operator.TYPE_IS,
    Operator.ENCODABLE_IN,
}
_ATTRIBUTE_ONLY = {
    Operator.HAS_VALUE,
    Operator.IS_NULL,
    Operator.IS_EMPTY,
    Operator.IS_MISSING,
}
_STRING_OPS = {
    Operator.LIKE,
    Operator.CONTAINS,
    Operator.BEGINS_WITH,
    Operator.ENDS_WITH,
    Operator.CONTAINS_REGEX,
}


# -- validation --------------------------------------------------------------
def validate_clause(
    clause: Clause, *, table_mode: ComparisonMode = ComparisonMode.AUTOMATIC
) -> None:
    """Reject impossible operator/mode combinations before they build SQL.

    This is the registry the UI reads to disable impossible choices, expressed
    where it is enforced.
    """
    mode = clause.mode or table_mode
    if mode is ComparisonMode.PER_TEST:
        raise SchemaError(
            "A clause needs its own Mode when Comparison Mode is 'Specify Per Test'",
            hint="Set the clause's Mode, or choose a table-wide mode.",
        )
    if clause.op in _ATTRIBUTE_ONLY:
        if not isinstance(clause.left, AttributeValue):
            raise SchemaError(
                f"{clause.op.value} only tests an attribute reference",
                hint="Use @Value(AttributeName) on the left, or pick a value operator.",
            )
        if clause.right is not None:
            raise SchemaError(
                f"{clause.op.value} does not take a right-hand value",
                hint="Clear the right-hand value for this operator.",
            )
        return
    if clause.op in _VALUE_OPS and clause.right is None:
        raise SchemaError(
            f"{clause.op.value} needs a right-hand value",
            hint="Enter the value to compare against.",
        )
    if clause.op not in _VALUE_OPS and clause.op not in _ATTRIBUTE_ONLY:
        raise SchemaError(f"Unknown operator {clause.op!r}")
    if clause.op is Operator.IN_RANGE and mode in (
        ComparisonMode.CASE_SENSITIVE,
        ComparisonMode.CASE_INSENSITIVE,
    ):
        raise SchemaError(
            "In Range cannot be used with a case-sensitive or case-insensitive mode",
            hint="Choose Automatic or Numeric for an In Range clause.",
        )
    if clause.op in _STRING_OPS and mode is ComparisonMode.NUMERIC:
        raise SchemaError(
            f"{clause.op.value} is not available in Numeric mode",
            hint="Choose Automatic, or a case mode.",
        )
    if clause.op is not Operator.IN_RANGE and mode in (
        ComparisonMode.CASE_SENSITIVE,
        ComparisonMode.CASE_INSENSITIVE,
    ):
        # Legal: the case modes are the string-comparison modes.
        pass


# -- serialization -----------------------------------------------------------
def condition_to_json(condition: Condition) -> dict[str, Any]:
    if isinstance(condition, Clause):
        out: dict[str, Any] = {
            "type": "clause",
            "left": _value_json(condition.left),
            "op": condition.op.value,
        }
        if condition.right is not None:
            out["right"] = _value_json(condition.right)
        if condition.mode is not None:
            out["mode"] = condition.mode.value
        return out
    if isinstance(condition, ClauseRef):
        return {"type": "ref", "index": condition.index}
    if isinstance(condition, Not):
        return {"type": "not", "child": condition_to_json(condition.child)}
    if isinstance(condition, And):
        return {"type": "and", "children": [condition_to_json(c) for c in condition.children]}
    return {"type": "or", "children": [condition_to_json(c) for c in condition.children]}


def condition_from_json(obj: dict[str, Any]) -> Condition:
    kind = str(obj.get("type", ""))
    if kind == "clause":
        right = obj.get("right")
        mode = obj.get("mode")
        return Clause(
            left=parse_value(obj["left"]),
            op=Operator(str(obj["op"])),
            right=parse_value(right) if right is not None else None,
            mode=ComparisonMode(str(mode)) if mode is not None else None,
        )
    if kind == "ref":
        return ClauseRef(int(obj["index"]))
    if kind == "not":
        return Not(condition_from_json(obj["child"]))
    if kind == "and":
        return And(tuple(condition_from_json(c) for c in obj.get("children", ())))
    if kind == "or":
        return Or(tuple(condition_from_json(c) for c in obj.get("children", ())))
    raise ValueError(f"Not a serialized condition: {obj!r}")


def _value_json(value: Value) -> dict[str, Any]:
    from nineshift.engine.expr import value_to_json

    return value_to_json(value)


# -- compilation -------------------------------------------------------------
@dataclass(frozen=True)
class CompiledCondition:
    """A compiled predicate plus any warning expression it needs.

    ``warnings`` is a SQL expression producing a list of warning strings.
    The only sanctioned soft fallback is Date/Time comparison on a value that
    is not a date, so ``warnings`` is normally ``None``.
    """

    predicate: str
    warnings: str | None = None


@dataclass(frozen=True)
class _Ctx:
    schema: Schema
    mode: ComparisonMode
    clauses: Sequence[Clause]
    parameters: Mapping[str, Value] | None
    null_on_error: bool = False
    adjacency: AdjacencyWindow | None = None


def compile_where(
    condition: Condition,
    schema: Schema,
    *,
    mode: ComparisonMode = ComparisonMode.AUTOMATIC,
    clauses: Sequence[Clause] = (),
    parameters: Mapping[str, Value] | None = None,
    null_on_error: bool = False,
    adjacency: AdjacencyWindow | None = None,
) -> CompiledCondition:
    """Compile a condition for use as a ``WHERE`` predicate."""
    return compile_condition(
        condition,
        schema,
        mode=mode,
        clauses=clauses,
        parameters=parameters,
        null_on_error=null_on_error,
        adjacency=adjacency,
    )


def compile_condition(
    condition: Condition | None,
    schema: Schema,
    *,
    mode: ComparisonMode = ComparisonMode.AUTOMATIC,
    clauses: Sequence[Clause] = (),
    parameters: Mapping[str, Value] | None = None,
    null_on_error: bool = False,
    adjacency: AdjacencyWindow | None = None,
) -> CompiledCondition:
    """Compile a condition tree to a SQL boolean expression.

    ``clauses`` resolves :class:`ClauseRef` leaves (the numbered form used by
    the condition table and Composite Expression). ``parameters`` binds
    ``$(Name)`` references; an unbound parameter is a configuration error, not
    a silent null. ``null_on_error`` opts the node out of the reference's
    numeric edge-case results (infinity, NaN) in favour of null plus a warning.
    ``adjacency`` enables ``feature[±n].Attr`` lookups; without it an adjacent
    reference is a configuration error, never a silent column read.
    """
    if condition is None:
        return CompiledCondition("TRUE")
    ctx = _Ctx(
        schema=schema,
        mode=mode,
        clauses=tuple(clauses),
        parameters=parameters,
        null_on_error=null_on_error,
        adjacency=adjacency,
    )
    return _compile(condition, ctx)


def _compile(node: Condition, ctx: _Ctx) -> CompiledCondition:
    if isinstance(node, Clause):
        return _compile_clause(node, ctx)
    if isinstance(node, ClauseRef):
        try:
            clause = ctx.clauses[node.index]
        except IndexError as exc:
            raise SchemaError(
                f"Condition references clause {node.index + 1}, which is not in the table",
                hint="Number the clauses top-down, starting at 1.",
            ) from exc
        return _compile_clause(clause, ctx)
    if isinstance(node, Not):
        inner = _compile(node.child, ctx)
        return CompiledCondition(f"(NOT {inner.predicate})", inner.warnings)
    if isinstance(node, And):
        parts = [_compile(c, ctx) for c in node.children]
        return _join(parts, "AND")
    if isinstance(node, Or):
        parts = [_compile(c, ctx) for c in node.children]
        return _join(parts, "OR")
    raise TypeError(f"Not a condition node: {node!r}")


def _join(parts: list[CompiledCondition], op: str) -> CompiledCondition:
    if not parts:
        return CompiledCondition("TRUE" if op == "AND" else "FALSE")
    predicate = "(" + f" {op} ".join(p.predicate for p in parts) + ")"
    warnings = [p.warnings for p in parts if p.warnings is not None]
    return CompiledCondition(predicate, _concat_warnings(warnings))


def _concat_warnings(parts: list[str]) -> str | None:
    if not parts:
        return None
    if len(parts) == 1:
        return parts[0]
    return f"list_concat({', '.join(parts)})"


def _compile_clause(clause: Clause, ctx: _Ctx) -> CompiledCondition:
    validate_clause(clause, table_mode=ctx.mode)
    mode = clause.mode or ctx.mode
    if clause.op in _ATTRIBUTE_ONLY:
        return CompiledCondition(_existence_sql(clause, ctx))
    left = compile_value(
        clause.left,
        ctx.schema,
        parameters=ctx.parameters,
        null_on_error=ctx.null_on_error,
        adjacency=ctx.adjacency,
    )
    right_value = clause.right
    assert right_value is not None
    right = compile_value(
        right_value,
        ctx.schema,
        parameters=ctx.parameters,
        null_on_error=ctx.null_on_error,
        adjacency=ctx.adjacency,
    )

    if clause.op in _BINARY_OPS:
        return _cmp(left, clause.op.value, right, mode)
    if clause.op is Operator.IN_RANGE:
        return _in_range(left, right_value, ctx)
    if clause.op is Operator.IN:
        return _in_list(left, right_value, ctx)
    if clause.op is Operator.LIKE:
        return CompiledCondition(_like(left, right, mode))
    if clause.op is Operator.CONTAINS:
        return CompiledCondition(_contains(left, right, mode))
    if clause.op is Operator.BEGINS_WITH:
        return CompiledCondition(_begins(left, right, mode))
    if clause.op is Operator.ENDS_WITH:
        return CompiledCondition(_ends(left, right, mode))
    if clause.op is Operator.CONTAINS_REGEX:
        _check_regex_pattern(clause.right)
        return CompiledCondition(_regex(left, right, mode))
    if clause.op is Operator.TYPE_IS:
        return CompiledCondition(_type_is(left, right_value))
    raise SchemaError(
        f"{clause.op.value} is not available yet",
        hint="Encodable In needs an encoding test that the engine does not have yet.",
    )


def compile_value(
    value: Value | None,
    schema: Schema,
    *,
    parameters: Mapping[str, Value] | None = None,
    null_on_error: bool = False,
    adjacency: AdjacencyWindow | None = None,
) -> str:
    """Compile a :class:`Value` to a SQL scalar expression.

    ``adjacency`` supplies the enabled window; an adjacent reference without it
    is a hard error. ``expression`` values that embed ``feature[±n].Attr`` are
    rewritten to window expressions before they are parsed, so the same rules
    apply to the textual expression editor and to the structured value kinds.
    """
    if value is None or isinstance(value, NullValue):
        return "NULL"
    if isinstance(value, ConstantValue):
        return _constant_sql(value.value)
    if isinstance(value, ExpressionValue):
        source = rewrite_adjacent_expression(value.source, schema, adjacency)
        validate_expression(source, schema)
        return f"({source})"
    if isinstance(value, AttributeValue):
        if value.offset != 0:
            return _adjacent_value_sql(
                value, schema, adjacency, embedded=False, parameters=parameters
            )
        found = schema.get_field(value.name)
        if found is None:
            raise SchemaError(
                f"Unknown field {value.name!r} in a condition",
                hint="Available fields: " + ", ".join(schema.field_names()),
            )
        return quote_ident(found.name)
    if isinstance(value, ParameterValue):
        if parameters is None or value.name not in parameters:
            raise SchemaError(
                f"User parameter $({value.name}) is not bound",
                hint=f"Define the parameter {value.name!r} before running this node.",
            )
        return compile_value(
            parameters[value.name],
            schema,
            parameters=parameters,
            adjacency=adjacency,
        )
    if isinstance(value, ConditionalValue):
        return compile_case(
            value,
            schema,
            mode=ComparisonMode.AUTOMATIC,
            parameters=parameters,
            null_on_error=null_on_error,
            adjacency=adjacency,
        ).sql
    if isinstance(value, FunctionValue):
        return _function_sql(
            value,
            schema,
            parameters,
            null_on_error=null_on_error,
            adjacency=adjacency,
        )
    if isinstance(value, NoActionValue):
        raise SchemaError(
            "No Action cannot be used where a value is required",
            hint="Clear the slot, or choose a constant, null, or expression.",
        )
    raise TypeError(f"Not a parameter value: {value!r}")


def rewrite_adjacent_expression(
    source: str,
    schema: Schema,
    adjacency: AdjacencyWindow | None,
) -> str:
    """Replace ``feature[±n].Attr`` tokens in an expression with window SQL."""
    references = expression_adjacent_references(source)
    if not references:
        return source
    if adjacency is None:
        raise SchemaError(
            "Adjacent feature references need the adjacent-feature window",
            hint=(
                "Enable adjacent features on the node before using "
                "feature[-n] or feature[+n]."
            ),
        )
    adjacency.require_order()
    parts: list[str] = []
    last = 0
    for match in _ADJACENT_TOKEN.finditer(source):
        parts.append(source[last : match.start()])
        reference = AttributeValue(match.group(2), int(match.group(1)))
        parts.append(
            f"({_adjacent_value_sql(reference, schema, adjacency, embedded=True)})"
        )
        last = match.end()
    parts.append(source[last:])
    return "".join(parts)


#: Kept here (not imported) so the rewrite and the scanner share one pattern.
_ADJACENT_TOKEN = re.compile(
    r"feature\[\s*([+-]?\d+)\s*\]\.([A-Za-z_][A-Za-z0-9_]*)"
)


def _adjacent_value_sql(
    value: AttributeValue,
    schema: Schema,
    adjacency: AdjacencyWindow | None,
    *,
    embedded: bool,
    parameters: Mapping[str, Value] | None = None,
) -> str:
    """One adjacent reference as a window expression, honouring the policy."""
    if adjacency is None or not adjacency.enabled:
        raise SchemaError(
            "Adjacent feature references need the adjacent-feature window",
            hint=(
                "Enable adjacent features on the node before using "
                "feature[-n] or feature[+n]."
            ),
        )
    adjacency.require_order()
    found = schema.get_field(value.name)
    if found is None:
        from nineshift.engine.expr import suggest_field

        suggestion = suggest_field(value.name, schema.field_names())
        hint = (
            f"Did you mean {suggestion.upper()}?"
            if suggestion is not None
            else "Available fields: " + ", ".join(schema.field_names())
        )
        raise SchemaError(
            f"Unknown field {value.name!r} in an adjacent reference",
            field="expression",
            hint=hint,
        )
    adjacency.check_reference(value.offset, schema.field_names())

    if value.offset == 0:
        return quote_ident(found.name)

    if adjacency.policy is UnresolvedPolicy.CLOSEST_ADJACENT:
        candidates = adjacency.closest_offsets(value.offset)
        chain = [
            _window_sql(found.name, offset, adjacency)
            for offset in candidates
        ]
        expressions = [
            _resolved_case(candidate) for candidate in chain
        ]
        if expressions:
            fallback = _default_sql(adjacency, schema, parameters)
            sql = f"COALESCE({', '.join(expressions)}, {fallback})"
        else:  # pragma: no cover - a validated window always has another row
            sql = _default_sql(adjacency, schema, parameters)
        return f"COALESCE({sql}, '')" if embedded else sql

    raw = _window_sql(found.name, value.offset, adjacency)
    if adjacency.policy is UnresolvedPolicy.DEFAULT_VALUE:
        default = _default_sql(adjacency, schema, parameters)
        return (
            f"CASE WHEN ({raw}) IS NULL OR CAST(({raw}) AS VARCHAR) = '' "
            f"THEN {default} ELSE ({raw}) END"
        )
    # No substitution: an unresolved value assigned directly stays null, while
    # inside a larger expression it becomes the empty string (spec §11).
    return f"COALESCE({raw}, '')" if embedded else raw


def _window_sql(name: str, offset: int, adjacency: AdjacencyWindow) -> str:
    """``lag`` / ``lead`` over the configured order, or the bare current column."""
    column = quote_ident(name)
    if offset == 0:
        return column
    function = "lag" if offset < 0 else "lead"
    over = f"ORDER BY {quote_ident(adjacency.order_by or '')} " + (
        "DESC" if adjacency.descending else "ASC"
    )
    return f"{function}({column}, {abs(offset)}) OVER ({over})"


def _resolved_case(expression: str) -> str:
    """A candidate that turns null and empty into null, so COALESCE skips it."""
    return (
        f"CASE WHEN ({expression}) IS NULL "
        f"OR CAST(({expression}) AS VARCHAR) = '' THEN NULL ELSE ({expression}) END"
    )


def _default_sql(
    adjacency: AdjacencyWindow,
    schema: Schema,
    parameters: Mapping[str, Value] | None,
) -> str:
    if adjacency.default_value is None:  # pragma: no cover - validate() guards
        return "NULL"
    return compile_value(
        adjacency.default_value,
        schema,
        parameters=parameters,
        adjacency=None,
    )



@dataclass(frozen=True)
class CompiledValue:
    """A compiled value expression and any warnings its conditions emit."""

    sql: str
    warnings: str | None = None


def compile_case(
    value: ConditionalValue,
    schema: Schema,
    *,
    mode: ComparisonMode = ComparisonMode.AUTOMATIC,
    parameters: Mapping[str, Value] | None = None,
    null_on_error: bool = False,
    adjacency: AdjacencyWindow | None = None,
) -> CompiledValue:
    """Compile a condition table to one ``CASE WHEN ... THEN ...`` expression."""
    parts: list[str] = ["CASE"]
    warnings: list[str] = []
    for condition, branch_value in value.branches:
        compiled = compile_condition(
            condition,
            schema,
            mode=mode,
            parameters=parameters,
            null_on_error=null_on_error,
            adjacency=adjacency,
        )
        if compiled.warnings is not None:
            warnings.append(compiled.warnings)
        branch_sql = compile_value(
            branch_value,
            schema,
            parameters=parameters,
            null_on_error=null_on_error,
            adjacency=adjacency,
        )
        parts.append(f"WHEN {compiled.predicate} THEN {branch_sql}")
    else_sql = compile_value(
        value.else_value,
        schema,
        parameters=parameters,
        null_on_error=null_on_error,
        adjacency=adjacency,
    )
    parts.append(f"ELSE {else_sql}")
    parts.append("END")
    return CompiledValue(" ".join(parts), _concat_warnings(warnings))


# -- operators ---------------------------------------------------------------
def _constant_sql(text: object) -> str:
    """A constant as SQL. Non-strings keep their own type's literal form."""
    if isinstance(text, bool):
        return "TRUE" if text else "FALSE"
    if isinstance(text, (int, float)):
        return str(text)
    if text is None:
        return "NULL"
    body = str(text)
    lowered = body.strip().lower()
    if lowered == "true":
        return "TRUE"
    if lowered == "false":
        return "FALSE"
    if re.match(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$", body.strip()):
        return body.strip()
    return sql_lit(body)


def _text(expr: str) -> str:
    """The comparison form of an expression: null/missing/empty collapse to ''."""
    return f"COALESCE(CAST(({expr}) AS VARCHAR), '')"


def _cmp(left: str, op: str, right: str, mode: ComparisonMode) -> CompiledCondition:
    if mode in (ComparisonMode.AUTOMATIC, ComparisonMode.NUMERIC):
        lnum = f"TRY_CAST(({left}) AS DOUBLE)"
        rnum = f"TRY_CAST(({right}) AS DOUBLE)"
        predicate = (
            f"CASE WHEN {lnum} IS NOT NULL AND {rnum} IS NOT NULL "
            f"THEN ({lnum} {op} {rnum}) "
            f"ELSE ({_text(left)} {op} {_text(right)}) END"
        )
        return CompiledCondition(predicate)
    if mode is ComparisonMode.CASE_INSENSITIVE:
        return CompiledCondition(f"(lower({_text(left)}) {op} lower({_text(right)}))")
    if mode is ComparisonMode.DATE_TIME:
        lts = f"TRY_CAST(({left}) AS TIMESTAMP)"
        rts = f"TRY_CAST(({right}) AS TIMESTAMP)"
        predicate = (
            f"CASE WHEN {lts} IS NOT NULL AND {rts} IS NOT NULL "
            f"THEN ({lts} {op} {rts}) "
            f"ELSE ({_text(left)} {op} {_text(right)}) END"
        )
        fallback = (
            f"(({_text(left)} <> '' AND {lts} IS NULL) OR "
            f"({_text(right)} <> '' AND {rts} IS NULL))"
        )
        warning = (
            f"CASE WHEN {fallback} "
            "THEN ['Date/Time comparison fell back to a text comparison'] ELSE [] END"
        )
        return CompiledCondition(predicate, warning)
    return CompiledCondition(f"({_text(left)} {op} {_text(right)})")


def _like(left: str, right: str, mode: ComparisonMode) -> str:
    if mode is ComparisonMode.CASE_INSENSITIVE:
        return f"(lower({_text(left)}) LIKE lower({_text(right)}))"
    if mode is ComparisonMode.AUTOMATIC:
        return f"(lower({_text(left)}) LIKE lower({_text(right)}))"
    return f"({_text(left)} LIKE {_text(right)})"


def _contains(left: str, right: str, mode: ComparisonMode) -> str:
    if mode is ComparisonMode.CASE_SENSITIVE:
        return f"(instr({_text(left)}, {_text(right)}) > 0)"
    return f"(instr(lower({_text(left)}), lower({_text(right)})) > 0)"


def _begins(left: str, right: str, mode: ComparisonMode) -> str:
    if mode is ComparisonMode.CASE_SENSITIVE:
        ltext, rtext = _text(left), _text(right)
    else:
        ltext, rtext = f"lower({_text(left)})", f"lower({_text(right)})"
    return f"(substr({ltext}, 1, length({rtext})) = {rtext})"


def _ends(left: str, right: str, mode: ComparisonMode) -> str:
    if mode is ComparisonMode.CASE_SENSITIVE:
        ltext, rtext = _text(left), _text(right)
    else:
        ltext, rtext = f"lower({_text(left)})", f"lower({_text(right)})"
    return (
        f"(CASE WHEN length({rtext}) = 0 THEN TRUE "
        f"ELSE substr({ltext}, -length({rtext})) = {rtext} END)"
    )


def _check_regex_pattern(right: Value | None) -> None:
    """Refuse a constant pattern the RE2 dialect cannot run (spec §15.2)."""
    if isinstance(right, ConstantValue):
        bad = unsupported_regex_construct(right.value)
        if bad is not None:
            raise SchemaError(
                f"This pattern uses {bad}, which RE2 cannot run.",
                hint="Rewrite it without look-around or backreferences: "
                "character classes, anchors and alternation cover most cases.",
            )


def _regex(left: str, right: str, mode: ComparisonMode) -> str:
    pattern = _text(right)
    if mode is ComparisonMode.CASE_INSENSITIVE:
        pattern = f"('(?i)' || {pattern})"
    return f"regexp_matches(CAST(({left}) AS VARCHAR), {pattern})"


def _existence_sql(clause: Clause, ctx: _Ctx) -> str:
    assert isinstance(clause.left, AttributeValue)
    if clause.left.offset != 0:
        column = compile_value(
            clause.left,
            ctx.schema,
            parameters=ctx.parameters,
            adjacency=ctx.adjacency,
        )
    else:
        found = ctx.schema.get_field(clause.left.name)
        if found is None:
            # Missing is a schema fact: the field is absent for every row.
            return "TRUE" if clause.op is Operator.IS_MISSING else "FALSE"
        column = quote_ident(found.name)
    if clause.op is Operator.IS_MISSING:
        return "FALSE"
    if clause.op is Operator.IS_NULL:
        return f"({column} IS NULL)"
    if clause.op is Operator.IS_EMPTY:
        return f"({column} IS NOT NULL AND CAST({column} AS VARCHAR) = '')"
    return f"({column} IS NOT NULL AND CAST({column} AS VARCHAR) <> '')"


def _in_range(left: str, right: Value, ctx: _Ctx) -> CompiledCondition:
    text = _constant_text(right)
    parsed = _parse_range(text)
    if parsed is None:
        raise SchemaError(
            f"Could not read the range {text!r}",
            hint="Use set notation, e.g. [1,9], (1,9], (1,), or [,9].",
        )
    low, high, low_closed, high_closed = parsed
    parts: list[str] = []
    if low:
        op = ">=" if low_closed else ">"
        parts.append(_cmp(left, op, _constant_sql(low), ctx.mode).predicate)
    if high:
        op = "<=" if high_closed else "<"
        parts.append(_cmp(left, op, _constant_sql(high), ctx.mode).predicate)
    if not parts:
        return CompiledCondition("TRUE")
    return CompiledCondition("(" + " AND ".join(parts) + ")")


def _parse_range(text: str) -> tuple[str, str, bool, bool] | None:
    match = re.match(r"^\s*([\[(])\s*(.*?)\s*,\s*(.*?)\s*([\])])\s*$", text)
    if not match:
        return None
    low, high = match.group(2), match.group(3)
    return low, high, match.group(1) == "[", match.group(4) == "]"


def _in_list(left: str, right: Value, ctx: _Ctx) -> CompiledCondition:
    text = _constant_text(right)
    tokens = _split_in_tokens(text)
    if not tokens:
        raise SchemaError("The In list is empty", hint="List at least one value.")
    parts: list[str] = []
    for token in tokens:
        if _is_quoted(token):
            parts.append(_cmp(left, "=", _constant_sql(_unquote(token)), ctx.mode).predicate)
            continue
        span = _parse_in_span(token)
        if span is None:
            parts.append(_cmp(left, "=", _constant_sql(token), ctx.mode).predicate)
        else:
            low, high = span
            low_sql = _cmp(left, ">=", _constant_sql(low), ctx.mode).predicate
            high_sql = _cmp(left, "<=", _constant_sql(high), ctx.mode).predicate
            parts.append(f"({low_sql} AND {high_sql})")
    return CompiledCondition("(" + " OR ".join(parts) + ")")


def _split_in_tokens(text: str) -> list[str]:
    tokens: list[str] = []
    current: list[str] = []
    quote: str | None = None
    for char in text:
        if quote is not None:
            if char == quote:
                quote = None
            current.append(char)
            continue
        if char in ("'", '"'):
            quote = char
            current.append(char)
            continue
        if char == ",":
            tokens.append("".join(current).strip())
            current = []
            continue
        current.append(char)
    if current:
        tokens.append("".join(current).strip())
    return [t for t in tokens if t]


def _is_quoted(token: str) -> bool:
    return len(token) >= 2 and token[0] == token[-1] and token[0] in ("'", '"')


def _unquote(token: str) -> str:
    if _is_quoted(token):
        return token[1:-1]
    return token


def _parse_in_span(token: str) -> tuple[str, str] | None:
    if len(token) < 3:
        return None
    if _is_quoted(token):
        return None
    parts = token.split("-")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return None
    return parts[0], parts[1]


def _constant_text(value: Value) -> str:
    if not isinstance(value, ConstantValue):
        raise SchemaError(
            "This operator needs a constant right-hand value",
            hint="Enter a literal, not an attribute or expression.",
        )
    return value.value


def _type_is(left: str, right: Value) -> str:
    text = _constant_text(right).strip().lower()
    t = _text(left)
    if text == "boolean":
        return (
            f"(lower(trim({t})) IN "
            "('true','t','yes','y','1','false','f','no','n','0'))"
        )
    if text == "double":
        return f"(TRY_CAST({t} AS DOUBLE) IS NOT NULL)"
    if text == "integer":
        return f"(TRY_CAST({t} AS BIGINT) IS NOT NULL)"
    if text == "numeric":
        return f"(TRY_CAST({t} AS DOUBLE) IS NOT NULL)"
    if text == "alphanumeric":
        return f"({t} <> '' AND NOT regexp_matches({t}, '[^0-9A-Za-z]'))"
    if text == "string":
        return f"(strpos({t}, chr(0)) = 0)"
    if text == "json":
        return f"json_valid({t})"
    if text == "xml":
        return f"regexp_matches(trim({t}), '^<')"
    patterns = {
        "date": r"^\d{8}$",
        "datetime": r"^\d{8}\d{6}(\.\d+)?$",
        "datetime with offset": r"^\d{8}\d{6}(\.\d+)?[+-]\d{2}:\d{2}$",
        "time": r"^\d{6}(\.\d+)?$",
        "time with offset": r"^\d{6}(\.\d+)?[+-]\d{2}:\d{2}$",
    }
    pattern = patterns.get(text)
    if pattern is not None:
        return f"regexp_matches({t}, '{pattern}')"
    raise SchemaError(
        f"Unknown test type {text!r}",
        hint="Use Boolean, Double, Integer, Numeric, Alphanumeric, String, XML, "
        "JSON, Date, Datetime, Datetime With Offset, Time, or Time With Offset.",
    )


def _function_sql(
    value: FunctionValue,
    schema: Schema,
    parameters: Mapping[str, Value] | None,
    *,
    null_on_error: bool = False,
    adjacency: AdjacencyWindow | None = None,
) -> str:
    from nineshift.engine.functions import get_function

    spec = get_function(value.name)
    template = spec.sql(null_on_error=null_on_error)
    if template is None:
        raise SchemaError(
            f"{spec.name} cannot be used in a condition",
            hint=spec.description or "Use it where a value can be assigned.",
        )
    args = [
        compile_value(
            a, schema, parameters=parameters, adjacency=adjacency
        )
        for a in value.args
    ]
    if len(args) < spec.min_args or (spec.max_args is not None and len(args) > spec.max_args):
        raise SchemaError(
            f"{spec.name} expects "
            + (
                f"{spec.min_args} argument(s)"
                if spec.max_args == spec.min_args
                else f"{spec.min_args} to {spec.max_args} arguments"
            ),
            hint=spec.description or "Check the function's arguments.",
        )
    if spec.name in ("Min", "Max"):
        fn = "least" if spec.name == "Min" else "greatest"
        return f"{fn}({', '.join(args)})"
    if spec.name in ("Concat", "ConcatWs"):
        # Variadic: emit every argument, not just the first. The SQL spelling
        # is the template's own function name (concat / concat_ws).
        fn = "concat_ws" if spec.name == "ConcatWs" else "concat"
        return f"{fn}({', '.join(args)})"
    padded = list(args)
    if spec.max_args is not None:
        padded.extend(["NULL"] * (spec.max_args - len(padded)))
    try:
        return template.format(*padded)
    except (IndexError, KeyError) as exc:  # pragma: no cover - registry bug guard
        raise SchemaError(f"Could not build SQL for {spec.name}") from exc


# -- Composite Expression ----------------------------------------------------
def parse_composite(text: str, clause_count: int) -> Condition:
    """Parse ``((1 AND 2) OR 3)`` into a condition tree.

    Clause numbers are 1-based in the text and 0-based in the tree. A number
    outside ``1..clause_count`` is a fixable error, not a silent drop.
    """
    tokens = _tokenize_composite(text)
    if not tokens:
        raise SchemaError(
            "Composite Expression is empty",
            hint="Write an expression such as (1 AND 2) OR 3.",
        )
    parser = _CompositeParser(tokens, clause_count)
    result = parser.parse_or()
    if parser.pos != len(tokens):
        raise SchemaError(
            f"Unexpected {tokens[parser.pos]!r} in Composite Expression",
            hint="Join clauses with AND / OR and use parentheses to group.",
        )
    return result


def _tokenize_composite(text: str) -> list[str]:
    return re.findall(r"\d+|[A-Za-z]+|[()]", text)


class _CompositeParser:
    def __init__(self, tokens: list[str], clause_count: int) -> None:
        self.tokens = tokens
        self.count = clause_count
        self.pos = 0

    def peek(self) -> str | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def take(self) -> str:
        token = self.tokens[self.pos]
        self.pos += 1
        return token

    def parse_or(self) -> Condition:
        parts = [self.parse_and()]
        while (self.peek() or "").upper() == "OR":
            self.take()
            parts.append(self.parse_and())
        return parts[0] if len(parts) == 1 else Or(tuple(parts))

    def parse_and(self) -> Condition:
        parts = [self.parse_not()]
        while (self.peek() or "").upper() == "AND":
            self.take()
            parts.append(self.parse_not())
        return parts[0] if len(parts) == 1 else And(tuple(parts))

    def parse_not(self) -> Condition:
        if (self.peek() or "").upper() == "NOT":
            self.take()
            return Not(self.parse_not())
        return self.parse_atom()

    def parse_atom(self) -> Condition:
        token = self.peek()
        if token is None:
            raise SchemaError(
                "Composite Expression ends early",
                hint="Add the missing clause number or parenthesis.",
            )
        if token == "(":
            self.take()
            inner = self.parse_or()
            if self.peek() != ")":
                raise SchemaError(
                    "Composite Expression has an unclosed parenthesis",
                    hint="Balance every '(' with a ')'.",
                )
            self.take()
            return inner
        if token.isdigit():
            self.take()
            number = int(token)
            if not 1 <= number <= self.count:
                raise SchemaError(
                    f"Composite Expression refers to clause {number}",
                    hint=f"The table has {self.count} clause(s), numbered from 1.",
                )
            return ClauseRef(number - 1)
        raise SchemaError(
            f"Unexpected {token!r} in Composite Expression",
            hint="Use clause numbers, AND / OR / NOT, and parentheses.",
        )


def to_composite(condition: Condition) -> str:
    """Render a condition tree as the numbered Composite Expression text."""
    counter = [0]

    def render(node: Condition) -> str:
        if isinstance(node, ClauseRef):
            return str(node.index + 1)
        if isinstance(node, Clause):
            counter[0] += 1
            return str(counter[0])
        if isinstance(node, Not):
            return f"NOT {render(node.child)}"
        if isinstance(node, And):
            return "(" + " AND ".join(render(c) for c in node.children) + ")"
        return "(" + " OR ".join(render(c) for c in node.children) + ")"

    return render(condition)


def clauses_in(condition: Condition) -> Iterable[Clause]:
    """Yield the raw :class:`Clause` leaves of a tree, in reading order."""
    if isinstance(condition, Clause):
        yield condition
    elif isinstance(condition, Not):
        yield from clauses_in(condition.child)
    elif isinstance(condition, (And, Or)):
        for child in condition.children:
            yield from clauses_in(child)
