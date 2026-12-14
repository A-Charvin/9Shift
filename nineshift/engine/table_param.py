"""The table-parameter contract (engine-spec §6).

Almost every deep node is a table whose rows are the real input. The contract
that makes those tables behave the same everywhere is:

* **row order is semantic** (the engine applies a fold, never a set);
* **Filter / Regex Filter are display-only** - they never change the graph;
* edits are **transactional** against the dialog (Cancel discards);
* the Action column is an **inferred label**, not the execution plan;
* Type is applied even when the Action reads ``Do Nothing``.

The UI owns the editors; this module owns the invariants so a test can check
them without a browser.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from nineshift.engine.expr import NoActionValue, Value
from nineshift.engine.schema import SchemaError

__all__ = [
    "AttributeAction",
    "ColumnKind",
    "TableColumn",
    "TableEditSession",
    "TableParameter",
    "apply_display_filter",
    "apply_regex_filter",
    "infer_action",
    "type_applies",
]


class ColumnKind(StrEnum):
    """How the UI edits one table column."""

    TEXT = "text"
    EXPRESSION = "expression"
    ATTRIBUTE = "attribute"
    TYPE = "type"
    CONDITION = "condition"
    VALUE = "value"
    ACTION = "action"


class AttributeAction(StrEnum):
    """The five Actions of the consolidated attribute node."""

    SET_VALUE = "set_value"
    DO_NOTHING = "do_nothing"
    RENAME = "rename"
    REMOVE = "remove"
    SET_DEFAULT_VALUE = "set_default_value"


@dataclass(frozen=True)
class TableColumn:
    """One column of a table parameter."""

    name: str
    kind: ColumnKind
    required: bool = False
    description: str = ""


@dataclass(frozen=True)
class TableParameter:
    """The shape of a table parameter, independent of any node."""

    columns: tuple[TableColumn, ...]
    rows_are_semantic: bool = True
    filter_is_display_only: bool = True

    def to_json(self) -> dict[str, Any]:
        return {
            "columns": [
                {
                    "name": c.name,
                    "kind": c.kind.value,
                    "required": c.required,
                    "description": c.description,
                }
                for c in self.columns
            ],
            "rows_are_semantic": self.rows_are_semantic,
            "filter_is_display_only": self.filter_is_display_only,
        }

    def validate_row(self, row: dict[str, Any], *, index: int | None = None) -> None:
        """Refuse a row whose required columns are blank."""
        for column in self.columns:
            if not column.required:
                continue
            value = row.get(column.name)
            if value is None or (isinstance(value, str) and not value.strip()):
                where = f" in row {index + 1}" if index is not None else ""
                raise SchemaError(
                    f"Column {column.name!r} is required{where}",
                    field=column.name,
                    hint=column.description or f"Fill in {column.name!r}.",
                )


# -- action inference --------------------------------------------------------
def infer_action(
    input_name: str | None,
    output_name: str | None,
    value: Value | None = None,
    *,
    explicit: AttributeAction | None = None,
) -> AttributeAction:
    """Infer the Action label from what the user did to a row.

    This is a **label**, not the plan. A row may rename *and* set a value while
    the label reads ``Rename``; both operations are performed. ``Set Default
    Value`` is never inferred - the user chooses it, because it differs from
    ``Set Value`` only by what it does when a field is missing.
    """
    if explicit is not None:
        return explicit
    has_input = bool(input_name and input_name.strip())
    has_output = bool(output_name and output_name.strip())

    if not has_input and not has_output:
        return AttributeAction.DO_NOTHING
    if not has_input:
        return AttributeAction.SET_VALUE
    if not has_output:
        return AttributeAction.REMOVE
    if input_name != output_name:
        return AttributeAction.RENAME
    if value is not None and not isinstance(value, NoActionValue):
        return AttributeAction.SET_VALUE
    return AttributeAction.DO_NOTHING


def type_applies(action: AttributeAction) -> bool:
    """Type is applied even when the Action reads ``Do Nothing``.

    Every Action tags the schema; only *value* enforcement is Action-dependent.
    """
    return action in tuple(AttributeAction)


# -- transactional edits -----------------------------------------------------
@dataclass
class TableEditSession:
    """A dialog-scoped working copy of a row table.

    ``commit`` returns the working rows; ``cancel`` returns the originals and
    discards the working copy. Every mutation happens on the working copy, so a
    half-edited dialog can never leak into the graph.
    """

    original: tuple[dict[str, Any], ...]
    working: list[dict[str, Any]] = field(init=False)

    def __post_init__(self) -> None:
        self.working = [copy.deepcopy(row) for row in self.original]

    @property
    def is_dirty(self) -> bool:
        return self.working != [copy.deepcopy(row) for row in self.original]

    def add(self, row: dict[str, Any] | None = None) -> int:
        self.working.append(copy.deepcopy(row or {}))
        return len(self.working) - 1

    def remove(self, index: int) -> None:
        del self.working[index]

    def move_up(self, index: int) -> int:
        return self._move(index, index - 1)

    def move_down(self, index: int) -> int:
        return self._move(index, index + 1)

    def move_top(self, index: int) -> int:
        return self._move(index, 0)

    def move_bottom(self, index: int) -> int:
        return self._move(index, len(self.working) - 1)

    def _move(self, index: int, target: int) -> int:
        if not 0 <= index < len(self.working):
            raise IndexError(f"row {index} is out of range")
        target = max(0, min(target, len(self.working) - 1))
        row = self.working.pop(index)
        self.working.insert(target, row)
        return target

    def set(self, index: int, column: str, value: Any) -> None:
        self.working[index][column] = value

    def commit(self) -> tuple[dict[str, Any], ...]:
        return tuple(copy.deepcopy(row) for row in self.working)

    def cancel(self) -> tuple[dict[str, Any], ...]:
        self.working = [copy.deepcopy(row) for row in self.original]
        return self.commit()


# -- display-only filters ----------------------------------------------------
def apply_display_filter(
    rows: Iterable[dict[str, Any]], text: str, *, case_sensitive: bool = False
) -> list[dict[str, Any]]:
    """Substring filter over every column. Display only; rows are not removed."""
    if not text:
        return list(rows)
    needle = text if case_sensitive else text.lower()

    def matches(row: dict[str, Any]) -> bool:
        for value in row.values():
            haystack = "" if value is None else str(value)
            if not case_sensitive:
                haystack = haystack.lower()
            if needle in haystack:
                return True
        return False

    return [row for row in rows if matches(row)]


def apply_regex_filter(
    rows: Iterable[dict[str, Any]], pattern: str, *, case_sensitive: bool = False
) -> list[dict[str, Any]]:
    """Regex filter over every column. Display only; rows are not removed.

    The editor validates the pattern against the engine's RE2 dialect; this
    helper matches the display rows only. An invalid pattern raises rather than
    silently showing everything.
    """
    flags = 0 if case_sensitive else re.IGNORECASE
    try:
        regex = re.compile(pattern, flags)
    except re.error as exc:
        raise SchemaError(
            f"Invalid regex filter: {exc}",
            field="filter",
            hint="Check the pattern - the editor shows the supported RE2 subset.",
        ) from exc
    return [
        row
        for row in rows
        if any(regex.search("" if v is None else str(v)) for v in row.values())
    ]
