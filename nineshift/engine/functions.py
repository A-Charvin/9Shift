"""The function registry (engine-spec §12).

One registry, two surfaces: the expression syntax (``@Name(...)``) and, later,
nodes that expose the same operation as a form. Entries carry a **context**
flag because some functions produce a value, some mutate the feature, and some
are only valid where their result is assigned to an attribute.

Regex is **RE2**, the dialect DuckDB actually executes. The editor documents the
subset here so it can never offer syntax the engine will reject.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from nineshift.engine.expr import suggest_field
from nineshift.engine.schema import SchemaError

__all__ = [
    "REGEX_DIALECT",
    "REGEX_SUPPORTED",
    "REGEX_UNSUPPORTED",
    "FunctionContext",
    "FunctionSpec",
    "REGISTRY",
    "unsupported_regex_construct",
    "describe_functions",
    "get_function",
    "register_function",
]


class FunctionContext(StrEnum):
    """Where a function call is legal."""

    VALUE = "value"  # produces a value
    FEATURE_MUTATING = "feature_mutating"  # changes the feature as a side effect
    ASSIGNABLE_ONLY = "assignable_only"  # only where the result is assigned


@dataclass(frozen=True)
class FunctionSpec:
    """One registry entry."""

    name: str
    min_args: int
    max_args: int | None  # None = unbounded
    context: FunctionContext = FunctionContext.VALUE
    returns: str = "any"
    description: str = ""
    #: SQL template using ``{0}``, ``{1}`` … or ``None`` when the function has
    #: no portable SQL form (feature mutators, stateful counters, assignables).
    sql_template: str | None = None
    #: Alternative template for a node that opts out of the reference's numeric
    #: edge-case results. ``Div`` by zero and ``Sqrt`` of a negative yield
    #: infinity and NaN by default, exactly as the reference does and as DuckDB
    #: already behaves; a node that would rather not propagate those sets
    #: ``null_on_error`` and gets null plus an expression warning instead.
    null_on_error_template: str | None = None
    stateful: bool = False
    terminating: bool = False

    def sql(self, *, null_on_error: bool = False) -> str | None:
        """The SQL template, honouring the caller's edge-case choice."""
        if null_on_error and self.null_on_error_template is not None:
            return self.null_on_error_template
        return self.sql_template

    def describe(self) -> dict[str, object]:
        """Serializable description for the function surface (the node form).

        The expression surface is ``@Name(...)``; this is the same entry as data
        so a UI can render a form (argument count, return type, context) without
        importing the registry. ``sql_template`` is included because it is the
        portable condition form a node compiles to.
        """
        return {
            "name": self.name,
            "min_args": self.min_args,
            "max_args": self.max_args,
            "context": self.context.value,
            "returns": self.returns,
            "description": self.description,
            "stateful": self.stateful,
            "terminating": self.terminating,
            "has_sql": self.sql_template is not None,
        }


REGISTRY: dict[str, FunctionSpec] = {}


def register_function(spec: FunctionSpec) -> FunctionSpec:
    """Add or replace a registry entry (name is case-insensitive)."""
    REGISTRY[spec.name.upper()] = spec
    return spec


def get_function(name: str) -> FunctionSpec:
    """Look up a function by name, with a fixable hint when it is unknown."""
    key = name.upper()
    if key in REGISTRY:
        return REGISTRY[key]
    canonical = [spec.name for spec in REGISTRY.values()]
    suggestion = suggest_field(name, canonical)
    hint = (
        f"Did you mean @{suggestion}?"
        if suggestion is not None
        else "Known functions: " + ", ".join(sorted(canonical))
    )
    raise SchemaError(f"Unknown function @{name}", field="function", hint=hint)


def describe_functions() -> list[dict[str, object]]:
    """Serializable descriptions of every registered function (the node surface).

    Sorted by name so the payload is stable. This is the second surface of the
    one registry: the expression surface is ``@Name(...)``, this is the same
    entries as data for a form or a ``GET /functions`` endpoint.
    """
    return [REGISTRY[key].describe() for key in sorted(REGISTRY)]


# -- regex dialect -----------------------------------------------------------
REGEX_DIALECT = "re2"

#: Constructs the editor may offer, because DuckDB executes them.
REGEX_SUPPORTED: tuple[str, ...] = (
    "literal characters",
    "concatenation",
    "alternation |",
    "quantifiers * + ? {n} {n,} {n,m}",
    "groups ( ) and non-capturing (?: )",
    "character classes [abc] [^abc] and ranges [a-z]",
    "anchors ^ $ \\b \\B",
    "escapes \\d \\w \\s \\D \\W \\S",
    "inline flags (?i) (?m) (?s)",
)

#: The reference documents these in its regex editor. RE2 does not support
#: them, so the 9Shift editor must refuse them rather than let a node emit a
#: pattern the engine cannot run.
REGEX_UNSUPPORTED: tuple[str, ...] = (
    "look-ahead (?=...) and look-behind (?<=...)",
    "backreferences inside the pattern (\\1)",
    "atomic groups (?>...)",
    "conditional patterns (?()|)",
)


def unsupported_regex_construct(pattern: str) -> str | None:
    """The first RE2-unsupported construct in ``pattern``, named, or None.

    A pure string scan, so callers can refuse a pattern at configuration time
    (engine-spec §15 decision 2) instead of discovering at run time that the
    dialect cannot execute it. Character classes and escaped literals are
    left alone: ``[(?=]`` matches those characters literally and is fine.
    """
    index = 0
    class_start: int | None = None  # index of '[' while inside a class
    while index < len(pattern):
        char = pattern[index]
        if char == "\\":
            following = pattern[index + 1] if index + 1 < len(pattern) else ""
            if class_start is None and following in "123456789":
                return "a backreference (\\1) inside the pattern"
            index += 2
            continue
        if char == "[" and class_start is None:
            class_start = index
        elif char == "]" and class_start is not None:
            # A ']' immediately after '[' or '[^' is a literal, not the close.
            after = class_start + 1
            if after < len(pattern) and pattern[after] == "^":
                after += 1
            if index != after:
                class_start = None
        elif char == "(" and class_start is None:
            tail = pattern[index + 1 : index + 4]
            if tail.startswith(("?=", "?!")):
                return "look-ahead (?=...) / (?!...)"
            if tail.startswith(("?<=", "?<!")):
                return "look-behind (?<=...) / (?<!...)"
            if tail.startswith("?>"):
                return "an atomic group (?>...)"
            if tail.startswith("?("):
                return "a conditional pattern (?()|)"
        index += 1
    return None

# -- the starter library -----------------------------------------------------
# Names follow the reference's function library. This is deliberately a
# starter set: the registry mechanism is what Wave 1 lands, and entries grow
# with the nodes that need them. ``sql_template`` is the portable condition
# form; the expression evaluator will use the same entries.
for _spec in (
    FunctionSpec("Abs", 1, 1, returns="number", sql_template="abs({0})",
                 description="Absolute value."),
    FunctionSpec("Add", 2, 2, returns="number", sql_template="(({0}) + ({1}))",
                 description="Sum of two values."),
    FunctionSpec("Sub", 2, 2, returns="number", sql_template="(({0}) - ({1}))",
                 description="Difference of two values."),
    FunctionSpec("Mult", 2, 2, returns="number", sql_template="(({0}) * ({1}))",
                 description="Product of two values."),
    FunctionSpec("Div", 2, 2, returns="number",
                 sql_template="(({0}) / ({1}))",
                 null_on_error_template="CASE WHEN ({1}) = 0 THEN NULL "
                 "ELSE (({0}) / ({1})) END",
                 description="Quotient; division by zero yields infinity, or "
                 "null plus a warning when the node opts out."),
    FunctionSpec("Sqrt", 1, 1, returns="number", sql_template="sqrt({0})",
                 null_on_error_template="CASE WHEN ({0}) < 0 THEN NULL "
                 "ELSE sqrt({0}) END",
                 description="Square root; a negative argument yields NaN, or "
                 "null plus a warning when the node opts out."),
    FunctionSpec("Pow", 2, 2, returns="number", sql_template="pow({0}, {1})",
                 description="Power."),
    FunctionSpec("Round", 1, 2, returns="number",
                 sql_template="round({0}, COALESCE({1}, 0))",
                 description="Round to the given number of decimal places."),
    FunctionSpec("Ceil", 1, 1, returns="integer", sql_template="ceil({0})",
                 description="Smallest integer not less than the value."),
    FunctionSpec("Floor", 1, 1, returns="integer", sql_template="floor({0})",
                 description="Largest integer not greater than the value."),
    FunctionSpec("Min", 1, None, returns="number", sql_template="least({0})",
                 description="Smallest of the arguments."),
    FunctionSpec("Max", 1, None, returns="number", sql_template="greatest({0})",
                 description="Largest of the arguments."),
    FunctionSpec("StringLength", 1, 1, returns="integer", sql_template="length({0})",
                 description="Number of characters."),
    FunctionSpec("UpperCase", 1, 1, returns="string", sql_template="upper({0})",
                 description="Convert to upper case."),
    FunctionSpec("LowerCase", 1, 1, returns="string", sql_template="lower({0})",
                 description="Convert to lower case."),
    FunctionSpec("Trim", 1, 2, returns="string",
                 sql_template="trim({0}, COALESCE({1}, ' '))",
                 description="Remove characters from both ends."),
    FunctionSpec("TrimLeft", 1, 2, returns="string",
                 sql_template="ltrim({0}, COALESCE({1}, ' '))",
                 description="Remove characters from the start."),
    FunctionSpec("TrimRight", 1, 2, returns="string",
                 sql_template="rtrim({0}, COALESCE({1}, ' '))",
                 description="Remove characters from the end."),
    FunctionSpec("Substring", 2, 3, returns="string",
                 sql_template="CASE WHEN {2} IS NULL THEN substr({0}, {1}) "
                 "ELSE substr({0}, {1}, {2}) END",
                 description="Substring from a 1-based start, optionally limited in length."),
    FunctionSpec("FindString", 2, 3, returns="integer",
                 sql_template="strpos({0}, {1})",
                 description="Position of one string inside another; 0 when absent."),
    FunctionSpec("ReplaceString", 3, 3, returns="string",
                 sql_template="replace({0}, {1}, {2})",
                 description="Replace literal text."),
    FunctionSpec("ReplaceRegularExpression", 3, 3, returns="string",
                 sql_template="regexp_replace({0}, {1}, {2})",
                 description="Replace text matching an RE2 pattern; \\1 backreferences."),
    FunctionSpec("ConvertEncoding", 2, 2, context=FunctionContext.VALUE,
                 returns="string",
                 description="Re-encode text; supported by the string nodes."),
    # Feature functions ------------------------------------------------------
    FunctionSpec("Value", 1, 1, returns="any", sql_template="{0}",
                 description="The value of an attribute reference."),
    FunctionSpec("Count", 0, 3, returns="integer", stateful=True,
                 description="Return and increment a per-domain counter."),
    FunctionSpec("Abort", 0, 1, returns="never", terminating=True,
                 description="Stop the run with the given message."),
    FunctionSpec("UUID", 0, 3, returns="string",
                 description="Generate a UUID; GLOBAL_ID gives the brace-wrapped form."),
    FunctionSpec("XValue", 0, 1, context=FunctionContext.FEATURE_MUTATING,
                 returns="number",
                 description="Get the first x, or set x when called with an argument."),
    FunctionSpec("YValue", 0, 1, context=FunctionContext.FEATURE_MUTATING,
                 returns="number",
                 description="Get the first y, or set y when called with an argument."),
    FunctionSpec("ZValue", 0, 1, context=FunctionContext.FEATURE_MUTATING,
                 returns="number",
                 description="Get the first z, or set z on every coordinate."),
    FunctionSpec("Dimension", 0, 1, context=FunctionContext.FEATURE_MUTATING,
                 returns="integer",
                 description="Get the geometry dimension, or force it with an argument."),
    FunctionSpec("CurrentAttribute", 0, 0, context=FunctionContext.ASSIGNABLE_ONLY,
                 returns="string",
                 description="The name of the attribute the result is assigned to."),
    # -- math (continued) -----------------------------------------------------
    FunctionSpec("Fmod", 2, 2, returns="number", sql_template="fmod({0}, {1})",
                 description="Floating-point remainder; fmod(x,0) is NaN."),
    FunctionSpec("Log", 1, 1, returns="number", sql_template="log({0})",
                 description="Natural logarithm."),
    FunctionSpec("Log10", 1, 1, returns="number", sql_template="log10({0})",
                 description="Base-10 logarithm."),
    FunctionSpec("Exp", 1, 1, returns="number", sql_template="exp({0})",
                 description="e raised to the power of the argument."),
    FunctionSpec("DegToRad", 1, 1, returns="number", sql_template="radians({0})",
                 description="Convert degrees to radians."),
    FunctionSpec("RadToDeg", 1, 1, returns="number", sql_template="degrees({0})",
                 description="Convert radians to degrees."),
    FunctionSpec("Hypot", 2, 2, returns="number",
                 sql_template="sqrt(({0})*({0}) + ({1})*({1}))",
                 description="Length of the hypotenuse; sqrt(x^2 + y^2)."),
    FunctionSpec("Atan2", 2, 2, returns="number", sql_template="atan2({0}, {1})",
                 description="Two-argument arctangent."),
    FunctionSpec("Sin", 1, 1, returns="number", sql_template="sin({0})",
                 description="Sine of an angle in radians."),
    FunctionSpec("Cos", 1, 1, returns="number", sql_template="cos({0})",
                 description="Cosine of an angle in radians."),
    FunctionSpec("Tan", 1, 1, returns="number", sql_template="tan({0})",
                 description="Tangent of an angle in radians."),
    FunctionSpec("Asin", 1, 1, returns="number", sql_template="asin({0})",
                 description="Arcsine, in radians."),
    FunctionSpec("Acos", 1, 1, returns="number", sql_template="acos({0})",
                 description="Arccosine, in radians."),
    FunctionSpec("Atan", 1, 1, returns="number", sql_template="atan({0})",
                 description="Arctangent, in radians."),
    FunctionSpec("Sinh", 1, 1, returns="number", sql_template="sinh({0})",
                 description="Hyperbolic sine."),
    FunctionSpec("Cosh", 1, 1, returns="number", sql_template="cosh({0})",
                 description="Hyperbolic cosine."),
    FunctionSpec("Tanh", 1, 1, returns="number", sql_template="tanh({0})",
                 description="Hyperbolic tangent."),
    FunctionSpec("Sign", 1, 1, returns="integer", sql_template="sign({0})",
                 description="-1, 0, or 1 depending on the sign of the argument."),
    FunctionSpec("Trunc", 1, 1, returns="number", sql_template="trunc({0})",
                 description="Truncate toward zero."),
    FunctionSpec("Cbrt", 1, 1, returns="number", sql_template="cbrt({0})",
                 description="Cube root."),
    FunctionSpec("Clamp", 3, 3, returns="number",
                 sql_template="greatest(least({0}, {2}), {1})",
                 description="Constrain a value to [min, max]."),
    FunctionSpec("Pi", 0, 0, returns="number", sql_template="pi()",
                 description="The constant pi."),
    # -- string (continued) ---------------------------------------------------
    FunctionSpec("Left", 2, 2, returns="string", sql_template="left({0}, {1})",
                 description="The leftmost N characters."),
    FunctionSpec("Right", 2, 2, returns="string", sql_template="right({0}, {1})",
                 description="The rightmost N characters."),
    FunctionSpec("Repeat", 2, 2, returns="string", sql_template="repeat({0}, {1})",
                 description="Repeat a string N times."),
    FunctionSpec("Reverse", 1, 1, returns="string", sql_template="reverse({0})",
                 description="Reverse the characters of a string."),
    FunctionSpec("SplitPart", 3, 3, returns="string",
                 sql_template="split_part({0}, {1}, {2})",
                 description="The Nth part of a string split on a separator (1-based)."),
    FunctionSpec("Concat", 2, None, returns="string",
                 sql_template="concat({0})",
                 description="Concatenate values; null arguments are skipped."),
    FunctionSpec("ConcatWs", 2, None, returns="string",
                 sql_template="concat_ws({0})",
                 description="Concatenate values with a separator; nulls skipped."),
    FunctionSpec("StartsWith", 2, 2, returns="boolean",
                 sql_template="starts_with({0}, {1})",
                 description="True when a string begins with the given prefix."),
    FunctionSpec("EndsWith", 2, 2, returns="boolean",
                 sql_template="ends_with({0}, {1})",
                 description="True when a string ends with the given suffix."),
    FunctionSpec("Ascii", 1, 1, returns="integer", sql_template="ascii({0})",
                 description="Code point of the first character."),
    FunctionSpec("Chr", 1, 1, returns="string", sql_template="chr({0})",
                 description="Character for a code point."),
    FunctionSpec("ToBase64", 1, 1, returns="string",
                 sql_template="to_base64(({0})::BLOB)",
                 description="Base64-encode text."),
    FunctionSpec("FromBase64", 1, 1, returns="string",
                 sql_template="from_base64({0})::VARCHAR",
                 description="Decode Base64 text."),
    FunctionSpec("Md5", 1, 1, returns="string", sql_template="md5({0})",
                 description="MD5 hash of a value, as hex text."),
    FunctionSpec("TitleCase", 1, 1, returns="string",
                 sql_template="upper(substr({0}, 1, 1)) || substr({0}, 2)",
                 description="Capitalise the first letter of a string."),
    FunctionSpec("WordCount", 1, 1, returns="integer",
                 sql_template="len(string_split(trim({0}), ' '))",
                 description="Number of whitespace-separated words."),
    # -- date/time ------------------------------------------------------------
    FunctionSpec("Year", 1, 1, returns="integer", sql_template="year(({0})::DATE)",
                 description="Year of a date or timestamp."),
    FunctionSpec("Month", 1, 1, returns="integer", sql_template="month(({0})::DATE)",
                 description="Month of a date or timestamp."),
    FunctionSpec("Day", 1, 1, returns="integer", sql_template="day(({0})::DATE)",
                 description="Day of a date or timestamp."),
    FunctionSpec("Hour", 1, 1, returns="integer",
                 sql_template="hour(({0})::TIMESTAMP)",
                 description="Hour of a timestamp."),
    FunctionSpec("Minute", 1, 1, returns="integer",
                 sql_template="minute(({0})::TIMESTAMP)",
                 description="Minute of a timestamp."),
    FunctionSpec("Second", 1, 1, returns="integer",
                 sql_template="second(({0})::TIMESTAMP)",
                 description="Second of a timestamp."),
    FunctionSpec("DayOfWeek", 1, 1, returns="integer",
                 sql_template="dayofweek(({0})::DATE)",
                 description="Day of week (0=Sunday)."),
    FunctionSpec("DayOfYear", 1, 1, returns="integer",
                 sql_template="dayofyear(({0})::DATE)",
                 description="Day of year."),
    FunctionSpec("WeekOfYear", 1, 1, returns="integer",
                 sql_template="weekofyear(({0})::DATE)",
                 description="ISO week of year."),
    FunctionSpec("Epoch", 1, 1, returns="number",
                 sql_template="epoch(({0})::TIMESTAMP)",
                 description="Seconds since the Unix epoch."),
    FunctionSpec("MakeDate", 3, 3, returns="date",
                 sql_template="make_date(({0})::INTEGER, ({1})::INTEGER, ({2})::INTEGER)",
                 description="Build a date from year, month, day."),
    FunctionSpec("Format", 2, 2, returns="string",
                 sql_template="printf({0}, {1})",
                 description="Format a value with a printf-style pattern (%.2f)."),
    # -- list -----------------------------------------------------------------
    FunctionSpec("ListCount", 1, 1, returns="integer", sql_template="len({0})",
                 description="Number of elements in a list."),
    FunctionSpec("ListSum", 1, 1, returns="number",
                 sql_template="list_sum(({0})::DOUBLE[])",
                 description="Sum of a list's elements."),
    FunctionSpec("ListAverage", 1, 1, returns="number",
                 sql_template="list_avg(({0})::DOUBLE[])",
                 description="Average of a list's elements."),
    FunctionSpec("ListMin", 1, 1, returns="number",
                 sql_template="list_min(({0})::DOUBLE[])",
                 description="Smallest element of a list."),
    FunctionSpec("ListMax", 1, 1, returns="number",
                 sql_template="list_max(({0})::DOUBLE[])",
                 description="Largest element of a list."),
):
    register_function(_spec)

del _spec
