"""List attributes and their contiguous-from-zero rule (engine-spec §9).

A list attribute is stored as sibling columns ``name{0}``, ``name{1}``, … -
because the engine's storage is a table, not a row with nested objects. The
schema is the source of truth: a list whose indices have a gap is invalid, and
a list is **write-only until exposed**, which is a visibility rule rather than
a storage one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from nineshift.engine.schema import FieldDef, Schema, SchemaError

__all__ = [
    "LIST_METADATA_KEY",
    "ListAttribute",
    "is_list_field",
    "list_field_name",
    "list_fields",
    "mark_list_field",
    "parse_list_field",
    "validate_list_indices",
]

LIST_METADATA_KEY = "list"

_LIST_NAME = re.compile(r"^(.*)\{(\d+)\}$")


def list_field_name(base: str, index: int) -> str:
    """The column name for element ``index`` of the list ``base``."""
    if index < 0:
        raise ValueError("list indices start at 0")
    return f"{base}{{{index}}}"


def parse_list_field(name: str) -> tuple[str, int] | None:
    """Split ``name{3}`` into ``("name", 3)``; ``None`` when it is not a list field."""
    match = _LIST_NAME.match(name)
    if match is None:
        return None
    return match.group(1), int(match.group(2))


def is_list_field(name: str) -> bool:
    return parse_list_field(name) is not None


def list_fields(schema: Schema, base: str) -> list[FieldDef]:
    """The fields of one list, in index order."""
    found: dict[int, FieldDef] = {}
    for field_def in schema.fields:
        parsed = parse_list_field(field_def.name)
        if parsed is not None and parsed[0] == base:
            found[parsed[1]] = field_def
    return [found[i] for i in sorted(found)]


@dataclass(frozen=True)
class ListAttribute:
    """The validated shape of one list on a schema."""

    base: str
    fields: tuple[FieldDef, ...]

    @property
    def length(self) -> int:
        return len(self.fields)

    def element(self, index: int) -> FieldDef:
        return self.fields[index]


def validate_list_indices(names: list[str]) -> None:
    """Raise if the list columns are not contiguous from ``0``.

    ``names`` may be any mix; only names of the form ``base{n}`` are checked.
    Each base is validated independently.
    """
    by_base: dict[str, list[int]] = {}
    for name in names:
        parsed = parse_list_field(name)
        if parsed is None:
            continue
        base, index = parsed
        by_base.setdefault(base, []).append(index)
    for base, indices in by_base.items():
        ordered = sorted(indices)
        expected = list(range(len(ordered)))
        if ordered != expected:
            raise SchemaError(
                f"List {base!r} is not contiguous from 0 (has {sorted(indices)})",
                field=base,
                hint="A list must have elements 0, 1, 2, … with no gaps.",
            )


def mark_list_field(field_def: FieldDef, base: str) -> FieldDef:
    """Tag a field as belonging to the list ``base`` (write-only until exposed)."""
    metadata = dict(field_def.metadata)
    metadata[LIST_METADATA_KEY] = base
    return FieldDef(
        name=field_def.name,
        type=field_def.type,
        nullable=field_def.nullable,
        null_semantics=field_def.null_semantics,
        crs=field_def.crs,
        metadata=metadata,
        width=field_def.width,
        precision=field_def.precision,
    )
