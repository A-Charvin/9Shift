"""Unit tests for the subprocess wrappers in the dependency manager.

``_run`` is monkeypatched so no real Bun/uv process is spawned; the tests cover
the command construction, parsing, and result mapping that wrap it.
"""

from __future__ import annotations

import platform
import shutil
from typing import Any

import pytest

from nineshift.deps import manager
from nineshift.deps.manager import (
    AuditResult,
    DependencyStatus,
    UpdateResult,
    audit_js,
    bun_outdated,
    bun_update,
    detect_tools,
    uv_update,
)

OUTDATED_TABLE = """\
bun outdated v1.4.4
┌─────────────────┬─────────┬────────┬────────┐
│ Package         │ Current │ Update │ Latest │
├─────────────────┼─────────┼────────┼────────┤
│ react           │ 18.3.1  │ 18.3.1 │ 19.3.1 │
└─────────────────┴─────────┴────────┴────────┘
"""


def test_bun_outdated_parses_and_returns(monkeypatch: Any) -> None:
    monkeypatch.setattr(manager, "_run", lambda *a, **k: (0, OUTDATED_TABLE.splitlines(), None))
    deps = bun_outdated()
    assert [d.name for d in deps] == ["react"]
    assert deps[0].is_major_behind is True


def test_bun_outdated_raises_on_error(monkeypatch: Any) -> None:
    monkeypatch.setattr(manager, "_run", lambda *a, **k: (1, ["boom"], None))
    with pytest.raises(RuntimeError, match="exited 1"):
        bun_outdated()


def test_bun_outdated_raises_on_oserror(monkeypatch: Any) -> None:
    monkeypatch.setattr(manager, "_run", lambda *a, **k: (1, [], "no bun"))
    with pytest.raises(RuntimeError, match="bun outdated failed"):
        bun_outdated()


def test_bun_update_default_is_in_range(monkeypatch: Any) -> None:
    seen: dict[str, Any] = {}

    def fake_run(cmd: list[str], **kwargs: Any) -> tuple[int, list[str], None]:
        seen["cmd"] = cmd
        return (0, ["updated"], None)

    monkeypatch.setattr(manager, "_run", fake_run)
    monkeypatch.setattr(manager, "_bun_cmd", lambda: "bun")
    result = bun_update()
    assert result.ok is True
    assert seen["cmd"] == ["bun", "update"]
    assert result.command == "bun update"


def test_bun_update_latest_uses_flag(monkeypatch: Any) -> None:
    seen: dict[str, Any] = {}

    def fake_run(cmd: list[str], **kwargs: Any) -> tuple[int, list[str], None]:
        seen["cmd"] = cmd
        return (0, [], None)

    monkeypatch.setattr(manager, "_run", fake_run)
    monkeypatch.setattr(manager, "_bun_cmd", lambda: "bun")
    result = bun_update(latest=True)
    assert seen["cmd"] == ["bun", "update", "--latest"]
    assert result.command == "bun update --latest"


def test_bun_update_reports_failure(monkeypatch: Any) -> None:
    monkeypatch.setattr(manager, "_run", lambda *a, **k: (1, ["err"], None))
    monkeypatch.setattr(manager, "_bun_cmd", lambda: "bun")
    result = bun_update()
    assert result.ok is False


def test_audit_counts_vulnerabilities(monkeypatch: Any) -> None:
    log = ["Found 2 vulnerabilities", "1 low, 1 high"]
    monkeypatch.setattr(manager, "_run", lambda *a, **k: (1, log, None))
    monkeypatch.setattr(manager, "_bun_cmd", lambda: "bun")
    result = audit_js()
    assert result.vulnerabilities == 2
    assert result.ok is False


def test_audit_clean(monkeypatch: Any) -> None:
    monkeypatch.setattr(manager, "_run", lambda *a, **k: (0, ["No vulnerabilities found"], None))
    monkeypatch.setattr(manager, "_bun_cmd", lambda: "bun")
    result = audit_js()
    assert result.ok is True
    assert result.vulnerabilities == 0


def test_audit_summary_skips_banner(monkeypatch: Any) -> None:
    log = [
        "bun audit v1.4.4 (38afee6c8)",
        "",
        "picomatch@4.0.7",
        "  high: picomatch vulnerable to ReDoS",
        "",
        "1 vulnerability (1 high)",
    ]
    monkeypatch.setattr(manager, "_run", lambda *a, **k: (1, log, None))
    monkeypatch.setattr(manager, "_bun_cmd", lambda: "bun")
    result = audit_js()
    assert result.vulnerabilities == 1
    # Summary should be the meaningful line, not the version banner.
    assert result.summary == "1 vulnerability (1 high)"


def test_audit_handles_error(monkeypatch: Any) -> None:
    monkeypatch.setattr(manager, "_run", lambda *a, **k: (1, [], "registry down"))
    monkeypatch.setattr(manager, "_bun_cmd", lambda: "bun")
    result = audit_js()
    assert result.ok is False
    assert result.summary == "registry down"


def test_uv_update_runs_lock_upgrade(monkeypatch: Any) -> None:
    seen: dict[str, Any] = {}

    def fake_run(cmd: list[str], **kwargs: Any) -> tuple[int, list[str], None]:
        seen["cmd"] = cmd
        return (0, ["Resolved 56 packages"], None)

    monkeypatch.setattr(shutil, "which", lambda _: "uv")
    monkeypatch.setattr(manager, "_run", fake_run)
    result = uv_update()
    assert seen["cmd"] == ["uv", "lock", "--upgrade"]
    assert result.ok is True


def test_uv_update_without_uv(monkeypatch: Any) -> None:
    monkeypatch.setattr(shutil, "which", lambda _: None)
    result = uv_update()
    assert result.ok is False
    assert "uv not found" in (result.error or "")


def test_detect_tools_reports_versions(monkeypatch: Any) -> None:
    monkeypatch.setattr(manager, "_python_version", lambda: platform.python_version())

    def fake_run(cmd: list[str], **kwargs: Any) -> tuple[int, list[str], None]:
        if cmd[-1] == "--version" and "bun" in cmd[0]:
            return (0, ["1.4.4"], None)
        return (0, ["uv 0.5.1 (abc)"], None)

    monkeypatch.setattr(manager, "_bun_cmd", lambda: "bun")
    monkeypatch.setattr(shutil, "which", lambda _: "uv")
    monkeypatch.setattr(manager, "_run", fake_run)
    tools = detect_tools()
    assert tools.bun == "1.4.4"
    assert tools.uv == "0.5.1"
    assert tools.python == platform.python_version()


def test_detect_tools_without_bun(monkeypatch: Any) -> None:
    monkeypatch.setattr(manager, "_python_version", lambda: "3.14.7")

    def fake_bun_cmd() -> str:
        raise FileNotFoundError("no bun")

    monkeypatch.setattr(manager, "_bun_cmd", fake_bun_cmd)
    monkeypatch.setattr(shutil, "which", lambda _: None)
    tools = detect_tools()
    assert tools.bun is None
    assert tools.uv is None


def test_dependency_status_major_behind_edge_cases() -> None:
    same = DependencyStatus(name="x", current="1.2.3", update="1.2.3", latest="1.2.3")
    assert same.is_major_behind is False
    minor = DependencyStatus(name="y", current="1.2.3", update="1.5.0", latest="1.5.0")
    assert minor.is_major_behind is False
    major = DependencyStatus(name="z", current="1.2.3", update="1.9.0", latest="2.0.0")
    assert major.is_major_behind is True


def test_result_to_json_shapes() -> None:
    upd = UpdateResult(ok=True, command="bun update", log=["a"], error=None).to_json()
    assert upd == {"ok": True, "command": "bun update", "log": ["a"], "error": None}
    aud = AuditResult(ok=True, vulnerabilities=0, summary="clean", log=[]).to_json()
    assert aud["ok"] is True and aud["vulnerabilities"] == 0
