"""Tests for the function-registry node surface (engine-spec §12).

One registry, two surfaces: the expression surface is ``@Name(...)`` (covered by
``test_functions``/``test_conditions``); this file pins the *node* surface - the
serializable ``describe()`` payload, the ``describe_functions()`` list, the
``GET /functions`` endpoint, and the CLI command - so the two can never drift.
"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from nineshift.api.main import app
from nineshift.cli import app as cli_app
from nineshift.engine.functions import (
    FunctionContext,
    describe_functions,
    get_function,
)

client = TestClient(app)


def test_describe_carries_the_signature_and_context() -> None:
    described = get_function("UpperCase").describe()
    assert described["name"] == "UpperCase"
    assert described["min_args"] == 1
    assert described["max_args"] == 1
    assert described["context"] == FunctionContext.VALUE.value
    assert described["returns"] == "string"
    assert described["has_sql"] is True


def test_describe_marks_stateful_and_terminating_entries() -> None:
    by_name = {d["name"]: d for d in describe_functions()}
    assert by_name["Count"]["stateful"] is True
    assert by_name["Abort"]["terminating"] is True
    assert by_name["UpperCase"]["has_sql"] is True
    # A function with no portable SQL form reports that honestly.
    assert by_name["CurrentAttribute"]["has_sql"] is False


def test_describe_functions_is_sorted_and_complete() -> None:
    described = describe_functions()
    names = [str(d["name"]) for d in described]
    lowered = [n.lower() for n in names]
    assert lowered == sorted(lowered)
    assert {"Abs", "Div", "UpperCase", "Count", "Abort"} <= set(names)


def test_functions_endpoint_returns_the_same_payload() -> None:
    resp = client.get("/functions")
    assert resp.status_code == 200
    body = resp.json()
    assert "functions" in body
    names = {f["name"] for f in body["functions"]}
    assert {"Abs", "Div", "UpperCase"} <= names
    # The endpoint and the registry function agree.
    assert body["functions"] == json.loads(json.dumps(describe_functions()))


def test_cli_functions_command_lists_the_registry() -> None:
    result = CliRunner().invoke(cli_app, ["functions"])
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    names = {entry["name"] for entry in payload}
    assert "UpperCase" in names
