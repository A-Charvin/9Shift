"""Live-server smoke test for the Phase 3 API.

Cross-platform companion to ``api_smoke.sh``. Expects a running server::

    uv run uvicorn nineshift.api.main:app --port 8099 &
    uv run python nineshift/tests/api_smoke.py http://127.0.0.1:8099

Exercises root, /nodes, /schema/propagate, async /run (poll to completion),
and Arrow /preview. Exits non-zero on the first failed check.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import urllib.request
from typing import Any

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8099"
FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
ADDR = os.path.join(FIXTURES, "addresses.csv")


def _get(path: str) -> Any:
    with urllib.request.urlopen(f"{BASE}{path}") as r:
        body = r.read()
        return json.loads(body) if r.headers.get_content_type() == "application/json" else body


def _post(path: str, data: dict[str, Any]) -> Any:
    req = urllib.request.Request(
        f"{BASE}{path}",
        data=json.dumps(data).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req) as r:
        return json.load(r)


def _check(name: str, cond: bool) -> None:
    print(f"{'PASS' if cond else 'FAIL'} {name}")
    if not cond:
        raise SystemExit(1)


def main() -> None:
    _check("GET /api/health", _get("/api/health").get("name") == "9Shift API")

    nodes = _get("/nodes")["nodes"]
    _check("GET /nodes has read.csv", any(n["type_id"] == "read.csv" for n in nodes))

    prop = _post(
        "/schema/propagate",
        {
            "nodes": [
                {
                    "id": "read1",
                    "type": "read.csv",
                    "params": {
                        "path": ADDR,
                        "x_field": "LONGITUDE",
                        "y_field": "LATITUDE",
                        "source_crs": 4326,
                    },
                }
            ],
            "edges": [],
            "params": {},
        },
    )
    _check("POST /schema/propagate", "read1:out" in prop["schemas"])

    out = os.path.join(tempfile.gettempdir(), "api_smoke_live.gpkg")
    if os.path.exists(out):
        os.remove(out)
    job_id = _post(
        "/run",
        {
            "nodes": [
                {
                    "id": "read1",
                    "type": "read.csv",
                    "params": {
                        "path": ADDR,
                        "x_field": "LONGITUDE",
                        "y_field": "LATITUDE",
                        "source_crs": 4326,
                    },
                },
                {
                    "id": "write1",
                    "type": "write.geopackage",
                    "params": {"path": out, "target_crs": 26915},
                },
            ],
            "edges": [{"from": "read1", "to": "write1", "from_port": "out", "to_port": "in"}],
            "params": {},
        },
    )["job_id"]
    _check("POST /run returns job id", bool(job_id))

    status = "pending"
    for _ in range(120):
        status = _get(f"/run/{job_id}")["status"]
        if status in ("success", "error"):
            break
        time.sleep(0.5)
    _check(f"job {job_id} succeeded (status={status})", status == "success")
    _check("GeoPackage written", os.path.exists(out))

    preview = _get(f"/preview/{job_id}/read1?port=out")
    _check("GET /preview returns Arrow bytes", isinstance(preview, bytes) and len(preview) > 0)

    print("\nAll live API smoke checks passed.")


if __name__ == "__main__":
    main()
