# HTTP API

9Shift's engine is also exposed over HTTP (FastAPI), so any client - the
desktop UI, a script, or a CI job - can drive it. The browser UI calls `/api/*`;
the Vite dev server proxies `^/api` → `` before forwarding, so backend routes
are mounted at `/nodes`, `/run`, `/system/fs/list`, etc.

## Running the server

```bash
uv run uvicorn nineshift.api.main:app --host 127.0.0.1 --port 8000
```

Interactive docs are then at <http://127.0.0.1:8000/docs>.

> Only one uvicorn can hold port 8000. If a newly added route 404s, a stale
> backend from an earlier session is likely still bound to the port - check
> `netstat -ano | findstr ":8000"` and stop the old process.

## Endpoints

### Catalog

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/` | Liveness (`{name, version}`). |
| `GET` | `/nodes` | Every registered node type: `{type_id, display_name, category, params_schema, inputs, outputs}`. |

### Schema propagation (no execution)

| Method | Path | Purpose |
|--------|------|---------|
| `POST` | `/schema/propagate` | Body: a graph (`{nodes, edges, params?}`). Returns `{schemas: {"<node_id>:<port>": SchemaJson}, errors: {"<node_id>": SchemaErrorJson}}`. Downstream of an errored node is marked `upstream_error`. Used for the UI's live field lists and error hints. |
| `GET` | `/schema/peek` | Auto-detect a file: `?path=&delimiter=`. Returns `{path, delimiter, encoding, fields[], suggestions{x_field, y_field}}` from the engine's own `peek_csv`. |

### Runs (asynchronous)

| Method | Path | Purpose |
|--------|------|---------|
| `POST` | `/run` | Body: a graph. Starts an async job, returns `202` with a `job_id`. An invalid graph returns `422`. |
| `GET` | `/run/{job_id}` | Job status (`pending → running → success\|error`) plus the captured log and summary. |
| `GET` | `/preview/{job_id}/{node_id}` | The node's output as an Arrow IPC stream (`application/vnd.apache.arrow.stream`); `?port=` selects the port. |
| `GET` | `/preview/{job_id}/{node_id}/rows` | The node's output as JSON rows (handy for quick inspection without decoding Arrow). |

### Flow files (server-side save/load)

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/flows/list` | List saved flows in the flows directory. |
| `GET` | `/flows/read` | Read one flow document. |
| `POST` | `/flows/save` | Save a flow document. |
| `DELETE` | `/flows` | Delete a saved flow. |

See the [flow file format](flow-format.md).

### System

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/system/fs/list` | Directory listing for the server-side file browser (`?path=`, `?show_hidden=`). Dirs-then-files, alpha-sorted; `404` missing, `400` if a file is passed. |
| `GET` | `/system/dependencies` | Detected Bun / uv / Python versions and outdated deps (backing the in-app Dependencies panel). |
| `POST` | `/system/dependencies/update` | Update JS (`bun update`) and/or Python (`uv lock --upgrade`) deps. Opt-in per ecosystem; `latest: true` crosses major versions. |

## Scripting over HTTP

Because runs are async jobs, a script submits a graph and polls to completion:

```python
import time, httpx

client = httpx.Client(base_url="http://127.0.0.1:8000")
graph = {"nodes": [...], "edges": [...]}

job = client.post("/run", json=graph).json()
job_id = job["job_id"]

while True:
    status = client.get(f"/run/{job_id}").json()
    if status["status"] in ("success", "error"):
        break
    time.sleep(0.2)

if status["status"] == "success":
    rows = client.get(f"/preview/{job_id}/write1/rows").json()
    print(rows)
```

For in-process automation without a server, prefer the
[headless Python API](headless.md) - it runs the same engine directly.