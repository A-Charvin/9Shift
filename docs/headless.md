# Headless Python API

9Shift's engine is a normal Python package, so you can build and run
graphs from a script - no GUI, no server - for automation, CI, or scheduled
batch jobs. This is the same engine the desktop UI and the HTTP API use.

## Install

```bash
uv sync            # create the environment and install dependencies
```

Then `import nineshift` in any script run with that environment
(`uv run python your_script.py`).

## Build a workflow in code

`nineshift.Workflow` is a small fluent builder. Add nodes with `.add(...)`
(keyword arguments become the node's params) and wire them with `.connect(...)`.
Ports may be omitted on a connection for linear graphs; name them for
multi-port nodes such as `row.filter` (`passed` / `failed`).

```python
import nineshift

wf = (
    nineshift.Workflow()
    .add("read1", "read.csv", path="addresses.csv",
         x_field="LONGITUDE", y_field="LATITUDE", source_crs=4326)
    .add("filter1", "row.filter",
         expression="STREET_NAME IS NOT NULL AND LATITUDE IS NOT NULL",
         emit_failed=False)
    .add("create1", "field.create", name="FULL_ADDRESS",
         expression="HOUSE_NUM || ' ' || STREET_NAME", type="varchar")
    .add("write1", "write.geopackage", path="out/addresses.gpkg", target_crs=26915)
    .connect("read1", "filter1")
    .connect("filter1", "create1", from_port="passed")
    .connect("create1", "write1")
)
```

The builder is optional sugar. `run`, `propagate`, and friends also accept:

- a plain graph `dict` - `{"nodes": [{"id", "type", "params"}], "edges": [...]}` -
  exactly the engine's and the CLI's own format (see `workflows/vertical_slice.yaml`);
- an already-parsed `nineshift.engine.executor.Workflow`.

## Run it and read results

```python
result = nineshift.run(wf)                 # returns an ExecutionResult

# One output file written by the graph:
#   out/addresses.gpkg

# Read any node's output as a list of row dicts:
rows = nineshift.rows(result, "write1")    # [{'ADDRESS_ID': 1, ...}, ...]
print(len(rows))                         # 7

# Or get the lazy FeatureTable for Arrow / counts / schema:
table = nineshift.output(result, "create1")
print(table.count(), table.columns(), table.crs)
```

### Caching

Pass a `cache_dir` to cache each node's output on disk. Re-running an unchanged
graph is effectively instant:

```python
result = nineshift.run(wf, cache_dir=".nineshift-cache")   # first run: everything runs
again = nineshift.run(wf, cache_dir=".nineshift-cache")    # second run: "0 ran, N cached"
```

### Variables (`${name}` params)

Any param string may contain `${name}` placeholders, substituted at run time:

```python
wf = (
    nineshift.Workflow()
    .add("read1", "read.csv", path="${src}", x_field="LONGITUDE",
         y_field="LATITUDE", source_crs=4326)
    .add("write1", "write.geopackage", path="${dst}", target_crs=26915)
    .connect("read1", "write1")
)
nineshift.run(wf, variables={"src": "addresses.csv", "dst": "out.gpkg"})
```

## Run a YAML workflow file

The headless equivalent of the CLI:

```python
result = nineshift.run_file("workflows/vertical_slice.yaml", cache_dir=".nineshift-cache")
```

## Inspect schemas without running

`propagate` returns the predicted output schema of every port plus any per-node
errors - the same data the UI's live schema propagation uses:

```python
preview = nineshift.propagate(wf)
preview["schemas"]   # {"create1:out": {...}, ...}
preview["errors"]    # {"filter1": {"message": ..., "hint": ...}}
```

## Errors

Invalid graphs raise, with a user-facing message and an optional "did you mean"
hint (all from `nineshift.engine.schema.SchemaError`):

- `WorkflowError` - structurally invalid graph (bad edge, cycle, missing id).
- `NodeRunError` (a `SchemaError` subclass) - a node failed during a run; it
  carries `.result` so you can still see which nodes succeeded.

```python
from nineshift.engine.executor import WorkflowError
from nineshift.engine.schema import SchemaError

try:
    nineshift.run(wf)
except SchemaError as exc:
    print(exc.message, exc.hint)
```

## API reference

| Call | Purpose |
|------|---------|
| `nineshift.Workflow()` | Fluent builder: `.add(id, type, **params)`, `.connect(src, dst, from_port=None, to_port=None)`, `.to_dict()`, `.to_engine()` |
| `nineshift.run(graph, *, variables=None, cache_dir=None)` | Execute a builder / dict / engine Workflow → `ExecutionResult` |
| `nineshift.run_file(path, *, variables=None, cache_dir=None)` | Load a YAML workflow and run it |
| `nineshift.propagate(graph, *, variables=None)` | Schema propagation without executing → `{"schemas", "errors"}` |
| `nineshift.output(result, node_id, port=None)` | One node's `FeatureTable` (auto-selects the primary port if omitted) |
| `nineshift.rows(result, node_id, port=None)` | One node's output as `list[dict]` |
| `nineshift.ExecutionResult` | `.tables`, `.records`, `.ran`, `.cached`, `.summary()` |
| `nineshift.FeatureTable` | `.count()`, `.columns()`, `.to_arrow()`, `.schema`, `.crs`, `.geometry_field` |

The headless surface is re-exported lazily from the top-level package, so
`import nineshift` stays cheap; the engine's heavier dependencies load only when
you first call into it.