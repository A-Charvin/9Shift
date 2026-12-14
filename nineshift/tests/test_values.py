"""Tests for the value union and the three runtime states."""

from __future__ import annotations

import pytest

from nineshift.engine.expr import (
    UNRESOLVED,
    AttributeValue,
    CellState,
    ConditionalValue,
    ConstantValue,
    ExpressionValue,
    FunctionValue,
    NoActionValue,
    NullValue,
    ParameterValue,
    Value,
    ValueKind,
    cell_state,
    collapse_for_comparison,
    iter_references,
    parse_text_value,
    parse_value,
    value_from_json,
    value_to_json,
)
from nineshift.engine.schema import SchemaError


def test_every_kind_round_trips() -> None:
    values: list[Value] = [
        ConstantValue("Smith"),
        ExpressionValue("(@Value(TaxBand) * @Area())/$(AssessedValue)"),
        AttributeValue("LATITUDE"),
        ParameterValue("Tolerance"),
        FunctionValue("Count", (AttributeValue("lineCounter"),)),
        ConditionalValue(),
        NullValue(),
        NoActionValue(),
    ]
    assert {v.kind for v in values} == set(ValueKind)
    for value in values:
        assert value_from_json(value_to_json(value)) == value


def test_attribute_offset_round_trips() -> None:
    value = AttributeValue("LATITUDE", -2)
    restored = value_from_json(value_to_json(value))
    assert restored == value
    assert value_to_json(value)["offset"] == -2
    assert "offset" not in value_to_json(AttributeValue("LATITUDE"))


def test_parse_explicit_reference_forms() -> None:
    assert parse_text_value("@Value(LATITUDE)") == AttributeValue("LATITUDE")
    assert parse_text_value("$(Tolerance)") == ParameterValue("Tolerance")
    assert parse_text_value("feature[-1].LATITUDE") == AttributeValue("LATITUDE", -1)
    assert parse_text_value("feature[+2].LATITUDE") == AttributeValue("LATITUDE", 2)
    assert parse_text_value("@Count(lineCounter)") == FunctionValue(
        "Count", (AttributeValue("lineCounter"),)
    )


def test_parse_function_arguments_and_quotes() -> None:
    parsed = parse_text_value('@Trim(Hello World!,"Hed!")')
    assert parsed == FunctionValue(
        "Trim", (ConstantValue("Hello World!"), ConstantValue("Hed!"))
    )


def test_parse_quoted_comma_argument() -> None:
    parsed = parse_text_value('@Format(value,"%.2f, units")')
    assert isinstance(parsed, FunctionValue)
    assert parsed.args[1] == ConstantValue("%.2f, units")


def test_parse_plain_text_is_constant() -> None:
    assert parse_text_value("Smith") == ConstantValue("Smith")
    assert parse_text_value("") == ConstantValue("")


def test_parse_value_none_and_scalars() -> None:
    assert parse_value(None) == NullValue()
    assert parse_value(True) == ConstantValue("true")
    assert parse_value(42) == ConstantValue("42")
    existing = ConstantValue("x")
    assert parse_value(existing) is existing


def test_iter_references_scans_expression_text() -> None:
    refs = list(
        iter_references('"B = @Value(B) and " + $(Suffix) + "feature[-1].NAME"')
    )
    assert refs == [
        AttributeValue("B"),
        ParameterValue("Suffix"),
        AttributeValue("NAME", -1),
    ]


def test_three_states_are_distinct() -> None:
    assert cell_state(False, "anything") is CellState.MISSING
    assert cell_state(True, None) is CellState.NULL
    assert cell_state(True, "") is CellState.EMPTY
    assert cell_state(True, "x") is CellState.VALUE
    assert cell_state(True, UNRESOLVED) is CellState.UNRESOLVED


def test_comparison_collapses_missing_null_and_empty() -> None:
    for state in (CellState.MISSING, CellState.NULL, CellState.EMPTY):
        assert collapse_for_comparison(state, "ignored") == ""
    assert collapse_for_comparison(CellState.VALUE, "x") == "x"
    assert collapse_for_comparison(CellState.UNRESOLVED) == ""


def test_conditional_value_serializes_conditions() -> None:
    from nineshift.engine.conditions import Clause, Operator

    value = ConditionalValue(
        ((Clause(AttributeValue("STATE"), Operator.EQ, ConstantValue("MN")), ConstantValue("a")),),
        ConstantValue("b"),
    )
    restored = value_from_json(value_to_json(value))
    assert restored == value


def test_unknown_function_reference_is_not_a_literal() -> None:
    # @<name> in a string is always a function, never a literal. Parsing keeps
    # it as a call; the registry is what rejects an unknown name.
    assert isinstance(parse_text_value("@NoSuchFunction()"), FunctionValue)


def test_bad_serialized_value_is_refused() -> None:
    with pytest.raises(ValueError):
        value_from_json({"nope": 1})


def test_no_action_and_unbound_parameter_are_configuration_errors() -> None:
    from nineshift.engine.conditions import compile_value
    from nineshift.engine.schema import Schema

    with pytest.raises(SchemaError):
        compile_value(NoActionValue(), Schema())
    with pytest.raises(SchemaError):
        compile_value(ParameterValue("x"), Schema())
    with pytest.raises(SchemaError):
        compile_value(AttributeValue("missing"), Schema())
