"""9Shift FastAPI application.

Wires the API routers together and configures CORS so the Phase 4 Vite dev
server (``http://localhost:5173``) can call the engine during development.

Run with::

    uv run uvicorn nineshift.api.main:app --reload
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from nineshift.api import browse, functions, guide, ng911, nodes, run, schema_propagate, system

__all__ = ["app"]

app = FastAPI(
    title="9Shift API",
    version="0.1.0",
    description="Offline-first visual data transformation - engine API.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(nodes.router)
app.include_router(functions.router)
app.include_router(schema_propagate.router)
app.include_router(run.router)
app.include_router(system.router)
app.include_router(browse.router)
app.include_router(guide.router)
app.include_router(ng911.router)

# The built UI calls /api/... (the Vite dev proxy strips the prefix; the
# packaged app has no proxy). Alias the same routers under /api, hidden from
# the schema so the documented API stays single.
for _module in (nodes, functions, schema_propagate, run, system, browse, guide, ng911):
    app.include_router(_module.router, prefix="/api", include_in_schema=False)


@app.get("/api/health", include_in_schema=False)
def health() -> dict[str, str]:
    """Minimal liveness endpoint."""
    return {"name": "9Shift API", "version": app.version}


#: The built UI. In a distribution it sits beside the app (the launcher sets
#: NINESHIFT_UI_DIR); in development the Vite server is used and this mount is
#: absent until a build exists.
_UI_DIR = Path(
    os.environ.get("NINESHIFT_UI_DIR")
    or Path(__file__).resolve().parents[2] / "ui" / "dist"
)

# Mounted last so every API route above wins. html=True serves index.html
# for "/".
if _UI_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(_UI_DIR), html=True), name="ui")
