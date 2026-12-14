"""Tests for the condition IR, its SQL compilation, and the null-collapse rule."""

from __future__ import annotations

import math

import pytest

from nineshift.backends.duckdb_backend import DuckDBBackend
from nineshift.engine.conditions import (
    And,
    Clause,
    ClauseRef,
    ComparisonMode,
    CompiledCondition,
    Not,
    Operator,
    Or,
    compile_case,
    compile_condition,
    compile_value,
    condition_from_json,
    condition_to_json,
    parse_composite,
    to_composite,
    validate_clause,
)
from nineshift.engine.expr import (
    AttributeValue,
    ConditionalValue,
    ConstantValue,
    FunctionValue,
    ParameterValue,
)
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError


def _schema() -> Schema:
    return Schema(
        (
            FieldDef("id", FieldType.INTEGER),
            FieldDef("name", FieldType.VARCHAR),
            FieldDef("n", FieldType.DOUBLE),
            FieldDef("note", FieldType.VARCHAR),
        )
    )


def _eval(condition: Clause, *, mode: ComparisonMode = ComparisonMode.AUTOMATIC) -> list[bool]:
    compiled = compile_condition(condition, _schema(), mode=mode)
    return _eval_sql(compiled)


def _eval_sql(compiled: CompiledCondition | str) -> list[bool]:
    predicate = compiled.predicate if isinstance(compiled, CompiledCondition) else compiled
    backend = DuckDBBackend.create()
    rows = (
        "VALUES (1, 'abcd', 10.0, NULL), "
        "(2, 'bc', 9.0, ''), "
        "(3, 'ABCD', 400000.0, 'x'), "
        "(4, 'a-b', NULL, ' ') "
        "AS t(id, name, n, note)"
    )
    result = backend.sql(f"SELECT {predicate} AS r FROM (SELECT * FROM ({rows}))")
    return [bool(row[0]) for row in result.fetchall()]


def test_div_by_zero_is_infinite_by_default_and_null_when_opted_out() -> None:
    schema = _schema()
    div = FunctionValue("Div", (AttributeValue("n"), ConstantValue("0")))
    backend = DuckDBBackend.create()
    rows = "VALUES (1.0), (NULL) AS t(n)"
    default = backend.sql(f"SELECT {compile_value(div, schema)} AS r FROM ({rows})").fetchall()
    opted_out = backend.sql(
        f"SELECT {compile_value(div, schema, null_on_error=True)} AS r FROM ({rows})"
    ).fetchall()
    assert default[0][0] == float("inf")
    assert opted_out[0][0] is None
    assert opted_out[1][0] is None


def test_sqrt_of_a_negative_is_nan_by_default() -> None:
    schema = _schema()
    sqrt = FunctionValue("Sqrt", (ConstantValue("-1"),))
    backend = DuckDBBackend.create()
    default = backend.sql(f"SELECT {compile_value(sqrt, schema)} AS r").fetchall()
    opted_out = backend.sql(
        f"SELECT {compile_value(sqrt, schema, null_on_error=True)} AS r"
    ).fetchall()
    assert math.isnan(default[0][0])
    assert opted_out[0][0] is None


def test_automatic_uses_numbers_when_both_sides_are_numeric() -> None:
    # '400000' and 400000 in the reference's own example compare numerically.
    clause = Clause(ConstantValue("4E5"), Operator.EQ, ConstantValue("400000"))
    assert _eval(clause) == [True] * 4


def test_automatic_falls_back_to_lexical_comparison() -> None:
    clause = Clause(ConstantValue("A"), Operator.LT, ConstantValue("B"))
    assert _eval(clause) == [True] * 4


def test_case_sensitive_and_insensitive_string_modes() -> None:
    clause = Clause(AttributeValue("name"), Operator.EQ, ConstantValue("abcd"))
    assert _eval(clause, mode=ComparisonMode.CASE_SENSITIVE) == [True, False, False, False]
    assert _eval(clause, mode=ComparisonMode.CASE_INSENSITIVE) == [True, False, True, False]


def test_null_and_empty_collapse_to_empty_string_for_comparison() -> None:
    # note is NULL on row 1 and '' on row 2; both equal '' and both order first.
    equals_empty = Clause(AttributeValue("note"), Operator.EQ, ConstantValue(""))
    assert _eval(equals_empty) == [True, True, False, False]
    less_than_x = Clause(AttributeValue("note"), Operator.LT, ConstantValue("x"))
    assert _eval(less_than_x) == [True, True, False, True]


def test_missing_field_is_not_an_error_for_existence_tests() -> None:
    absent = Clause(AttributeValue("gone"), Operator.IS_MISSING)
    assert _eval(absent) == [True, True, True, True]
    assert _eval(Clause(AttributeValue("gone"), Operator.IS_NULL)) == [False] * 4
    assert _eval(Clause(AttributeValue("gone"), Operator.HAS_VALUE)) == [False] * 4


def test_existence_tests_keep_the_three_states_distinct() -> None:
    assert _eval(Clause(AttributeValue("note"), Operator.IS_NULL)) == [True, False, False, False]
    assert _eval(Clause(AttributeValue("note"), Operator.IS_EMPTY)) == [False, True, False, False]
    assert _eval(Clause(AttributeValue("note"), Operator.HAS_VALUE)) == [
        False,
        False,
        True,
        True,
    ]


def test_in_range_set_notation_and_open_sides() -> None:
    inclusive = Clause(AttributeValue("id"), Operator.IN_RANGE, ConstantValue("[1,2]"))
    assert _eval(inclusive) == [True, True, False, False]
    exclusive = Clause(AttributeValue("id"), Operator.IN_RANGE, ConstantValue("(1,3)"))
    assert _eval(exclusive) == [False, True, False, False]
    open_low = Clause(AttributeValue("id"), Operator.IN_RANGE, ConstantValue("[,1]"))
    assert _eval(open_low) == [True, False, False, False]
    open_high = Clause(AttributeValue("id"), Operator.IN_RANGE, ConstantValue("(3,)"))
    assert _eval(open_high) == [False, False, False, True]


def test_in_list_mixes_values_and_ranges_and_quoted_hyphens() -> None:
    clause = Clause(AttributeValue("id"), Operator.IN, ConstantValue("1,3-4"))
    assert _eval(clause) == [True, False, True, True]
    quoted = Clause(AttributeValue("name"), Operator.IN, ConstantValue('"a-b",bc'))
    assert _eval(quoted) == [False, True, False, True]


def test_like_uses_percent_and_is_case_insensitive_in_automatic() -> None:
    assert _eval(Clause(AttributeValue("name"), Operator.LIKE, ConstantValue("%bc%"))) == [
        True,
        True,
        True,
        False,
    ]
    assert _eval(
        Clause(
            AttributeValue("name"),
            Operator.LIKE,
            ConstantValue("%BC%"),
            ComparisonMode.CASE_SENSITIVE,
        )
    ) == [False, False, True, False]


def test_contains_begins_and_ends() -> None:
    assert _eval(Clause(AttributeValue("name"), Operator.CONTAINS, ConstantValue("BC"))) == [
        True,
        True,
        True,
        False,
    ]
    assert _eval(
        Clause(AttributeValue("name"), Operator.BEGINS_WITH, ConstantValue("ab"))
    ) == [True, False, True, False]
    assert _eval(Clause(AttributeValue("name"), Operator.ENDS_WITH, ConstantValue("D"))) == [
        True,
        False,
        True,
        False,
    ]


def test_contains_regex_uses_re2_functions() -> None:
    assert _eval(
        Clause(AttributeValue("name"), Operator.CONTAINS_REGEX, ConstantValue(r"\d"))
    ) == [False, False, False, False]
    assert _eval(
        Clause(AttributeValue("name"), Operator.CONTAINS_REGEX, ConstantValue("b"))
    ) == [True, True, False, True]


def test_type_is_tests() -> None:
    assert _eval(Clause(AttributeValue("id"), Operator.TYPE_IS, ConstantValue("Integer"))) == [
        True
    ] * 4
    assert _eval(Clause(AttributeValue("name"), Operator.TYPE_IS, ConstantValue("Numeric"))) == [
        False,
        False,
        False,
        False,
    ]
    assert _eval(
        Clause(AttributeValue("name"), Operator.TYPE_IS, ConstantValue("Alphanumeric"))
    ) == [True, True, True, False]


def test_date_time_falls_back_to_text_and_reports_a_warning() -> None:
    clause = Clause(AttributeValue("name"), Operator.LT, ConstantValue("b"))
    compiled = compile_condition(clause, _schema(), mode=ComparisonMode.DATE_TIME)
    assert compiled.warnings is not None
    assert "Date/Time comparison fell back" in compiled.warnings
    assert _eval(clause, mode=ComparisonMode.DATE_TIME) == [True, False, True, True]


def test_composite_expression_parses_and_renders() -> None:
    clauses = [
        Clause(AttributeValue("id"), Operator.GT, ConstantValue("1")),
        Clause(AttributeValue("name"), Operator.EQ, ConstantValue("abcd")),
        Clause(AttributeValue("n"), Operator.LT, ConstantValue("100")),
    ]
    tree = parse_composite("((1 AND 2) OR 3)", 3)
    assert tree == Or(
        (
            And((ClauseRef(0), ClauseRef(1))),
            ClauseRef(2),
        )
    )
    assert to_composite(tree) == "((1 AND 2) OR 3)"
    assert _eval_sql(compile_condition(tree, _schema(), clauses=clauses)) == [
        True,
        True,
        False,
        True,
    ]


def test_composite_number_out_of_range_is_fixable_error() -> None:
    with pytest.raises(SchemaError) as exc:
        parse_composite("1 AND 4", 3)
    assert "clause 4" in exc.value.message
    assert exc.value.hint is not None


def test_composite_balanced_parentheses_required() -> None:
    with pytest.raises(SchemaError):
        parse_composite("(1 AND 2", 2)


def test_condition_json_round_trip() -> None:
    tree = Not(Or((ClauseRef(0), Clause(AttributeValue("x"), Operator.IS_NULL))))
    assert condition_from_json(condition_to_json(tree)) == tree


def test_conditional_value_compiles_to_case_when() -> None:
    value = ConditionalValue(
        (
            (
                Clause(AttributeValue("id"), Operator.EQ, ConstantValue("1")),
                ConstantValue("one"),
            ),
        ),
        ConstantValue("other"),
    )
    compiled = compile_case(value, _schema())
    assert compiled.sql.startswith("CASE WHEN")
    assert _eval_sql(f"({compiled.sql}) = 'one'") == [True, False, False, False]


def test_function_calls_compile_through_the_registry() -> None:
    value = FunctionValue("UpperCase", (AttributeValue("name"),))
    assert compile_value(value, _schema()) == "upper(\"name\")"
    trim = FunctionValue("Trim", (AttributeValue("name"),))
    assert "COALESCE" in compile_value(trim, _schema())


def test_parameter_references_must_be_bound() -> None:
    schema = _schema()
    with pytest.raises(SchemaError):
        compile_value(ParameterValue("Tolerance"), schema)
    sql = compile_value(
        ParameterValue("Tolerance"), schema, parameters={"Tolerance": ConstantValue("5")}
    )
    assert sql == "5"


def test_adjacent_reference_needs_the_window() -> None:
    with pytest.raises(SchemaError) as exc:
        compile_value(AttributeValue("name", -1), _schema())
    assert "Adjacent" in exc.value.message


def test_clause_constraints_are_enforced() -> None:
    with pytest.raises(SchemaError):
        validate_clause(
            Clause(AttributeValue("id"), Operator.IN_RANGE, ConstantValue("[1,2]")),
            table_mode=ComparisonMode.CASE_SENSITIVE,
        )
    with pytest.raises(SchemaError):
        validate_clause(
            Clause(AttributeValue("name"), Operator.LIKE, ConstantValue("%a%")),
            table_mode=ComparisonMode.NUMERIC,
        )
    with pytest.raises(SchemaError):
        validate_clause(Clause(ConstantValue("x"), Operator.IS_NULL))
    with pytest.raises(SchemaError):
        validate_clause(Clause(AttributeValue("name"), Operator.LIKE))


def test_contains_regex_refuses_lookahead_at_compile() -> None:
    clause = Clause(
        AttributeValue("name"), Operator.CONTAINS_REGEX, ConstantValue("(?=a)b")
    )
    with pytest.raises(SchemaError):
        compile_condition(clause, _schema())


def test_contains_regex_refuses_backreference_at_compile() -> None:
    clause = Clause(
        AttributeValue("name"), Operator.CONTAINS_REGEX, ConstantValue("(a)\\1")
    )
    with pytest.raises(SchemaError):
        compile_condition(clause, _schema())


def test_contains_regex_accepts_supported_pattern() -> None:
    clause = Clause(
        AttributeValue("name"), Operator.CONTAINS_REGEX, ConstantValue("(?i)^[a-m]+$")
    )
    compile_condition(clause, _schema())  # must not raise
    literal = Clause(
        AttributeValue("name"), Operator.CONTAINS_REGEX, ConstantValue("[(?=]")
    )
    compile_condition(literal, _schema())  # class contents are literals
