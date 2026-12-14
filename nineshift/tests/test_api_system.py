"""Tests for the in-app dependency endpoints (``/system/dependencies``).

The subprocess layer is monkeypatched so these run offline and fast.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from nineshift.api.main import app
from nineshift.deps import manager

client = TestClient(app)


def test_get_dependencies_reports_toolchain_and_outdated(
    monkeypatch: Any,
) -> None:
    monkeypatch.setattr(
        manager,
        "detect_tools",
        lambda: manager.ToolVersions(bun="1.4.4", uv="0.5.0", python="3.14.7"),
    )
    monkeypatch.setattr(
        manager,
        "bun_outdated",
        lambda: [
            manager.DependencyStatus(
                name="react", current="18.3.1", update="18.3.1", latest="19.3.1"
            )
        ],
    )
    monkeypatch.setattr(
        manager,
        "audit_js",
        lambda: manager.AuditResult(ok=True, vulnerabilities=0, summary="No vulnerabilities"),
    )

    resp = client.get("/system/dependencies")
    assert resp.status_code == 200
    body = resp.json()
    assert body["tools"]["bun"] == "1.4.4"
    js = body["javascript"]
    assert js["outdated"][0]["name"] == "react"
    assert js["outdated"][0]["is_major_behind"] is True
    assert js["audit"]["ok"] is True


def test_get_dependencies_survives_bun_failure(monkeypatch: Any) -> None:
    monkeypatch.setattr(manager, "detect_tools", lambda: manager.ToolVersions())
    monkeypatch.setattr(
        manager,
        "bun_outdated",
        lambda: (_ for _ in ()).throw(RuntimeError("bun missing")),
    )
    monkeypatch.setattr(
        manager, "audit_js", lambda: manager.AuditResult(ok=False, summary="bun missing")
    )
    resp = client.get("/system/dependencies")
    assert resp.status_code == 200
    body = resp.json()
    assert body["javascript"]["outdated"] == []
    assert "bun missing" in body["javascript"]["error"]


def test_update_javascript_default_is_in_range(monkeypatch: Any) -> None:
    captured: dict[str, Any] = {}

    def fake_bun_update(*, latest: bool = False) -> manager.UpdateResult:
        captured["latest"] = latest
        return manager.UpdateResult(ok=True, command="bun update", log=["updated"])

    monkeypatch.setattr(manager, "bun_update", fake_bun_update)
    resp = client.post("/system/dependencies/update", json={"javascript": True})
    assert resp.status_code == 200
    body = resp.json()
    assert body["applied"]["javascript"]["ok"] is True
    assert captured["latest"] is False


def test_update_javascript_latest_flag(monkeypatch: Any) -> None:
    captured: dict[str, Any] = {}

    def fake_bun_update(*, latest: bool = False) -> manager.UpdateResult:
        captured["latest"] = latest
        return manager.UpdateResult(ok=True, command="bun update --latest")

    monkeypatch.setattr(manager, "bun_update", fake_bun_update)
    resp = client.post(
        "/system/dependencies/update", json={"javascript": True, "latest": True}
    )
    assert resp.status_code == 200
    assert captured["latest"] is True


def test_update_python_runs_uv(monkeypatch: Any) -> None:
    monkeypatch.setattr(
        manager,
        "uv_update",
        lambda: manager.UpdateResult(ok=True, command="uv lock --upgrade", log=["locked"]),
    )
    resp = client.post("/system/dependencies/update", json={"python": True})
    body = resp.json()
    assert body["applied"]["python"]["ok"] is True
    assert "python" in body["applied"]
    assert "javascript" not in body["applied"]
