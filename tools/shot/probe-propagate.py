"""Probe POST /schema/propagate with a real two-node graph.

Confirms the engine infers the reader's schema, propagates it through the
filter, and reports a hint for a bad expression.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx

FIXTURE = str(Path("portage/tests/fixtures/addresses.csv").resolve())
BASE = "http://127.0.0.1:8000"


def graph(expr: str) -> dict:
    return {
        "nodes": [
            {"id": "read_1", "type": "read.csv", "params": {"path": FIXTURE}},
            {
                "id": "filter_1",
                "type": "row.filter",
                "params": {"expression": expr},
            },
        ],
        "edges": [
            {
                "source": "read_1",
                "target": "filter_1",
                "sourceHandle": "out",
                "targetHandle": "in",
            }
        ],
    }


def show(label: str, body: dict) -> None:
    schemas = body.get("schemas", {})
    errors = body.get("errors", {})
    print(f"\n=== {label} ===")
    print(f"schema keys: {sorted(schemas)}")
    for key in sorted(schemas):
        fields = schemas[key].get("fields", [])
        geom = schemas[key].get("geometry_field")
        crs = schemas[key].get("crs")
        names = [f["name"] for f in fields][:8]
        print(f"  {key}: {len(fields)} fields {names} geom={geom} crs={crs}")
    print(f"errors: {json.dumps(errors, indent=2)[:600]}")


def main() -> None:
    with httpx.Client(base_url=BASE, timeout=60) as client:
        r = client.post("/schema/propagate", json=graph("STATE = 'MN'"))
        r.raise_for_status()
        show("good expression", r.json())

        r = client.post("/schema/propagate", json=graph("STAE = 'MN'"))
        r.raise_for_status()
        show("typo'd field (expect a did-you-mean hint)", r.json())


if __name__ == "__main__":
    main()
