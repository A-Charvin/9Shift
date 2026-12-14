"""Tests for the pure ``bun outdated`` table parser."""

from __future__ import annotations

from nineshift.deps.manager import DependencyStatus, parse_outdated_table

SAMPLE = """
bun outdated v1.4.4 (38afee6c8)
┌──────────────────────────────────┬─────────┬─────────┬────────┐
│ Package                          │ Current │ Update  │ Latest │
├──────────────────────────────────┼─────────┼─────────┼────────┤
│ @xyflow/react                    │ 12.12.1 │ 12.12.1 │ 13.0.2 │
├──────────────────────────────────┼─────────┼─────────┼────────┤
│ react                            │ 18.3.1  │ 18.3.1  │ 19.3.1 │
├──────────────────────────────────┼─────────┼─────────┼────────┤
│ typescript (dev)                 │ 5.9.3   │ 5.9.3   │ 7.0.2  │
└──────────────────────────────────┴─────────┴─────────┴────────┘
"""


def test_parses_each_data_row() -> None:
    deps = parse_outdated_table(SAMPLE)
    names = [d.name for d in deps]
    assert names == ["@xyflow/react", "react", "typescript"]


def test_dev_marker_is_stripped_and_flagged() -> None:
    deps = parse_outdated_table(SAMPLE)
    ts = next(d for d in deps if d.name == "typescript")
    assert ts.is_dev is True
    react = next(d for d in deps if d.name == "react")
    assert react.is_dev is False


def test_version_columns_are_parsed() -> None:
    react = next(d for d in parse_outdated_table(SAMPLE) if d.name == "react")
    assert react.current == "18.3.1"
    assert react.update == "18.3.1"
    assert react.latest == "19.3.1"


def test_major_behind_detection() -> None:
    deps = {d.name: d for d in parse_outdated_table(SAMPLE)}
    # react 18 -> 19 is a major bump; the in-range update stays 18.
    assert deps["react"].is_major_behind is True
    assert isinstance(deps["react"], DependencyStatus)


def test_empty_input_yields_no_deps() -> None:
    assert parse_outdated_table("") == []
    assert parse_outdated_table("bun outdated v1.4.4\nno table here") == []
