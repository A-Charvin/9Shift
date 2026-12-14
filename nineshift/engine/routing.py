"""N output ports, routing tables, and rejection (engine-spec §7).

A two-port Passed/Failed node is the special case of this general form. A
routing table is rows of ``(condition, port name)``; the same port name may
repeat, and rows evaluate top-down. ``<Unfiltered>`` is the default sink and is
renameable; ``<Rejected>`` carries ``rejection_code`` (and a message) so a
bad feature is routed, not an exception.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from nineshift.engine.conditions import Condition
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError

__all__ = [
    "REJECTION_CODE_FIELD",
    "REJECTION_MESSAGE_FIELD",
    "REJECTED_PORT",
    "SUMMARY_PORT",
    "UNFILTERED_PORT",
    "RejectPolicy",
    "RejectedFeatureHandling",
    "RouteRow",
    "RoutingMode",
    "RoutingTable",
    "rejection_schema",
]


UNFILTERED_PORT = "<Unfiltered>"
REJECTED_PORT = "<Rejected>"
SUMMARY_PORT = "<Summary>"
REJECTION_CODE_FIELD = "rejection_code"
REJECTION_MESSAGE_FIELD = "rejection_message"


class RoutingMode(StrEnum):
    """How a feature chooses among the routing table's rows."""

    FIRST_PASSING = "first_passing"
    ALL_PASSING = "all_passing"


@dataclass(frozen=True)
class RouteRow:
    """One routing-table row: a condition and the port it routes to."""

    port: str
    condition: Condition | None = None

    def label(self) -> str:
        return self.port.strip() or UNFILTERED_PORT


@dataclass(frozen=True)
class RoutingTable:
    """An ordered routing table plus the default port's name."""

    rows: tuple[RouteRow, ...] = ()
    mode: RoutingMode = RoutingMode.FIRST_PASSING
    unfiltered_name: str = UNFILTERED_PORT
    #: Record which port a feature left through on this attribute, if set.
    output_attribute: str | None = None

    def validate(self) -> None:
        if not self.unfiltered_name.strip():
            raise SchemaError(
                "The unfiltered port needs a name",
                field="unfiltered_name",
                hint="Give the default port a name, or use <Unfiltered>.",
            )
        for index, row in enumerate(self.rows):
            if not row.port.strip():
                raise SchemaError(
                    f"Routing row {index + 1} has no port name",
                    field="rows",
                    hint="Name the port this row routes to, or remove the row.",
                )
            if row.port.strip() == REJECTED_PORT and row.condition is not None:
                raise SchemaError(
                    f"{REJECTED_PORT} is reserved for rejected features",
                    field="rows",
                    hint="Route bad features with the rejection port, not a condition.",
                )

    def port_names(self) -> tuple[str, ...]:
        """Unique port names in table order, with the unfiltered port last."""
        self.validate()
        names: list[str] = []
        for row in self.rows:
            name = row.label()
            if name != self.unfiltered_name and name not in names:
                names.append(name)
        names.append(self.unfiltered_name)
        return tuple(names)

    def to_json(self) -> dict[str, object]:
        return {
            "mode": self.mode.value,
            "unfiltered_name": self.unfiltered_name,
            "output_attribute": self.output_attribute,
            "rows": [{"port": row.label()} for row in self.rows],
        }


class RejectedFeatureHandling(StrEnum):
    TERMINATE = "terminate"
    CONTINUE = "continue"


@dataclass(frozen=True)
class RejectPolicy:
    """What to do when a feature is rejected."""

    handling: RejectedFeatureHandling = RejectedFeatureHandling.CONTINUE
    #: Stop after this many rejected features; ``None`` means no limit.
    max_rejected: int | None = None

    @property
    def terminates(self) -> bool:
        return self.handling is RejectedFeatureHandling.TERMINATE


def rejection_schema(schema: Schema) -> Schema:
    """The schema of a ``<Rejected>`` port: the input plus the rejection fields.

    The code names the parameter at fault (``INVALID_GEOMETRY_TYPE`` etc.), so
    the reason is machine-readable rather than a prose string.
    """
    additions: list[FieldDef] = []
    if not schema.has_field(REJECTION_CODE_FIELD):
        additions.append(FieldDef(REJECTION_CODE_FIELD, FieldType.VARCHAR, nullable=False))
    if not schema.has_field(REJECTION_MESSAGE_FIELD):
        additions.append(FieldDef(REJECTION_MESSAGE_FIELD, FieldType.VARCHAR))
    if not additions:
        return schema
    return Schema(
        fields=(*schema.fields, *additions),
        geometry_field=schema.geometry_field,
        crs=schema.crs,
        row_count=None,
        provenance={**schema.provenance, "source": "rejected"},
    )
