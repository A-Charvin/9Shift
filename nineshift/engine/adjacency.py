"""The adjacent-feature window (engine-spec §11).

A node may look at rows relative to the one it is editing. This module owns the
*contract*: the bounded window, the ordering requirement, the performance
control and the unresolved-value policy. It deliberately does not build SQL -
:mod:`nineshift.engine.conditions` compiles these settings into window
expressions, so the validation and the execution can never disagree.

Ordering is explicit. A windowed lookup has no meaning without an order, so a
node that enables adjacency must name the column that establishes it. There is
no fallback to "whatever order the backend happens to return": that would make
the result depend on an implementation detail and change between runs.

Sequential visibility is a node concern. A node that folds its edits one at a
time - as :class:`~nineshift.engine.nodes.attribute_manage.AttributeManage` does -
sees the relation as it stands after the earlier edits, because each step wraps
the previous one. The window expression therefore reads the current relation,
not a frozen snapshot.

The three unresolved policies are all available, selected per node:

``no_substitution``
    An unresolved reference is the empty string inside a larger expression and
    stays unresolved (null) when it is assigned directly.
``default_value``
    An unresolved reference becomes the configured default value.
``closest_adjacent``
    Search outward from the referenced row, alternating prior and subsequent,
    skipping unresolved rows, then fall back to the default value.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from nineshift.engine.expr import (
    AttributeValue,
    ConditionalValue,
    ExpressionValue,
    FunctionValue,
    Value,
    parse_value,
)
from nineshift.engine.schema import SchemaError

__all__ = [
    "MAX_WINDOW",
    "AdjacencyWindow",
    "PerformanceLevel",
    "UnresolvedPolicy",
    "adjacency_from_params",
    "adjacent_offsets",
    "expression_adjacent_references",
    "value_adjacent_references",
]

#: The reference's own bound: at most 100 rows in either direction.
MAX_WINDOW = 100

#: ``feature[-n].Attr`` inside an expression's source text.
_ADJACENT_TOKEN = re.compile(
    r"feature\[\s*([+-]?\d+)\s*\]\.([A-Za-z_][A-Za-z0-9_]*)"
)


class PerformanceLevel(StrEnum):
    """How much work the node may do to evaluate the window.

    The setting is recorded and surfaced to the UI. It does not change a
    result: the three levels differ in how eagerly a backend may materialise
    the window, never in what the answer is.
    """

    FAST = "fast"
    BALANCED = "balanced"
    THOROUGH = "thorough"


class UnresolvedPolicy(StrEnum):
    """What an unresolved adjacent reference becomes ("Substitute ... by")."""

    NO_SUBSTITUTION = "no_substitution"
    DEFAULT_VALUE = "default_value"
    CLOSEST_ADJACENT = "closest_adjacent"


@dataclass(frozen=True)
class AdjacencyWindow:
    """The adjacent-feature settings for one node."""

    enabled: bool = False
    prior: int = 0
    subsequent: int = 0
    performance: PerformanceLevel = PerformanceLevel.BALANCED
    order_by: str | None = None
    descending: bool = False
    policy: UnresolvedPolicy = UnresolvedPolicy.NO_SUBSTITUTION
    default_value: Value | None = None

    # -- validation -------------------------------------------------------
    def validate(self) -> None:
        """Reject an impossible window before any rows are read."""
        if not self.enabled:
            return
        for label, value in (("prior", self.prior), ("subsequent", self.subsequent)):
            if not isinstance(value, int) or isinstance(value, bool):
                raise SchemaError(
                    f"Number of {label} features must be a whole number",
                    field=f"adjacent.{label}",
                    hint=f"Enter a whole number from 0 to {MAX_WINDOW}.",
                )
            if value < 0 or value > MAX_WINDOW:
                raise SchemaError(
                    f"Number of {label} features must be between 0 and {MAX_WINDOW}",
                    field=f"adjacent.{label}",
                    hint=f"Enter a whole number from 0 to {MAX_WINDOW}.",
                )
        if self.prior == 0 and self.subsequent == 0:
            raise SchemaError(
                "Adjacent features are enabled but the window is empty",
                field="adjacent.prior",
                hint="Set at least one prior or subsequent feature, or turn "
                "adjacent features off.",
            )
        if self.policy is not UnresolvedPolicy.NO_SUBSTITUTION:
            if self.default_value is None:
                raise SchemaError(
                    "This unresolved policy needs a default value",
                    field="adjacent.default_value",
                    hint="Provide the value to use when no adjacent value resolves.",
                )

    def require_order(self) -> None:
        """Fail loudly when a windowed lookup has no ordering."""
        if not self.enabled:
            return
        if not self.order_by:
            raise SchemaError(
                "Adjacent feature references need an order column",
                field="adjacent.order_by",
                hint="Choose the column that establishes row order. Adjacent "
                "lookups are undefined without one.",
            )

    def check_reference(self, offset: int, schema_field_names: list[str]) -> None:
        """Assert ``offset`` is inside the enabled window."""
        if not self.enabled:
            raise SchemaError(
                "Adjacent feature references need the adjacent-feature window",
                hint="Enable adjacent features on the node before using "
                "feature[-n] or feature[+n].",
            )
        if offset < -self.prior or offset > self.subsequent:
            window = f"-{self.prior} to +{self.subsequent}"
            raise SchemaError(
                f"feature[{offset:+d}] is outside the enabled window ({window})",
                field="adjacent",
                hint=f"Increase the prior/subsequent count to include "
                f"feature[{offset:+d}], or change the reference.",
            )
        _ = schema_field_names  # field validation stays with conditions

    def order_sql(self) -> str:
        """The ``ORDER BY`` body of the window, quoted by the compiler."""
        assert self.order_by is not None  # require_order() ran first
        direction = "DESC" if self.descending else "ASC"
        return f"{self.order_by} {direction}"

    def closest_offsets(self, offset: int) -> list[int]:
        """Offsets to try for ``closest_adjacent``, nearest first.

        The reference alternates outward around the *referenced* feature:
        ``feature[-2]`` tries ``-3``, then ``-1``, then ``-4``, ``0``, … until
        the window is exhausted. The reference itself starts the list only so a
        caller can report it; it is always unresolved in this policy.
        """
        out: list[int] = [offset]
        for step in range(1, self.prior + self.subsequent + 1):
            for candidate in (offset - step, offset + step):
                if -self.prior <= candidate <= self.subsequent and candidate != offset:
                    out.append(candidate)
        return out


def _int_param(raw: Any, label: str, default: int) -> int:
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise SchemaError(
            f"Number of {label} features must be a whole number",
            field=f"adjacent.{label}",
            hint=f"Enter a whole number from 0 to {MAX_WINDOW}.",
        )
    return int(raw)


def adjacency_from_params(raw: Any) -> AdjacencyWindow:
    """Parse the node's ``adjacent`` parameter block.

    An absent block is a disabled window. Every present block is validated
    here, so a bad window never reaches compilation.
    """
    if raw is None:
        return AdjacencyWindow()
    if not isinstance(raw, dict):
        raise SchemaError(
            "The adjacent-feature settings must be an object",
            field="adjacent",
            hint="Set 'enabled', 'prior', 'subsequent' and 'order_by'.",
        )

    enabled = bool(raw.get("enabled", False))
    prior = _int_param(raw.get("prior"), "prior", 0)
    subsequent = _int_param(raw.get("subsequent"), "subsequent", 0)

    performance_raw = raw.get("performance") or PerformanceLevel.BALANCED.value
    try:
        performance = PerformanceLevel(str(performance_raw))
    except ValueError as exc:
        raise SchemaError(
            f"Unknown performance level {performance_raw!r}",
            field="adjacent.performance",
            hint="Use one of: " + ", ".join(p.value for p in PerformanceLevel) + ".",
        ) from exc

    policy_raw = raw.get("unresolved_policy") or UnresolvedPolicy.NO_SUBSTITUTION.value
    try:
        policy = UnresolvedPolicy(str(policy_raw))
    except ValueError as exc:
        raise SchemaError(
            f"Unknown unresolved policy {policy_raw!r}",
            field="adjacent.unresolved_policy",
            hint="Use one of: " + ", ".join(p.value for p in UnresolvedPolicy) + ".",
        ) from exc

    order_raw = raw.get("order_by")
    order_by = str(order_raw).strip() if order_raw not in (None, "") else None

    direction = str(raw.get("order_direction") or "asc").lower()
    if direction not in ("asc", "desc"):
        raise SchemaError(
            f"Unknown order direction {direction!r}",
            field="adjacent.order_direction",
            hint="Use 'asc' or 'desc'.",
        )

    default_value: Value | None = None
    if "default_value" in raw and raw["default_value"] is not None:
        default_value = parse_value(raw["default_value"])

    window = AdjacencyWindow(
        enabled=enabled,
        prior=prior,
        subsequent=subsequent,
        performance=performance,
        order_by=order_by,
        descending=direction == "desc",
        policy=policy,
        default_value=default_value,
    )
    window.validate()
    return window


# -- finding the references ---------------------------------------------------
def expression_adjacent_references(text: str) -> list[AttributeValue]:
    """Yield ``feature[±n].Attr`` references embedded in an expression's text."""
    return [
        AttributeValue(name, int(offset))
        for offset, name in _ADJACENT_TOKEN.findall(text)
    ]


def value_adjacent_references(value: Value | None) -> list[AttributeValue]:
    """Every adjacent reference a value contains, at any nesting depth."""
    if value is None:
        return []
    if isinstance(value, AttributeValue):
        return [value] if value.offset else []
    if isinstance(value, ExpressionValue):
        return expression_adjacent_references(value.source)
    if isinstance(value, FunctionValue):
        out: list[AttributeValue] = []
        for argument in value.args:
            out.extend(value_adjacent_references(argument))
        return out
    if isinstance(value, ConditionalValue):
        out = []
        for _condition, branch_value in value.branches:
            out.extend(value_adjacent_references(branch_value))
        out.extend(value_adjacent_references(value.else_value))
        return out
    return []


def adjacent_offsets(value: Value | None) -> set[int]:
    """The distinct offsets used by a value (handy for tests and diagnostics)."""
    return {ref.offset for ref in value_adjacent_references(value) if ref.offset}
