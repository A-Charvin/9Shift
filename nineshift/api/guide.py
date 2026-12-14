"""``/guide`` - the Markdown user guide shipped beside the app.

The guide lives in ``docs/guide`` as plain Markdown (versioned with the
code, rendered by the UI's Help dialog). Only files directly in that
folder with simple names are served - the endpoint never reads arbitrary
paths.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

__all__ = ["router"]

router = APIRouter(tags=["guide"])

_GUIDE_DIR = Path(__file__).resolve().parents[2] / "docs" / "guide"
_PAGE = re.compile(r"^[A-Za-z0-9_-]+$")
_FIGURE = re.compile(r"^[A-Za-z0-9_-]+\.svg$")


def _title(path: Path) -> str | None:
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("# "):
                return line[2:].strip()
    except OSError:  # pragma: no cover - unreadable file
        return None
    return None


@router.get("/guide")
def guide_pages() -> dict[str, Any]:
    """Every guide page (id + title), README first then numbered pages."""
    if not _GUIDE_DIR.is_dir():  # pragma: no cover - guide always ships
        return {"pages": []}
    pages = [
        {"id": path.stem, "title": _title(path) or path.stem}
        for path in _GUIDE_DIR.glob("*.md")
    ]
    pages.sort(key=lambda page: (page["id"] != "README", page["id"]))
    return {"pages": pages}


@router.get("/guide/figures/{name}")
def guide_figure(name: str) -> FileResponse:
    """One inline-SVG figure used by a guide page."""
    if not _FIGURE.match(name):
        raise HTTPException(status_code=400, detail="Invalid figure name.")
    path = _GUIDE_DIR / "figures" / name
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"No guide figure {name!r}.")
    return FileResponse(path, media_type="image/svg+xml")


@router.get("/guide/{page}")
def guide_page(page: str) -> dict[str, Any]:
    """One guide page's Markdown text."""
    if not _PAGE.match(page):
        raise HTTPException(status_code=400, detail="Invalid guide page.")
    path = _GUIDE_DIR / f"{page}.md"
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"No guide page {page!r}.")
    return {"id": page, "markdown": path.read_text(encoding="utf-8")}
