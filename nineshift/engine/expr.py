"""Expression validation and field-name suggestions.

Expressions are validated DuckDB SQL - we do *not* build a parser. ``sqlglot``
parses the expression, we check that every column reference exists in the
incoming ``Schema``, and on failure we raise a ``SchemaError`` carrying a
"did you mean" hint. The same validator backs both ``infer_schema`` (the UI's
red/green light) and ``run`` (actual execution), so they can never disagree
(brief §2.4).
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, ClassVar, TypeAlias, cast

import sqlglot
from sqlglot import exp

from nineshift.engine.schema import Schema, SchemaError

__all__ = [
    "UNRESOLVED",
    "AttributeValue",
    "CellState",
    "ConditionalValue",
    "ConstantValue",
    "ExpressionValue",
    "FunctionValue",
    "NoActionValue",
    "NullValue",
    "ParameterValue",
    "Unresolved",
    "Value",
    "ValueKind",
    "cell_state",
    "collapse_for_comparison",
    "iter_references",
    "parse_value",
    "value_from_json",
    "value_to_json",
    "suggest_field",
    "validate_expression",
]


# ===========================================================================
# Value model - a parameter value is a discriminated union, not a scalar.
# ===========================================================================


class ValueKind(StrEnum):
    """The eight value kinds a parameter slot may hold (engine-spec §2)."""

    CONSTANT = "constant"
    EXPRESSION = "expression"
    ATTRIBUTE = "attribute"
    CONDITIONAL = "conditional"
    PARAMETER = "parameter"
    FUNCTION = "function"
    NULL = "null"
    NO_ACTION = "no_action"


@dataclass(frozen=True)
class ConstantValue:
    """A typed literal, stored as text (the editor's own payload)."""

    value: str
    kind: ClassVar[ValueKind] = ValueKind.CONSTANT


@dataclass(frozen=True)
class ExpressionValue:
    """Source text evaluated by the engine at run time."""

    source: str
    kind: ClassVar[ValueKind] = ValueKind.EXPRESSION


@dataclass(frozen=True)
class AttributeValue:
    """A reference to a field on the current or an adjacent feature.

    ``offset`` is ``0`` for the current feature, negative for a prior feature
    (``feature[-1].Attr``) and positive for a subsequent one
    (``feature[+2].Attr``). Adjacent references are compiled only when the
    adjacent-feature window is enabled (engine-spec §11).
    """

    name: str
    offset: int = 0
    kind: ClassVar[ValueKind] = ValueKind.ATTRIBUTE


@dataclass(frozen=True)
class ParameterValue:
    """A user-parameter reference written ``$(Name)``."""

    name: str
    kind: ClassVar[ValueKind] = ValueKind.PARAMETER


@dataclass(frozen=True)
class FunctionValue:
    """A function-registry call: ``@Name(arg, ...)``."""

    name: str
    args: tuple[Value, ...] = ()
    kind: ClassVar[ValueKind] = ValueKind.FUNCTION


@dataclass(frozen=True)
class NullValue:
    """An explicit null: set the target to null."""

    kind: ClassVar[ValueKind] = ValueKind.NULL


@dataclass(frozen=True)
class NoActionValue:
    """Leave the target untouched (distinct from null)."""

    kind: ClassVar[ValueKind] = ValueKind.NO_ACTION


@dataclass(frozen=True)
class ConditionalValue:
    """A condition table: ``If cond then value ... else fallback``.

    ``branches`` pairs a condition (an object from
    :mod:`nineshift.engine.conditions`) with the value it produces. The first
    matching branch wins, exactly as the table reads top-down.
    """

    branches: tuple[tuple[Any, Value], ...] = ()
    else_value: Value = field(default_factory=NullValue)
    kind: ClassVar[ValueKind] = ValueKind.CONDITIONAL


Value: TypeAlias = (
    ConstantValue
    | ExpressionValue
    | AttributeValue
    | ParameterValue
    | FunctionValue
    | ConditionalValue
    | NullValue
    | NoActionValue
)

_VALUE_CLASSES = (
    ConstantValue,
    ExpressionValue,
    AttributeValue,
    ParameterValue,
    FunctionValue,
    ConditionalValue,
    NullValue,
    NoActionValue,
)


# -- the runtime unresolved marker ------------------------------------------
@dataclass(frozen=True)
class Unresolved:
    """A value that could not be resolved (adjacent/dynamic-schema paths only).

    This is deliberately **not** a value kind: a parameter never stores it.
    It exists so the adjacent-feature and dynamic-schema readers can say "this
    reference had no value here" without pretending it is null or empty.
    """

    reason: str
    name: str | None = None


UNRESOLVED = Unresolved("unresolved")


class CellState(StrEnum):
    """The runtime state of one cell (engine-spec §3).

    ``missing`` is a schema fact (the field is absent); ``null`` and ``empty``
    are row values. ``unresolved`` is the marker above.
    """

    MISSING = "missing"
    NULL = "null"
    EMPTY = "empty"
    VALUE = "value"
    UNRESOLVED = "unresolved"


def cell_state(present: bool, value: Any) -> CellState:
    """Classify one cell, keeping missing, null, and empty distinct.

    ``present`` is whether the field exists on the feature at all; a relational
    row is missing a field only when the schema does not declare it.
    """
    if not present:
        return CellState.MISSING
    if isinstance(value, Unresolved):
        return CellState.UNRESOLVED
    if value is None:
        return CellState.NULL
    if isinstance(value, str) and value == "":
        return CellState.EMPTY
    return CellState.VALUE


def collapse_for_comparison(state: CellState, value: str = "") -> str:
    """The comparison form of a state (engine-spec §3).

    Missing, null, and empty all evaluate to the empty string, which is why
    they order before every non-empty value. Existence tests must not use this.
    """
    if state in (
        CellState.MISSING,
        CellState.NULL,
        CellState.EMPTY,
        CellState.UNRESOLVED,
    ):
        return ""
    return value


def is_literal(value: Value) -> bool:
    """True for values that need no evaluation (constant / null / no-action)."""
    return isinstance(value, (ConstantValue, NullValue, NoActionValue))


# -- serialization -----------------------------------------------------------
def value_to_json(value: Value) -> dict[str, Any]:
    """Serialize a value to a JSON-safe dict, tagged with its kind."""
    if isinstance(value, ConstantValue):
        return {"kind": value.kind.value, "value": value.value}
    if isinstance(value, ExpressionValue):
        return {"kind": value.kind.value, "source": value.source}
    if isinstance(value, AttributeValue):
        out: dict[str, Any] = {"kind": value.kind.value, "name": value.name}
        if value.offset:
            out["offset"] = value.offset
        return out
    if isinstance(value, ParameterValue):
        return {"kind": value.kind.value, "name": value.name}
    if isinstance(value, FunctionValue):
        return {
            "kind": value.kind.value,
            "name": value.name,
            "args": [value_to_json(a) for a in value.args],
        }
    if isinstance(value, ConditionalValue):
        from nineshift.engine.conditions import condition_to_json

        return {
            "kind": value.kind.value,
            "branches": [
                {"condition": condition_to_json(cond), "value": value_to_json(v)}
                for cond, v in value.branches
            ],
            "else": value_to_json(value.else_value),
        }
    if isinstance(value, NullValue):
        return {"kind": value.kind.value}
    if isinstance(value, NoActionValue):
        return {"kind": value.kind.value}
    raise TypeError(f"Not a parameter value: {value!r}")


def value_from_json(obj: dict[str, Any]) -> Value:
    """Parse the dict produced by :func:`value_to_json`."""
    if not isinstance(obj, dict) or "kind" not in obj:
        raise ValueError(f"Not a serialized parameter value: {obj!r}")
    kind = ValueKind(str(obj["kind"]))
    if kind is ValueKind.CONSTANT:
        return ConstantValue(str(obj.get("value", "")))
    if kind is ValueKind.EXPRESSION:
        return ExpressionValue(str(obj.get("source", "")))
    if kind is ValueKind.ATTRIBUTE:
        return AttributeValue(str(obj.get("name", "")), int(obj.get("offset", 0)))
    if kind is ValueKind.PARAMETER:
        return ParameterValue(str(obj.get("name", "")))
    if kind is ValueKind.FUNCTION:
        raw_args = obj.get("args") or []
        return FunctionValue(
            str(obj.get("name", "")),
            tuple(value_from_json(a) for a in raw_args),
        )
    if kind is ValueKind.CONDITIONAL:
        from nineshift.engine.conditions import condition_from_json

        branches = tuple(
            (condition_from_json(b["condition"]), value_from_json(b["value"]))
            for b in (obj.get("branches") or [])
        )
        return ConditionalValue(branches, value_from_json(obj.get("else", {"kind": "null"})))
    if kind is ValueKind.NULL:
        return NullValue()
    return NoActionValue()


# -- parsing the reference's expression syntax -------------------------------
_ADJACENT = re.compile(r"^feature\[\s*([+-]?\d+)\s*\]\.(.+)$")
_PARAMETER = re.compile(r"^\$\(\s*([^()]+?)\s*\)$")
_CALL = re.compile(r"^@([A-Za-z_][A-Za-z0-9_]*)\s*\((.*)\)$", re.DOTALL)
_NUMBER = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

_REF_SCAN = re.compile(
    r"@Value\(\s*([^()]+?)\s*\)"
    r"|\$\(\s*([^()]+?)\s*\)"
    r"|feature\[\s*([+-]?\d+)\s*\]\.([A-Za-z_][A-Za-z0-9_]*)"
)


def parse_value(raw: Any) -> Value:
    """Coerce a JSON-ish parameter into a :data:`Value`.

    ``None`` becomes an explicit null; an already-built value passes through;
    a serialized dict is decoded; every other scalar is treated as a constant.
    """
    if isinstance(raw, _VALUE_CLASSES):
        return raw
    if raw is None:
        return NullValue()
    if isinstance(raw, dict):
        return value_from_json(raw)
    if isinstance(raw, bool):
        return ConstantValue("true" if raw else "false")
    return parse_text_value(str(raw))


def parse_text_value(text: str) -> Value:
    """Parse one of the reference's textual reference forms.

    Recognised whole-string forms:

    * ``@Value(Attr)`` / ``feature[-1].Attr`` / ``feature[+2].Attr``
    * ``$(Param)``
    * ``@Function(args)``

    Anything else is a **constant**. A bare attribute reference is never
    inferred from text - use :class:`AttributeValue` or ``@Value(Attr)``, which
    is exactly the reference's disambiguation.
    """
    stripped = text.strip()
    adjacent = _ADJACENT.match(stripped)
    if adjacent:
        return AttributeValue(adjacent.group(2), int(adjacent.group(1)))

    value_ref = re.match(r"^@Value\s*\((.*)\)$", stripped, re.DOTALL)
    if value_ref:
        inner = value_ref.group(1).strip()
        nested = _ADJACENT.match(inner)
        if nested:
            return AttributeValue(nested.group(2), int(nested.group(1)))
        return AttributeValue(inner)

    parameter = _PARAMETER.match(stripped)
    if parameter:
        return ParameterValue(parameter.group(1))

    call = _parse_function_call(stripped)
    if call is not None:
        return call

    return ConstantValue(text)


def _parse_function_call(text: str) -> FunctionValue | None:
    match = _CALL.match(text)
    if not match:
        return None
    name, raw_args = match.group(1), match.group(2)
    return FunctionValue(name, tuple(_parse_argument(a) for a in _split_args(raw_args)))


def _split_args(raw: str) -> list[str]:
    """Split a call's argument list on top-level commas (quotes survive)."""
    if not raw.strip():
        return []
    args: list[str] = []
    current: list[str] = []
    depth = 0
    quoted = False
    escaped = False
    for char in raw:
        if escaped:
            current.append(char)
            escaped = False
            continue
        if char == "\\" and quoted:
            current.append(char)
            escaped = True
            continue
        if char == '"':
            quoted = not quoted
            current.append(char)
            continue
        if not quoted:
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
            elif char == "," and depth == 0:
                args.append("".join(current).strip())
                current = []
                continue
        current.append(char)
    if current:
        args.append("".join(current).strip())
    return args


def _parse_argument(token: str) -> Value:
    """Interpret one function argument.

    A quoted token is a constant (inner ``\\"`` unescaped). A bare token that
    is one of the explicit reference forms is parsed as such. A bare identifier
    is an attribute reference - the reference's own example is
    ``@Count(lineCounter)``. Numbers and anything else are constants.
    """
    if len(token) >= 2 and token[0] == '"' and token[-1] == '"':
        return ConstantValue(token[1:-1].replace('\\"', '"'))
    parsed = parse_text_value(token)
    if not isinstance(parsed, ConstantValue):
        return parsed
    if _NUMBER.match(token):
        return ConstantValue(token)
    if _IDENT.match(token):
        return AttributeValue(token)
    return ConstantValue(token)


def iter_references(text: str) -> Iterator[Value]:
    """Yield the explicit references embedded in an expression's source text.

    Covers ``@Value(Attr)``, ``$(Param)`` and ``feature[±n].Attr``. Function
    calls with nested parentheses are parsed by :func:`parse_text_value` when
    they are the whole value; this scanner is for editor highlighting and
    dependency checks.
    """
    for match in _REF_SCAN.finditer(text):
        value_ref, parameter, offset, name = match.groups()
        if value_ref is not None:
            yield AttributeValue(value_ref.strip())
        elif parameter is not None:
            yield ParameterValue(parameter)
        else:
            yield AttributeValue(name, int(offset))


def suggest_field(bad_name: str, candidates: list[str], cutoff: float = 0.6) -> str | None:
    """Return the closest candidate to ``bad_name``, or ``None``.

    Uses edit-distance matching (brief §1), case-insensitively, falling back to
    an exact case-insensitive match before the fuzzy pass.
    """
    if not candidates:
        return None
    # Exact case-insensitive match wins outright.
    lowered = bad_name.lower()
    for c in candidates:
        if c.lower() == lowered:
            return c
    matches = difflib.get_close_matches(bad_name, candidates, n=1, cutoff=cutoff)
    if matches:
        return matches[0]
    # Case-insensitive fuzzy retry.
    ci_map = {c.lower(): c for c in candidates}
    ci_matches = difflib.get_close_matches(lowered, list(ci_map.keys()), n=1, cutoff=cutoff)
    if ci_matches:
        return ci_map[ci_matches[0]]
    return None


def _format_hint(bad: str, candidates: list[str]) -> str | None:
    suggestion = suggest_field(bad, candidates)
    if suggestion is None:
        return None
    return f"Did you mean {suggestion.upper()}?"


def validate_expression(expr: str, schema: Schema) -> exp.Expression:
    """Parse ``expr`` and assert every column reference exists in ``schema``.

    Returns the parsed sqlglot AST (handy for callers that want to inspect it).
    Raises :class:`SchemaError` with a ``hint`` on syntax errors or unknown
    field references.
    """
    if expr is None or not str(expr).strip():
        raise SchemaError(
            "Expression is empty",
            hint="Enter a SQL expression, e.g. STATE = 'MN'.",
        )

    try:
        tree = sqlglot.parse_one(expr, read="duckdb")
    except sqlglot.errors.ParseError as exc:
        detail = ""
        if exc.errors:
            first = exc.errors[0]
            detail = str(first.get("message", first)) if isinstance(first, dict) else str(first)
        if not detail:
            detail = str(exc).splitlines()[0]
        raise SchemaError(
            f"Could not parse expression: {detail}",
            hint="Check the syntax - quotes, parentheses, and operators.",
        ) from exc

    candidates = schema.field_names()

    # Star expansion and similar constructs reference the whole row; skip.
    if isinstance(tree, exp.Star):
        return cast(exp.Expression, tree)

    unknown: list[str] = []
    for column in tree.find_all(exp.Column):
        name = column.name
        if not name:  # pragma: no cover - defensive
            continue
        if not schema.has_field(name):
            if name not in unknown:
                unknown.append(name)

    if unknown:
        _raise_unknown(unknown[0], candidates)

    return cast(exp.Expression, tree)


def _raise_unknown(bad: str, candidates: list[str]) -> None:
    """Build and raise the unknown-field ``SchemaError`` (kept separate for clarity).

    Always raises; annotated ``-> None`` per the ``NoReturn``-style convention.
    """
    hint = _format_hint(bad, candidates)
    field_list = ", ".join(sorted(candidates))
    raise SchemaError(
        f"Unknown field {bad!r} in expression (available: {field_list})",
        field=bad,
        hint=hint,
    )
