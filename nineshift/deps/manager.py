"""Toolchain + dependency management for 9Shift's in-app self-update.

Two ecosystems are managed from inside the app:

* **JavaScript** - a vendored portable Bun (``tools/bun/bun.exe``) drives
  ``bun outdated`` / ``bun update`` / ``bun audit`` inside ``ui/``.
* **Python** - ``uv lock --upgrade`` refreshes ``uv.lock``.

Updates are deliberately two-tier. The default is *in-range* only (semver-safe);
``latest=True`` opts into crossing major versions.

Everything that touches a subprocess funnels through :func:`_run`, which never
raises for a missing executable - it reports the failure as an ``error`` string so
callers can decide whether that is fatal. Callers that *do* treat it as fatal
raise :class:`RuntimeError` with an actionable message; every other failure is
returned as data (``UpdateResult`` / ``AuditResult``) so the UI can show it.
"""

from __future__ import annotations

import platform
import re
import shutil
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = [
    "AuditResult",
    "DependencyStatus",
    "ToolVersions",
    "UpdateResult",
    "audit_js",
    "bun_outdated",
    "bun_update",
    "detect_tools",
    "parse_outdated_table",
    "uv_update",
]

# ``nineshift/deps/manager.py`` -> repository root.
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_UI_DIR = _PROJECT_ROOT / "ui"
_VENDORED_BUN = _PROJECT_ROOT / "tools" / "bun" / "bun.exe"

_BOX_SEP = "│"
_VERSION_RE = re.compile(r"^[vV]?(\d+)")
_VULN_COUNT_RE = re.compile(r"(\d+)\s+vulnerabilit", re.IGNORECASE)
_AUDIT_BANNER_RE = re.compile(r"^bun\s+audit\s+v", re.IGNORECASE)
_TRAILING_PARENS_RE = re.compile(r"\s*\([^)]*\)\s*$")


# --------------------------------------------------------------------------- #
# Result types
# --------------------------------------------------------------------------- #


def _major(version: str) -> int | None:
    """Return the leading major number of ``version``, or ``None`` if absent."""
    match = _VERSION_RE.match(version.strip())
    return int(match.group(1)) if match else None


@dataclass(frozen=True)
class DependencyStatus:
    """One outdated package as reported by ``bun outdated``."""

    name: str
    current: str
    update: str
    latest: str
    is_dev: bool = False

    @property
    def is_major_behind(self) -> bool:
        """True when ``latest`` crosses a major version beyond ``current``."""
        current = _major(self.current)
        latest = _major(self.latest)
        if current is None or latest is None:
            return False
        return latest > current


@dataclass(frozen=True)
class ToolVersions:
    """Detected toolchain versions. ``None`` means "not installed"."""

    bun: str | None = None
    uv: str | None = None
    python: str | None = None

    def to_json(self) -> dict[str, str | None]:
        return {"bun": self.bun, "uv": self.uv, "python": self.python}


@dataclass(frozen=True)
class UpdateResult:
    """Outcome of an update command, with its log for display."""

    ok: bool
    command: str
    log: list[str] = field(default_factory=list)
    error: str | None = None

    def to_json(self) -> dict[str, object]:
        return {"ok": self.ok, "command": self.command, "log": self.log, "error": self.error}


@dataclass(frozen=True)
class AuditResult:
    """Outcome of ``bun audit``."""

    ok: bool
    vulnerabilities: int = 0
    summary: str = ""
    log: list[str] = field(default_factory=list)

    def to_json(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "vulnerabilities": self.vulnerabilities,
            "summary": self.summary,
            "log": self.log,
        }


# --------------------------------------------------------------------------- #
# Subprocess plumbing
# --------------------------------------------------------------------------- #


def _run(cmd: list[str], **kwargs: Any) -> tuple[int, list[str], str | None]:
    """Run ``cmd`` and return ``(returncode, stdout_lines, error)``.

    Never raises for a missing or unusable executable: ``OSError`` becomes the
    ``error`` string. A non-zero exit that wrote to stderr also surfaces stderr
    as ``error`` so callers can show the real reason.
    """
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            **kwargs,
        )
    except OSError as exc:
        return (1, [], str(exc))

    stdout = proc.stdout or ""
    stderr = (proc.stderr or "").strip()
    error = (stderr or None) if proc.returncode != 0 else None
    return (proc.returncode, stdout.splitlines(), error)


def _bun_cmd() -> str:
    """Path to the vendored Bun, falling back to one on ``PATH``.

    Raises:
        FileNotFoundError: when neither the vendored copy nor a PATH copy exists.
    """
    if _VENDORED_BUN.exists():
        return str(_VENDORED_BUN)
    found = shutil.which("bun")
    if found:
        return found
    raise FileNotFoundError(
        f"bun not found (looked for the vendored copy at {_VENDORED_BUN} and on PATH)"
    )


def _python_version() -> str:
    """Version of the interpreter running 9Shift."""
    return platform.python_version()


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #


def parse_outdated_table(lines: str | Sequence[str]) -> list[DependencyStatus]:
    """Parse the box-drawing table printed by ``bun outdated``.

    Accepts either the raw multi-line output or an already-split sequence of
    lines. The banner (``bun outdated vX.Y.Z``), the header row and the border
    rows are skipped; anything that is not a four-column row is ignored.
    """
    raw_lines = lines.splitlines() if isinstance(lines, str) else list(lines)
    deps: list[DependencyStatus] = []

    for raw in raw_lines:
        if _BOX_SEP not in raw:
            continue
        cells = [cell.strip() for cell in raw.split(_BOX_SEP)]
        if cells and cells[0] == "":
            cells = cells[1:]
        if cells and cells[-1] == "":
            cells = cells[:-1]
        if len(cells) != 4:
            continue

        name, current, update, latest = cells
        if not name or name.lower() == "package":
            continue

        is_dev = name.lower().endswith("(dev)")
        if is_dev:
            name = name[: -len("(dev)")].strip()

        deps.append(
            DependencyStatus(
                name=name,
                current=current,
                update=update,
                latest=latest,
                is_dev=is_dev,
            )
        )

    return deps


def _count_vulnerabilities(lines: Sequence[str]) -> int:
    """Count vulnerabilities from ``bun audit`` output lines (0 when clean)."""
    count = 0
    for line in lines:
        match = _VULN_COUNT_RE.search(line)
        if match:
            count = int(match.group(1))
    return count


def _audit_summary(lines: Sequence[str]) -> str:
    """Pick the meaningful summary line, skipping the version banner."""
    meaningful = [
        stripped
        for line in lines
        if (stripped := line.strip()) and not _AUDIT_BANNER_RE.match(stripped)
    ]
    return meaningful[-1] if meaningful else "bun audit produced no output"


def _clean_uv_version(line: str) -> str:
    """Turn ``uv 0.5.1 (abc)`` into ``0.5.1``."""
    text = line.strip()
    if text.lower().startswith("uv "):
        text = text[3:].strip()
    return _TRAILING_PARENS_RE.sub("", text).strip()


# --------------------------------------------------------------------------- #
# JavaScript (Bun)
# --------------------------------------------------------------------------- #


def bun_outdated() -> list[DependencyStatus]:
    """List outdated UI packages.

    Raises:
        RuntimeError: when Bun cannot be run or exits non-zero.
    """
    rc, lines, error = _run([_bun_cmd(), "outdated"], cwd=str(_UI_DIR))
    if error is not None:
        raise RuntimeError(f"bun outdated failed: {error}")
    if rc != 0:
        raise RuntimeError(f"bun outdated exited {rc}")
    return parse_outdated_table(lines)


def bun_update(*, latest: bool = False) -> UpdateResult:
    """Update UI packages in range, or across majors when ``latest`` is set."""
    cmd = [_bun_cmd(), "update"]
    if latest:
        cmd.append("--latest")
    command = " ".join(cmd)

    rc, lines, error = _run(cmd, cwd=str(_UI_DIR))
    ok = rc == 0 and error is None
    if not ok and error is None:
        error = f"bun update exited {rc}"
    return UpdateResult(ok=ok, command=command, log=lines, error=error)


def audit_js() -> AuditResult:
    """Audit UI packages for known vulnerabilities."""
    rc, lines, error = _run([_bun_cmd(), "audit"], cwd=str(_UI_DIR))
    vulnerabilities = _count_vulnerabilities(lines)

    if error is not None:
        return AuditResult(ok=False, vulnerabilities=vulnerabilities, summary=error, log=lines)

    return AuditResult(
        ok=rc == 0 and vulnerabilities == 0,
        vulnerabilities=vulnerabilities,
        summary=_audit_summary(lines),
        log=lines,
    )


# --------------------------------------------------------------------------- #
# Python (uv)
# --------------------------------------------------------------------------- #


def uv_update() -> UpdateResult:
    """Refresh ``uv.lock`` via ``uv lock --upgrade``."""
    command = "uv lock --upgrade"
    uv = shutil.which("uv")
    if uv is None:
        return UpdateResult(
            ok=False,
            command=command,
            log=[],
            error="uv not found on PATH - install uv or add it to PATH to update Python deps",
        )

    rc, lines, error = _run([uv, "lock", "--upgrade"], cwd=str(_PROJECT_ROOT))
    ok = rc == 0 and error is None
    if not ok and error is None:
        error = f"uv lock --upgrade exited {rc}"
    return UpdateResult(ok=ok, command=command, log=lines, error=error)


# --------------------------------------------------------------------------- #
# Detection
# --------------------------------------------------------------------------- #


def detect_tools() -> ToolVersions:
    """Report the versions of the toolchain 9Shift can see."""
    bun: str | None = None
    try:
        bun_cmd = _bun_cmd()
    except FileNotFoundError:
        bun_cmd = None
    if bun_cmd is not None:
        rc, lines, error = _run([bun_cmd, "--version"], cwd=str(_UI_DIR))
        if rc == 0 and error is None and lines:
            bun = lines[0].strip()

    uv: str | None = None
    uv_cmd = shutil.which("uv")
    if uv_cmd is not None:
        rc, lines, error = _run([uv_cmd, "--version"], cwd=str(_PROJECT_ROOT))
        if rc == 0 and error is None and lines:
            uv = _clean_uv_version(lines[0])

    return ToolVersions(bun=bun, uv=uv, python=_python_version())
