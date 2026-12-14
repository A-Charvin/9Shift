"""``validate.attributes`` - the enforcement half of the attribute family.

The attribute nodes tag a type; this node **enforces** it. Each rule row names
one or more columns and a rule, so the table is many-to-many: one column may be
tested against any number of rules, and one rule may cover any number of columns.

Two things make this node different from a filter:

* **It reports instead of aborting.** Every row gets ``validation_message`` (the
  first rule that failed, in table order) and ``validation_messages`` (every
  failure, in the same order). Row order is therefore semantic, not cosmetic.
* **It routes.** Rows that pass every rule leave on ``passed``; the rest leave on
  ``failed`` with the messages attached, so a bad feature is routed rather than
  raised.

``unique`` is the one stateful rule: the first occurrence of a value passes and
later ones fail, which is a cross-feature dependency inside a per-row node.
"""

from __future__ import annotations

import re
from typing import Any, ClassVar

from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.node import Node, PortSpec
from nineshift.engine.nodes._sql import quote_ident
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError

__all__ = ["AttributeValidate", "MESSAGE_FIELD", "MESSAGES_FIELD"]

#: The scalar reporting column: the first rule that failed, in table order.
MESSAGE_FIELD = "validation_message"
#: The reporting column carrying every failure, in the same order.
MESSAGES_FIELD = "validation_messages"

_RULES = (
    "not_null",
    "has_value",
    "unique",
    "in_range",
    "in_list",
    "min_length",
    "max_length",
    "contains_regex",
    "is_integer",
    "is_numeric",
    "is_alphanumeric",
    "is_boolean",
)

#: Rules that need a configuration value.
_NEEDS_CONFIG = {"in_range", "in_list", "min_length", "max_length", "contains_regex"}

#: The boolean literals the reference accepts, in its order.
_BOOLEANS = ("true", "false", "1", "0", "yes", "no", "t", "f", "y", "n")

_INTEGER = re.compile(r"[+-]?\d+")
_NUMERIC = re.compile(r"[+-]?(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?")
_ALPHANUMERIC = re.compile(r"[0-9A-Za-z]+")


class _Rule:
    """One parsed rule row."""

    __slots__ = ("fields", "rule", "config")

    def __init__(self, fields: list[str], rule: str, config: str) -> None:
        self.fields = fields
        self.rule = rule
        self.config = config


class AttributeValidate(Node):
    type_id = "validate.attributes"
    display_name = "Validate Attributes"
    category = "validate"
    description = (
        "Test attributes against rules, route rows on the outcome, and report "
        "every failure on the row."
    )
    input_ports: ClassVar[dict[str, PortSpec]] = {"in": PortSpec("in", "Rows")}
    output_ports: ClassVar[dict[str, PortSpec]] = {
        "passed": PortSpec("passed", "Passed", geometry=True),
        "failed": PortSpec("failed", "Failed", geometry=True),
    }

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "rules": {
                    "type": "array",
                    "description": "The tests, applied in the order listed. A "
                    "column may appear in several rows; a row may name several "
                    "columns.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "fields": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "Columns the rule applies to.",
                            },
                            "rule": {
                                "type": "string",
                                "enum": list(_RULES),
                                "description": "The test to apply.",
                            },
                            "config": {
                                "type": "string",
                                "description": "Rule configuration: a range in "
                                "set notation, a comma list, a length, or a "
                                "regular expression.",
                            },
                        },
                        "required": ["fields", "rule"],
                        "additionalProperties": False,
                    },
                }
            },
            "required": ["rules"],
            "additionalProperties": False,
        }

    # -- param readers ----------------------------------------------------
    def _rules(self) -> tuple[_Rule, ...]:
        raw = self.params.get("rules")
        if not isinstance(raw, list) or not raw:
            raise SchemaError(
                f"{self.display_name} needs at least one rule",
                field="rules",
                hint="Add a row naming the columns and the test to apply.",
            )
        rules: list[_Rule] = []
        for index, item in enumerate(raw):
            if not isinstance(item, dict):
                raise SchemaError(
                    f"Rule {index + 1} is not a table row",
                    field="rules",
                    hint="Each row needs 'fields' and 'rule'.",
                )
            rules.append(self._rule(item, index))
        return tuple(rules)

    def _rule(self, item: dict[str, Any], index: int) -> _Rule:
        where = f" in rule {index + 1}"
        raw_fields = item.get("fields")
        fields = (
            [str(f).strip() for f in raw_fields if str(f).strip()]
            if isinstance(raw_fields, list)
            else []
        )
        if not fields:
            raise SchemaError(
                f"Rule {index + 1} names no columns{where}",
                field="fields",
                hint="List the columns the rule applies to.",
            )
        rule = str(item.get("rule", "")).strip()
        if rule not in _RULES:
            raise SchemaError(
                f"Unknown rule {rule!r}{where}",
                field="rule",
                hint=f"Use one of: {', '.join(_RULES)}.",
            )
        config = str(item.get("config", "") or "").strip()
        if rule in _NEEDS_CONFIG and not config:
            raise SchemaError(
                f"The {rule!r} rule needs a configuration{where}",
                field="config",
                hint=_config_hint(rule),
            )
        return _Rule(fields, rule, config)

    # -- schema -----------------------------------------------------------
    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        if "in" not in input_schemas:
            raise SchemaError(
                f"{self.display_name} has no input connected",
                hint="Connect an upstream node to this node's input port.",
            )
        in_schema = input_schemas["in"]
        rules = self._rules()
        for rule in rules:
            for name in rule.fields:
                if not in_schema.has_field(name):
                    from nineshift.engine.expr import suggest_field

                    suggestion = suggest_field(name, in_schema.field_names())
                    raise SchemaError(
                        f"Column {name!r} is not in the incoming table",
                        field="fields",
                        hint=(
                            f"Did you mean {suggestion.upper()}?"
                            if suggestion is not None
                            else "Available fields: " + ", ".join(in_schema.field_names())
                        ),
                    )
        out = Schema(
            fields=(
                *in_schema.fields,
                FieldDef(MESSAGE_FIELD, FieldType.VARCHAR),
                FieldDef(MESSAGES_FIELD, FieldType.VARCHAR),
            ),
            geometry_field=in_schema.geometry_field,
            crs=in_schema.crs,
            row_count=in_schema.row_count,
            provenance={**in_schema.provenance, "source": self.type_id},
        )
        return {"passed": out, "failed": out}

    # -- execution --------------------------------------------------------
    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        src = inputs["in"]
        out_schema = self.infer_schema({"in": src.schema})["passed"]
        rules = self._rules()

        with registered({"in": src}) as aliases:
            alias = aliases["in"]
            names = src.schema.field_names()
            helpers: list[str] = []
            messages: list[str] = []
            predicates: list[str] = []

            for index, rule in enumerate(rules):
                for name in rule.fields:
                    column = quote_ident(name)
                    helper = f"_u{index}"
                    helpers.append(f"{self._unique_sql(column)} AS {helper}")
                    ok = self._predicate(rule, column, helper if rule.rule == "unique" else None)
                    predicates.append(ok)
                    messages.append(
                        f"CASE WHEN NOT ({ok}) THEN "
                        f"{_lit(f'{rule.rule} failed on {name}')} END"
                    )

            inner = ", ".join([*[quote_ident(n) for n in names], *helpers])
            joined = ", ".join(messages) if messages else "NULL"
            # DuckDB 2.0 wants the `lambda x, i: ...` spelling, not the arrow.
            message_sql = (
                f"array_to_string(list_filter([{joined}], lambda x, i: x IS NOT NULL), '; ')"
            )
            first_sql = (
                f"coalesce({', '.join(messages)})" if messages else "NULL"
            )
            condition = "(" + " AND ".join(predicates) + ")" if predicates else "TRUE"

            base = f"SELECT {inner} FROM {alias}"
            # Explicit columns: the helper columns must not reach the output.
            projection = ", ".join(
                [
                    *[quote_ident(n) for n in names],
                    f"{first_sql} AS {quote_ident(MESSAGE_FIELD)}",
                    f"{message_sql} AS {quote_ident(MESSAGES_FIELD)}",
                ]
            )
            passed = src.sql(f"SELECT {projection} FROM ({base}) WHERE {condition}")
            failed = src.sql(f"SELECT {projection} FROM ({base}) WHERE NOT ({condition})")

        def _table(rel: Any) -> FeatureTable:
            return FeatureTable(
                relation=rel,
                schema=out_schema,
                connection=src.connection,
                crs=src.crs,
                geometry_field=src.geometry_field,
                provenance={"source": self.type_id},
            )

        return {"passed": _table(passed), "failed": _table(failed)}

    def _unique_sql(self, column: str) -> str:
        """The first occurrence of a value is the one that passes."""
        return f"row_number() OVER (PARTITION BY {column}) - 1"

    def _predicate(self, rule: _Rule, column: str, helper: str | None) -> str:
        text = f"CAST({column} AS VARCHAR)"
        trimmed = f"trim({text})"
        lowered = f"lower({trimmed})"
        if rule.rule == "not_null":
            return f"({column} IS NOT NULL)"
        if rule.rule == "has_value":
            return f"({column} IS NOT NULL AND {text} <> '')"
        if rule.rule == "unique":
            assert helper is not None
            return f"({helper} = 0)"
        if rule.rule == "in_range":
            return self._range_sql(column, rule.config)
        if rule.rule == "in_list":
            items = ", ".join(_lit(item.strip()) for item in rule.config.split(","))
            return f"({text} IN ({items}))"
        if rule.rule == "min_length":
            return f"(length({text}) >= {int(rule.config)})"
        if rule.rule == "max_length":
            return f"(length({text}) <= {int(rule.config)})"
        if rule.rule == "contains_regex":
            return f"regexp_matches({text}, {_lit(rule.config)})"
        if rule.rule == "is_integer":
            return f"({column} IS NOT NULL AND regexp_matches({trimmed}, {_lit(_INTEGER.pattern)}))"
        if rule.rule == "is_numeric":
            return f"({column} IS NOT NULL AND regexp_matches({trimmed}, {_lit(_NUMERIC.pattern)}))"
        if rule.rule == "is_alphanumeric":
            return (
                f"({column} IS NOT NULL AND {text} <> '' AND "
                f"regexp_matches({text}, {_lit(_ALPHANUMERIC.pattern)}))"
            )
        if rule.rule == "is_boolean":
            literals = ", ".join(_lit(v) for v in _BOOLEANS)
            return f"({column} IS NOT NULL AND {lowered} IN ({literals}))"
        raise SchemaError(  # pragma: no cover - _RULES guards this
            f"The {rule.rule!r} rule is not implemented",
            hint="Pick one of the listed rules.",
        )

    def _range_sql(self, column: str, config: str) -> str:
        """Set notation: ``[1,9]`` closed, ``(1,9)`` open, blank = unbounded."""
        match = re.fullmatch(r"([\[(])([^,]*),([^\])]*)([\])])", config)
        if match is None:
            raise SchemaError(
                f"Could not read the range {config!r}",
                field="config",
                hint="Use set notation, e.g. [1,9], (1,9], (1,), or [,9].",
            )
        low_open, low, high, high_open = match.groups()
        parts: list[str] = []
        if low.strip():
            parts.append(
                f"{column} > {low.strip()}" if low_open == "(" else f"{column} >= {low.strip()}"
            )
        if high.strip():
            parts.append(
                f"{column} < {high.strip()}"
                if high_open == ")"
                else f"{column} <= {high.strip()}"
            )
        return "(" + " AND ".join(parts) + ")" if parts else "TRUE"


def _lit(text: str) -> str:
    """A SQL string literal."""
    return "'" + text.replace("'", "''") + "'"


def _config_hint(rule: str) -> str:
    if rule == "in_range":
        return "Use set notation, e.g. [1,9] or (0,100]."
    if rule == "in_list":
        return "List the allowed values separated by commas."
    if rule in ("min_length", "max_length"):
        return "Give a whole number of characters."
    return "Give the RE2 pattern the value must match."
