"""Semantic-version sync across pyproject, UI package.json, and about.ts."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SEMVER = re.compile(r"^\d+\.\d+\.\d+$")


def test_versions_in_sync_and_semver() -> None:
    pyproject_version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]["version"]
    ui_version = json.loads((ROOT / "ui/package.json").read_text(encoding="utf-8"))["version"]
    about_ts = (ROOT / "ui/src/workflow/about.ts").read_text(encoding="utf-8")
    match = re.search(r"APP_VERSION = '([^']+)'", about_ts)
    assert match is not None
    assert SEMVER.match(pyproject_version)
    assert pyproject_version == ui_version == match.group(1)


def test_changelog_tracks_current_version() -> None:
    pyproject_version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]["version"]
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"## [{pyproject_version}]" in changelog
