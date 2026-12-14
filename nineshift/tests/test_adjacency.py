"""Tests for the adjacent-feature window (engine-spec §11).

The window is a contract between three things that must agree:

* the node's configuration (bounds, order, unresolved policy),
* the expression compiler that turns ``feature[±n].Attr`` into a window, and
* the observed rows after the node runs.

These tests pin all three, including the sequential-visibility rule: an edit made
by an earlier table row is visible to a later row that reads that feature.
"""

from __future__ import annotations

import pytest

from nineshift.backends import DuckDBBackend
from nineshift.engine.adjacency import (
    AdjacencyWindow,
    PerformanceLevel,
    UnresolvedPolicy,
    adjacency_from_params,
)
from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes.attribute_manage import AttributeManage
from nineshift.engine.peek_cache import clear_peek_cache
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError


@pytest.fixture(autouse=True)
def _clear_peek() -> None:
    clear_peek_cache()


def _src() -> FeatureTable:
    backend = DuckDBBackend.create()
    rel = backend.sql(
        "SELECT * FROM (VALUES "
        "(1, 'a', '10', 10), "
        "(2, 'b', '', 20), "
        "(3, 'c', NULL, 30), "
        "(4, 'd', '40', 40)"
        ") AS t(id, label, text, num)"
    )
    return FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema(
            (
                FieldDef("id", FieldType.BIGINT),
                FieldDef("label", FieldType.VARCHAR),
                FieldDef("text", FieldType.VARCHAR),
                FieldDef("num", FieldType.BIGINT),
            )
        ),
        backend=backend,
    )


def _rows(table: FeatureTable) -> list[dict[str, object]]:
    typed: list[dict[str, object]] = table.to_arrow().to_pylist()
    return typed


def _adjacent(
    *,
    prior: int = 0,
    subsequent: int = 0,
    order_by: str | None = "id",
    policy: str = "no_substitution",
    default: object | None = None,
    direction: str = "asc",
) -> dict[str, object]:
    block: dict[str, object] = {
        "enabled": True,
        "prior": prior,
        "subsequent": subsequent,
        "unresolved_policy": policy,
        "order_direction": direction,
    }
    if order_by is not None:
        block["order_by"] = order_by
    if default is not None:
        block["default_value"] = default
    return block


def _compile_value(source: str) -> dict[str, object]:
    """A structured expression value (a table cell's text is a constant)."""
    return {"kind": "expression", "source": source}


# -- references --------------------------------------------------------------


def test_a_prior_reference_reads_the_preceding_row() -> None:
    node = AttributeManage(
        {
            "rows": [{"output": "PREV", "value": "feature[-1].label"}],
            "adjacent": _adjacent(prior=1),
        }
    )
    values = [row["PREV"] for row in _rows(node.run({"in": _src()})["out"])]
    assert values == [None, "a", "b", "c"]


def test_a_subsequent_reference_reads_the_following_row() -> None:
    node = AttributeManage(
        {
            "rows": [{"output": "NEXT", "value": "feature[+1].label"}],
            "adjacent": _adjacent(subsequent=1),
        }
    )
    values = [row["NEXT"] for row in _rows(node.run({"in": _src()})["out"])]
    assert values == ["b", "c", "d", None]


def test_a_bare_attribute_is_the_current_row() -> None:
    node = AttributeManage(
        {
            "rows": [{"output": "SAME", "value": "feature[0].label"}],
            "adjacent": _adjacent(prior=1),
        }
    )
    values = [row["SAME"] for row in _rows(node.run({"in": _src()})["out"])]
    assert values == ["a", "b", "c", "d"]


def test_an_at_value_of_an_adjacent_reference_is_parsed() -> None:
    node = AttributeManage(
        {
            "rows": [{"output": "PREV", "value": "@Value(feature[-1].label)"}],
            "adjacent": _adjacent(prior=1),
        }
    )
    values = [row["PREV"] for row in _rows(node.run({"in": _src()})["out"])]
    assert values == [None, "a", "b", "c"]


def test_adjacent_references_inside_an_expression_compile_to_windows() -> None:
    node = AttributeManage(
        {
            "rows": [
                {
                    "output": "NEIGHBOURS",
                    "value": _compile_value(
                        "feature[-1].label || '-' || feature[+1].label"
                    ),
                }
            ],
            "adjacent": _adjacent(prior=1, subsequent=1),
        }
    )
    values = [row["NEIGHBOURS"] for row in _rows(node.run({"in": _src()})["out"])]
    # No substitution inside a larger expression is the empty string.
    assert values == ["-b", "a-c", "b-d", "c-"]


# -- bounds and ordering -----------------------------------------------------


def test_an_offset_outside_the_window_is_a_fixable_error() -> None:
    node = AttributeManage(
        {
            "rows": [{"output": "PREV", "value": "feature[-2].label"}],
            "adjacent": _adjacent(prior=1),
        }
    )
    with pytest.raises(SchemaError) as exc:
        node.infer_schema({"in": _src().schema})
    assert "outside the enabled window" in exc.value.message
    assert exc.value.hint is not None


def test_an_adjacent_reference_with_adjacency_off_is_refused() -> None:
    node = AttributeManage(
        {"rows": [{"output": "PREV", "value": "feature[-1].label"}]}
    )
    with pytest.raises(SchemaError) as exc:
        node.infer_schema({"in": _src().schema})
    assert "adjacent" in exc.value.message.lower()
    assert exc.value.hint is not None


def test_an_adjacent_reference_without_an_order_column_is_refused() -> None:
    node = AttributeManage(
        {
            "rows": [{"output": "PREV", "value": "feature[-1].label"}],
            "adjacent": _adjacent(prior=1, order_by=None),
        }
    )
    with pytest.raises(SchemaError) as exc:
        node.infer_schema({"in": _src().schema})
    assert "order column" in exc.value.message.lower()
    assert exc.value.hint is not None


def test_an_unknown_order_column_is_refused_with_a_suggestion() -> None:
    node = AttributeManage(
        {
            "rows": [{"output": "PREV", "value": "feature[-1].label"}],
            "adjacent": _adjacent(prior=1, order_by="idd"),
        }
    )
    with pytest.raises(SchemaError) as exc:
        node.infer_schema({"in": _src().schema})
    assert "Order column" in exc.value.message
    assert exc.value.hint is not None and "ID" in exc.value.hint


def test_the_order_direction_flips_which_row_is_prior() -> None:
    node = AttributeManage(
        {
            "rows": [{"output": "PREV", "value": "feature[-1].label"}],
            "adjacent": _adjacent(prior=1, direction="desc"),
        }
    )
    # Descending order reads id 4, 3, 2, 1; output order is unchanged.
    pairs = sorted(
        (row["id"], row["PREV"]) for row in _rows(node.run({"in": _src()})["out"])
    )
    assert pairs == [(1, "b"), (2, "c"), (3, "d"), (4, None)]


# -- unresolved policies -----------------------------------------------------


def test_default_value_fills_an_unresolved_reference() -> None:
    node = AttributeManage(
        {
            "rows": [{"output": "PREV", "value": "feature[-1].text"}],
            "adjacent": _adjacent(prior=1, policy="default_value", default="N/A"),
        }
    )
    values = [row["PREV"] for row in _rows(node.run({"in": _src()})["out"])]
    # Row 1 has no prior; rows 3 and 4 follow an empty and a null value, both
    # of which the default policy treats as unresolved.
    assert values == ["N/A", "10", "N/A", "N/A"]


def test_closest_adjacent_skips_unresolved_rows_and_searches_outward() -> None:
    node = AttributeManage(
        {
            "rows": [{"output": "NEAREST", "value": "feature[-1].text"}],
            "adjacent": _adjacent(
                prior=3, policy="closest_adjacent", default="N/A"
            ),
        }
    )
    values = [row["NEAREST"] for row in _rows(node.run({"in": _src()})["out"])]
    # Row 4's -1 is null and -2 is empty; the current row is '40'. Rows 1-3
    # resolve through the referenced/prior row or the current row.
    assert values == ["10", "10", "10", "40"]


def test_closest_adjacent_falls_back_to_the_default() -> None:
    backend = DuckDBBackend.create()
    rel = backend.sql(
        "SELECT * FROM (VALUES (1, NULL::VARCHAR), (2, '')) AS t(id, text)"
    )
    src = FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema(
            (FieldDef("id", FieldType.BIGINT), FieldDef("text", FieldType.VARCHAR))
        ),
        backend=backend,
    )
    node = AttributeManage(
        {
            "rows": [{"output": "NEAREST", "value": "feature[-1].text"}],
            "adjacent": _adjacent(
                prior=1, policy="closest_adjacent", default="N/A"
            ),
        }
    )
    values = [row["NEAREST"] for row in _rows(node.run({"in": src})["out"])]
    assert values == ["N/A", "N/A"]


def test_closest_offsets_alternate_outward_from_the_reference() -> None:
    window = adjacency_from_params(_adjacent(prior=4, subsequent=2))
    assert window.closest_offsets(-2) == [-2, -3, -1, -4, 0, 1, 2]


# -- sequential visibility ---------------------------------------------------


def test_an_edit_to_a_prior_row_is_visible_to_a_later_row() -> None:
    node = AttributeManage(
        {
            "rows": [
                {"input": "num", "output": "num", "value": 100},
                {"output": "SEEN", "value": "feature[-1].num"},
            ],
            "adjacent": _adjacent(prior=1),
        }
    )
    rows = _rows(node.run({"in": _src()})["out"])
    assert [row["num"] for row in rows] == [100, 100, 100, 100]
    # The later row reads the edited value, not the original.
    assert [row["SEEN"] for row in rows] == [None, 100, 100, 100]


def test_a_row_that_reads_its_own_target_adjacently_is_refused() -> None:
    node = AttributeManage(
        {
            "rows": [
                {
                    "input": "num",
                    "output": "num",
                    "value": _compile_value("feature[-1].num + 1"),
                }
            ],
            "adjacent": _adjacent(prior=1),
        }
    )
    with pytest.raises(SchemaError) as exc:
        node.infer_schema({"in": _src().schema})
    assert "while assigning it" in exc.value.message
    assert exc.value.hint is not None


def test_the_performance_control_does_not_change_the_result() -> None:
    rows = [{"output": "PREV", "value": "feature[-1].label"}]
    fast = AttributeManage(
        {
            "rows": rows,
            "adjacent": {**_adjacent(prior=1), "performance": "fast"},
        }
    ).run({"in": _src()})["out"]
    thorough = AttributeManage(
        {
            "rows": rows,
            "adjacent": {**_adjacent(prior=1), "performance": "thorough"},
        }
    ).run({"in": _src()})["out"]
    assert [row["PREV"] for row in _rows(fast)] == [
        row["PREV"] for row in _rows(thorough)
    ]


# -- the contract itself -----------------------------------------------------


def test_the_window_is_bounded_to_zero_through_one_hundred() -> None:
    window = AdjacencyWindow(enabled=True, prior=101)
    with pytest.raises(SchemaError) as exc:
        window.validate()
    assert exc.value.hint is not None
    assert "0 and 100" in exc.value.message


def test_a_policy_that_needs_a_default_refuses_to_run_without_one() -> None:
    window = AdjacencyWindow(
        enabled=True,
        prior=1,
        policy=UnresolvedPolicy.DEFAULT_VALUE,
    )
    with pytest.raises(SchemaError) as exc:
        window.validate()
    assert "default value" in exc.value.message.lower()


def test_a_disabled_window_is_inert() -> None:
    window = adjacency_from_params(None)
    assert not window.enabled
    assert window.performance is PerformanceLevel.BALANCED
    assert window.policy is UnresolvedPolicy.NO_SUBSTITUTION
    window.validate()  # no-op
