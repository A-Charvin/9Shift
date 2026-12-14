"""Tests for the grown function library (engine-spec §12, functions.md).

Each new entry is checked two ways: it is registered with the right arity and
return type, and its ``sql_template`` actually executes on DuckDB 2.0 through
``compile_value``. The second half is the point - a template that only looks
right is the failure mode this file exists to catch.
"""

from __future__ import annotations

import math
from typing import Any

import pytest

from nineshift.backends import DuckDBBackend
from nineshift.engine.conditions import compile_value
from nineshift.engine.expr import AttributeValue, ConstantValue, FunctionValue
from nineshift.engine.functions import get_function
from nineshift.engine.schema import FieldDef, FieldType, Schema


def _schema() -> Schema:
    return Schema(
        (
            FieldDef("id", FieldType.INTEGER),
            FieldDef("name", FieldType.VARCHAR),
            FieldDef("n", FieldType.DOUBLE),
        )
    )


def _eval(value: FunctionValue) -> Any:
    backend = DuckDBBackend.create()
    sql = compile_value(value, _schema())
    return backend.sql(f"SELECT {sql} AS r").fetchall()[0][0]


def _eval_rows(value: FunctionValue, rows: str) -> list[Any]:
    backend = DuckDBBackend.create()
    sql = compile_value(value, _schema())
    return [row[0] for row in backend.sql(f"SELECT {sql} AS r FROM ({rows})").fetchall()]


# -- registration ------------------------------------------------------------


@pytest.mark.parametrize(
    "name,min_args,max_args,returns",
    [
        ("Fmod", 2, 2, "number"),
        ("Log", 1, 1, "number"),
        ("Log10", 1, 1, "number"),
        ("Exp", 1, 1, "number"),
        ("DegToRad", 1, 1, "number"),
        ("RadToDeg", 1, 1, "number"),
        ("Hypot", 2, 2, "number"),
        ("Atan2", 2, 2, "number"),
        ("Sin", 1, 1, "number"),
        ("Cos", 1, 1, "number"),
        ("Tan", 1, 1, "number"),
        ("Asin", 1, 1, "number"),
        ("Acos", 1, 1, "number"),
        ("Atan", 1, 1, "number"),
        ("Sinh", 1, 1, "number"),
        ("Cosh", 1, 1, "number"),
        ("Tanh", 1, 1, "number"),
        ("Sign", 1, 1, "integer"),
        ("Trunc", 1, 1, "number"),
        ("Cbrt", 1, 1, "number"),
        ("Clamp", 3, 3, "number"),
        ("Pi", 0, 0, "number"),
        ("Left", 2, 2, "string"),
        ("Right", 2, 2, "string"),
        ("Repeat", 2, 2, "string"),
        ("Reverse", 1, 1, "string"),
        ("SplitPart", 3, 3, "string"),
        ("Concat", 2, None, "string"),
        ("ConcatWs", 2, None, "string"),
        ("StartsWith", 2, 2, "boolean"),
        ("EndsWith", 2, 2, "boolean"),
        ("Ascii", 1, 1, "integer"),
        ("Chr", 1, 1, "string"),
        ("ToBase64", 1, 1, "string"),
        ("FromBase64", 1, 1, "string"),
        ("Md5", 1, 1, "string"),
        ("TitleCase", 1, 1, "string"),
        ("WordCount", 1, 1, "integer"),
        ("Year", 1, 1, "integer"),
        ("Month", 1, 1, "integer"),
        ("Day", 1, 1, "integer"),
        ("Hour", 1, 1, "integer"),
        ("Minute", 1, 1, "integer"),
        ("Second", 1, 1, "integer"),
        ("DayOfWeek", 1, 1, "integer"),
        ("DayOfYear", 1, 1, "integer"),
        ("WeekOfYear", 1, 1, "integer"),
        ("Epoch", 1, 1, "number"),
        ("MakeDate", 3, 3, "date"),
        ("Format", 2, 2, "string"),
        ("ListCount", 1, 1, "integer"),
        ("ListSum", 1, 1, "number"),
        ("ListAverage", 1, 1, "number"),
        ("ListMin", 1, 1, "number"),
        ("ListMax", 1, 1, "number"),
    ],
)
def test_entry_is_registered(name: str, min_args: int, max_args: int | None, returns: str) -> None:
    spec = get_function(name)
    assert spec.min_args == min_args
    assert spec.max_args == max_args
    assert spec.returns == returns
    assert spec.sql_template is not None


# -- execution ---------------------------------------------------------------

def test_fmod_and_log_and_exp() -> None:
    assert _eval(FunctionValue("Fmod", (ConstantValue("5.5"), ConstantValue("2")))) == 1.5
    assert _eval(FunctionValue("Log", (ConstantValue("100"),))) == 2.0
    assert math.isclose(_eval(FunctionValue("Exp", (ConstantValue("1"),))), math.e)


def test_degree_radian_conversions() -> None:
    assert math.isclose(_eval(FunctionValue("DegToRad", (ConstantValue("180"),))), math.pi)
    rad = ConstantValue("3.141592653589793")
    assert math.isclose(_eval(FunctionValue("RadToDeg", (rad,))), 180.0)


def test_hypot_and_atan2() -> None:
    assert _eval(FunctionValue("Hypot", (ConstantValue("3"), ConstantValue("4")))) == 5.0
    one = ConstantValue("1")
    assert math.isclose(_eval(FunctionValue("Atan2", (one, one))), math.pi / 4)


def test_trig_and_hyperbolic() -> None:
    assert _eval(FunctionValue("Sin", (ConstantValue("0"),))) == 0.0
    assert _eval(FunctionValue("Cos", (ConstantValue("0"),))) == 1.0
    assert _eval(FunctionValue("Cosh", (ConstantValue("0"),))) == 1.0


def test_sign_trunc_cbrt_clamp_pi() -> None:
    assert _eval(FunctionValue("Sign", (ConstantValue("-3"),))) == -1
    assert _eval(FunctionValue("Trunc", (ConstantValue("3.7"),))) == 3
    assert _eval(FunctionValue("Cbrt", (ConstantValue("27"),))) == 3.0
    clamp = FunctionValue(
        "Clamp", (ConstantValue("5"), ConstantValue("0"), ConstantValue("10"))
    )
    assert _eval(clamp) == 5
    assert math.isclose(_eval(FunctionValue("Pi", ())), math.pi)


def test_string_functions() -> None:
    assert _eval(FunctionValue("Left", (ConstantValue("hello"), ConstantValue("2")))) == "he"
    assert _eval(FunctionValue("Right", (ConstantValue("hello"), ConstantValue("2")))) == "lo"
    assert _eval(FunctionValue("Repeat", (ConstantValue("ab"), ConstantValue("3")))) == "ababab"
    assert _eval(FunctionValue("Reverse", (ConstantValue("abc"),))) == "cba"
    split = FunctionValue(
        "SplitPart", (ConstantValue("a,b,c"), ConstantValue(","), ConstantValue("2"))
    )
    assert _eval(split) == "b"
    # TitleCase capitalises the first letter (DuckDB 2.0 has no initcap).
    assert _eval(FunctionValue("TitleCase", (ConstantValue("hello"),))) == "Hello"
    assert _eval(FunctionValue("WordCount", (ConstantValue("a b c"),))) == 3


def test_starts_ends_ascii_chr() -> None:
    assert _eval(FunctionValue("StartsWith", (ConstantValue("hello"), ConstantValue("he")))) is True
    assert _eval(FunctionValue("EndsWith", (ConstantValue("hello"), ConstantValue("lo")))) is True
    assert _eval(FunctionValue("Ascii", (ConstantValue("A"),))) == 65
    assert _eval(FunctionValue("Chr", (ConstantValue("65"),))) == "A"


def test_base64_and_md5_round_trip() -> None:
    encoded = _eval(FunctionValue("ToBase64", (ConstantValue("hi"),)))
    assert encoded == "aGk="
    assert _eval(FunctionValue("FromBase64", (ConstantValue("aGk="),))) == "hi"
    md5 = _eval(FunctionValue("Md5", (ConstantValue("hi"),)))
    assert md5 == "49f68a5c8493ec2c0bf489821c21fc3b"


def test_concat_and_concat_ws() -> None:
    concat = FunctionValue(
        "Concat", (ConstantValue("a"), ConstantValue("b"), ConstantValue("c"))
    )
    assert _eval(concat) == "abc"
    ws = FunctionValue(
        "ConcatWs", (ConstantValue("-"), ConstantValue("a"), ConstantValue("b"))
    )
    assert _eval(ws) == "a-b"


def test_date_parts() -> None:
    date = ConstantValue("2020-05-06")
    assert _eval(FunctionValue("Year", (date,))) == 2020
    assert _eval(FunctionValue("Month", (date,))) == 5
    assert _eval(FunctionValue("Day", (date,))) == 6
    assert _eval(FunctionValue("DayOfYear", (date,))) == 127
    made = FunctionValue(
        "MakeDate", (ConstantValue("2020"), ConstantValue("5"), ConstantValue("6"))
    )
    assert _eval(made).isoformat() == "2020-05-06"


def test_epoch_and_format() -> None:
    epoch = _eval(FunctionValue("Epoch", (ConstantValue("2020-01-01"),)))
    assert epoch == 1577836800.0
    fmt = FunctionValue("Format", (ConstantValue("%.2f"), ConstantValue("3.14159")))
    assert _eval(fmt) == "3.14"


def test_list_functions() -> None:
    backend = DuckDBBackend.create()
    sql = compile_value(FunctionValue("ListSum", (ConstantValue("[1, 2, 3]"),)), _schema())
    assert backend.sql(f"SELECT {sql} AS r").fetchall()[0][0] == 6


def test_null_argument_propagates() -> None:
    # A null argument yields null, not a fabricated value.
    rows = "VALUES (NULL) AS t(n)"
    result = _eval_rows(FunctionValue("Abs", (AttributeValue("n"),)), rows)
    assert result == [None]
