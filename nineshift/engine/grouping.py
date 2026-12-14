"""Group processing as an engine concept (engine-spec §8).

Four reference nodes carry the same two-mode switch, so it is modelled once:

* **blocking** - collect every feature before any group is complete; correct
  for unsorted input, but holds rows in memory.
* **streaming** - emit a group when its key changes; fast on sorted input and
  dangerous on anything else.

9Shift names the behaviour, validates the group-by fields against the incoming
schema, and ships the warning text the UI shows, rather than leaving each node
to invent its own.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from nineshift.engine.schema import Schema, SchemaError

__all__ = [
    "CompleteGroups",
    "GroupSpec",
    "STREAMING_ORDER_WARNING",
    "streaming_order_warning",
]


class CompleteGroups(StrEnum):
    """When a group is considered complete."""

    ALL_FEATURES_RECEIVED = "all_features_received"
    WHEN_GROUP_CHANGES = "when_group_changes"


STREAMING_ORDER_WARNING = (
    "When Group Changes processes groups in arrival order. If the input is not "
    "sorted by the group-by fields, one logical group can be split across "
    "several outputs. Sort the input first, or use All Features Received."
)


def streaming_order_warning(group_by: tuple[str, ...]) -> str:
    """The caveat to show when streaming is selected."""
    if not group_by:
        return "With no group-by fields the whole input is one group and is held until the end."
    return STREAMING_ORDER_WARNING


@dataclass(frozen=True)
class GroupSpec:
    """The group-processing parameters shared by group-aware nodes."""

    group_by: tuple[str, ...] = ()
    complete_groups: CompleteGroups = CompleteGroups.ALL_FEATURES_RECEIVED

    @property
    def is_single_group(self) -> bool:
        """No group-by fields means one group containing every feature."""
        return not self.group_by

    @property
    def is_streaming(self) -> bool:
        return self.complete_groups is CompleteGroups.WHEN_GROUP_CHANGES

    def validate(self, schema: Schema) -> None:
        """Raise a hinted error for a group-by field the schema lacks."""
        for name in self.group_by:
            if not schema.has_field(name):
                from nineshift.engine.expr import suggest_field

                suggestion = suggest_field(name, schema.field_names())
                hint = (
                    f"Did you mean {suggestion.upper()}?"
                    if suggestion is not None
                    else "Available fields: " + ", ".join(schema.field_names())
                )
                raise SchemaError(
                    f"Group-by field {name!r} is not in the incoming table",
                    field="group_by",
                    hint=hint,
                )

    def warning(self) -> str | None:
        """The user-facing trade-off note for this configuration, if any."""
        if self.is_streaming:
            return streaming_order_warning(self.group_by)
        return None
