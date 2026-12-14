# Flow file format

A 9Shift *flow* file (conventionally `*.nineshift.json`) is a saved canvas: the
graph plus the little things that make the workspace yours - node positions,
viewport, appearance, and panel layout.

The key design choice: **the `graph` block is exactly the engine's own graph
format.** A saved flow is therefore also a graph the CLI (or the
[headless API](headless.md)) can run directly:

```bash
uv run nineshift run my_flow.nineshift.json
```

This avoids two formats drifting apart - "save" costs nothing to implement on
the engine side, and a CLI-authored graph opens in the GUI with no conversion.

## Shape

```jsonc
{
  "format": "nineshift-flow",
  "version": 1,
  "name": "Address points - Q3 cleanup",
  "saved_at": "2026-11-19T14:03:00.000Z",

  // The engine-runnable graph.
  "graph": {
    "nodes": [
      { "id": "read1", "type": "read.csv", "params": { "path": "addresses.csv" } }
    ],
    "edges": [
      { "from": "read1", "to": "write1", "from_port": "out", "to_port": "in" }
    ]
  },

  // Canvas layout, keyed by node id. Missing entries are laid out fresh.
  "layout": {
    "nodes": { "read1": { "x": 120, "y": 80 }, "write1": { "x": 520, "y": 80 } },
    "viewport": { "x": 0, "y": 0, "zoom": 1 }
  },

  // Optional: the appearance you chose.
  "appearance": { "theme": "dark", "palette": "teal" }
}
```

| Field | Required | Notes |
|-------|----------|-------|
| `format` | yes (`"nineshift-flow"`) | Tags the file as a flow. A bare engine graph (no tag) is also accepted on open. |
| `version` | yes | Format version; `1`. A file written by a newer version is refused with a clear message. |
| `name` | yes | Human name, also used to suggest a safe filename on save. |
| `saved_at` | yes | ISO-8601 timestamp of the last save (informational). |
| `graph` | yes | `{nodes, edges}` - the engine's own graph format. |
| `layout.nodes` | no | `{ nodeId: {x, y} }` canvas positions. |
| `layout.viewport` | no | `{x, y, zoom}` pan/zoom to restore. |
| `appearance` | no | `{theme: "dark"|"light", palette}`. Older files without it still load. |

## Graph nodes and edges

- A **node** is `{ id, type, params }`. `id` is unique within the file; `type`
  is a registered node type id (e.g. `read.csv`, `row.filter`,
  `write.geopackage`); `params` is the node's configuration. `nineshift nodes`
  (CLI) or `GET /api/nodes` lists every type and its param schema.
- An **edge** is `{ from, to, from_port, to_port }`, connecting an output port
  of one node to an input port of another. Port names are the node type's
  declared ports; most nodes have a single `out`/`in` pair, while `row.filter`
  has `passed` / `failed` outputs and the join nodes have two inputs.

## Opening files safely

Because flow files are JSON and may be hand-edited or come from another
machine, the loader validates rather than trusting:

- invalid JSON, a missing/empty node list, a node without an `id` or `type`, or
  duplicate node ids are all rejected with a readable reason;
- a file tagged with a newer `version` is refused ("saved by a newer version");
- optional blocks (e.g. `appearance`) being absent is fine - an older file loads;
- unknown node types and edges pointing at missing nodes/ports are reported to
  the user (which nodes will not work), not silently dropped.

## Versioning

Bump `version` (and `FLOW_FORMAT` in `ui/src/workflow/flow.ts`) only when the
on-disk shape changes in a way an older reader cannot handle. Adding new
optional fields does not require a bump - old readers ignore them, and new
readers default them.