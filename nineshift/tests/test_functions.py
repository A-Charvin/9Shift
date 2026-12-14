"""Tests for the function registry and the pinned regex dialect."""

from __future__ import annotations

import pytest

from nineshift.engine.functions import (
    REGEX_DIALECT,
    REGEX_SUPPORTED,
    REGEX_UNSUPPORTED,
    FunctionContext,
    FunctionSpec,
    get_function,
    register_function,
)
from nineshift.engine.schema import SchemaError


def test_lookup_is_case_insensitive() -> None:
    assert get_function("uppercase").name == "UpperCase"
    assert get_function("UPPERCASE").name == "UpperCase"


def test_unknown_function_has_a_fixable_hint() -> None:
    with pytest.raises(SchemaError) as exc:
        get_function("UpperCasee")
    assert "Did you mean @UpperCase?" == exc.value.hint
    with pytest.raises(SchemaError) as exc2:
        get_function("zzzzzz")
    assert exc2.value.hint is not None
    assert "Known functions" in exc2.value.hint


def test_contexts_distinguish_the_three_surfaces() -> None:
    assert get_function("UpperCase").context is FunctionContext.VALUE
    assert get_function("XValue").context is FunctionContext.FEATURE_MUTATING
    assert get_function("CurrentAttribute").context is FunctionContext.ASSIGNABLE_ONLY


def test_stateful_and_terminating_flags() -> None:
    count = get_function("Count")
    assert count.stateful is True
    assert not count.terminating
    abort = get_function("Abort")
    assert abort.terminating is True


def test_regex_dialect_is_re2_and_documents_its_subset() -> None:
    assert REGEX_DIALECT == "re2"
    assert any("look" in item for item in REGEX_UNSUPPORTED)
    assert any("alternation" in item for item in REGEX_SUPPORTED)
    # Backreferences in the pattern are the vendor/PCRE habit RE2 forbids.
    assert any("backreferences" in item for item in REGEX_UNSUPPORTED)


def test_numeric_edge_cases_follow_the_reference_and_can_opt_out() -> None:
    # Spec default: div by zero is infinity, sqrt of a negative is NaN, which
    # is also what DuckDB does natively.
    div = get_function("Div")
    assert div.sql() == "(({0}) / ({1}))"
    assert "THEN NULL" in (div.sql(null_on_error=True) or "")
    sqrt = get_function("Sqrt")
    assert sqrt.sql() == "sqrt({0})"
    assert "THEN NULL" in (sqrt.sql(null_on_error=True) or "")


def test_a_function_without_a_variant_ignores_the_opt_out() -> None:
    assert get_function("Abs").null_on_error_template is None
    assert get_function("Abs").sql(null_on_error=True) == "abs({0})"


def test_new_functions_can_be_registered() -> None:
    spec = FunctionSpec("Shout", 1, 1, returns="string", sql_template="upper({0}) || '!'")
    register_function(spec)
    try:
        assert get_function("shout") is spec
    finally:
        from nineshift.engine.functions import REGISTRY

        del REGISTRY["SHOUT"]
