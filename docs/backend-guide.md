# Backend guide

9Shift's engine is **not** tied to one query engine. A *backend* owns the
session that runs a pipeline's work and the handful of engine-specific
operations every node needs - run SQL, register a relation, convert to Arrow,
write a file. DuckDB is the default and first backend, but the node graph,
nodes, and the three interfaces (GUI, headless, HTTP) all talk to a `Backend`,
never to DuckDB directly.

This is the seam that lets 9Shift be glue over many open-source tools rather
than a DuckDB wrapper: swap or add an engine without touching a single node.

## The contract

`nineshift.backends.base.Backend` is a small, coarse-grained ABC - *"a place to
run SQL over relations and move data in and out"*, not a query builder:

| Method | Purpose |
|--------|---------|
| `name` | Short id (e.g. `"duckdb"`); used by the registry and graphs. |
| `capabilities` | What this dialect supports (see below). |
| `require(capability)` | Raise if the dialect lacks a capability, naming the backend. |
| `ensure_ready()` | Prepare the session (load extensions, set options). Idempotent. |
| `sql(query)` | Run `query`, return a lazy relation/result handle. |
| `register(alias, relation)` | Expose `relation` under the SQL name `alias`. |
| `unregister(alias)` | Drop a previously registered alias. |
| `select_replacing(alias, columns, assignments)` | SELECT keeping every column, substituting expressions. |
| `select_excluding(alias, columns, drop)` | SELECT every column except `drop`. |
| `select_renaming(alias, columns, pairs)` | SELECT every column, renaming per `pairs`. |
| `cast_to(expression, logical_type)` | Render a cast in this dialect. |
| `to_arrow_table(relation)` | Materialize a relation as a `pyarrow.Table`. |
| `copy_to(relation, path, *, driver, srs=None)` | Write `relation` to `path` via the backend's export path. |

The handle returned by `sql()` is backend-specific and opaque: nodes pass it
back into `register` / `to_arrow_table` / `copy_to` rather than inspecting it.

### Dialect: the projection helpers

"Keep every column but change this one" is the most common thing a node does,
and every engine spells it differently. DuckDB has `SELECT * RENAME (...)`,
`* EXCLUDE (...)` and `* REPLACE (...)`; SQLite has none of them and must list
the columns out. Rather than teach every node both dialects, the three
projection helpers render that one SELECT list:

```python
rel = src.sql(
    src.engine.select_replacing(alias, src.schema.field_names(), {name: expr})
)
```

A node never writes `* EXCLUDE` itself. That is why the helpers take
`columns`: an engine that must enumerate the projection cannot discover the
input's shape, and guessing would silently drop columns.

### Dialect: capabilities

Some constructs have no portable equivalent at all - spatial SQL, `QUALIFY`,
higher-order list functions, `regexp_replace` flags. Those are declared, not
guessed:

```python
@dataclass(frozen=True)
class Capabilities:
    spatial: bool = False            # ST_* and spatial file drivers
    qualify: bool = False            # QUALIFY clause
    list_transform: bool = False     # list_transform with a lambda
    regexp_replace_flags: bool = False
    unnest: bool = False
```

A node that genuinely needs one calls `src.engine.require("spatial")` before
emitting the SQL. An engine without it then fails **at that node**, with the
backend's name in the message, instead of handing the engine a query it will
choke on three nodes later:

```
NotImplementedError: The sqlite backend does not support spatial, which this
node needs. Supported by sqlite: plain relational SQL only.
```

This is the honest boundary: a graph of attribute nodes runs on any backend,
and a graph that needs spatial functions says so where it needs them.

## The DuckDB backend

`nineshift.backends.duckdb_backend.DuckDBBackend` is the **only** module in the
engine that imports `duckdb`. Everything DuckDB-specific lives here, behind the
seam: the connection, the spatial extension, the `geometry_always_xy` axis
order, and the `COPY ... (FORMAT GDAL, DRIVER ...)` export.

```python
from nineshift.backends import DuckDBBackend, get_default_backend

backend = DuckDBBackend.create()      # new in-memory session, spatial ready
rel = backend.sql("SELECT 1 AS a")
backend.to_arrow_table(rel).to_pylist()   # [{'a': 1}]
```

`DuckDBBackend.create()` opens the connection and calls `ensure_ready()`, which
`INSTALL`/`LOAD spatial` and sets `geometry_always_xy = true`. You can wrap an
existing connection with `DuckDBBackend(connection=con)`; call `ensure_ready()`
(or the static `DuckDBBackend.ensure_spatial_on(con)`) before any GDAL I/O that
carries an SRS.

### DuckDB 2.0 notes

The project pins `duckdb>=2.0,<3.0`. Two 2.0 behaviors are handled for you
inside the backend, so node code stays version-agnostic:

- **`relation.arrow()` returns a `pyarrow.RecordBatchReader`**, not a `Table`.
  `to_arrow_table` drains it with `read_all()` so every caller gets one stable
  type.
- **GDAL I/O with an SRS requires `geometry_always_xy`.** `ensure_ready` sets
  it once; coordinates are stored `[EASTING, NORTHING]` internally.

If you add direct DuckDB usage outside the backend, you take on these concerns
yourself - which is exactly why the seam exists.

## How nodes reach a backend

Nodes never import DuckDB. They go through
`nineshift.engine.model.FeatureTable`, which carries the `backend` that produced
it and delegates the engine operations:

```python
table.sql("SELECT * FROM t")          # -> backend.sql(...)
table.register("alias")               # -> backend.register(...)
table.to_arrow()                      # -> backend.to_arrow_table(...)
table.persist(path, driver="GPKG", srs=...)   # -> backend.copy_to(...)
```

`FeatureTable` is a dataclass with `relation, schema, connection, crs,
geometry_field, provenance, backend`. In `__post_init__`, if you construct one
with only a `connection` (the legacy call shape), it backfills a
`DuckDBBackend` bound to that connection - so existing readers, writers, and
transforms keep working unchanged while still routing through the seam.

To require a specific backend, pass `backend=`; to assert none is set, check
`table.backend is None`.

## Using a backend directly

The package exposes a tiny factory surface in `nineshift.backends`:

```python
from nineshift.backends import (
    Backend,            # the ABC
    DuckDBBackend,      # the default implementation
    get_default_backend,    # -> a fresh default session (DuckDB unless overridden)
    register_backend,   # register a new Backend subclass under its .name
    available_backends, # -> sorted list of registered backend names
)
```

Register your own with the decorator form:

```python
from nineshift.backends import register_backend, Backend

@register_backend
class MyEngine(Backend):
    name = "myengine"
    # ... implement the six methods ...
```

## The second backend: SQLite (the proof)

DuckDB is the default, so a seam that only ever carries DuckDB would be
indistinguishable from no seam. `SQLiteBackend`
(`nineshift/backends/sqlite_backend.py`) exists to prove otherwise: stdlib SQLite,
no spatial, no DuckDB, and a graph's own `FeatureTable` runs on it.

```python
from nineshift.backends import SQLiteBackend

be = SQLiteBackend.create()
be.sql("CREATE TABLE people (name TEXT, age INTEGER)")
ft = FeatureTable(
    relation=be.sql("SELECT * FROM people"),
    schema=..., connection=be.connection, backend=be,
)
ft.engine.name          # "sqlite"
ft.engine.to_arrow_table(ft.sql("SELECT * FROM people"))
```

`nineshift/tests/test_second_backend.py` pins what that buys:

- plain relational SQL produces **identical results on both engines** (same
  query, same rows) - the portability claim, actually checked;
- **real nodes run on SQLite and match DuckDB row for row**: `field.remove`,
  `field.keep`, `rename.fields`, `field.manage` (add / remove / retype /
  rename), and `field.range_map` are each executed on both engines and compared;
- `register` / `to_arrow_table` / `copy_to` all work through the contract;
- `FeatureTable.engine` is the public accessor for the active backend.

### Where the boundary is (and why that is the point)

The proof also measures what is *not* portable, honestly:

| Capability | DuckDB | SQLite |
|---|---|---|
| Plain SQL, Arrow, CSV | yes | yes |
| Attribute nodes (add/drop/rename/retype/classify) | yes | **yes - same rows** |
| Spatial SQL (`ST_*`) | yes | **refuses by name** |
| Spatial drivers (GPKG, etc.) | yes | **refuses by name** |
| `QUALIFY`, `list_transform`, `UNNEST`, regex flags | yes | **refuses by name** |

**Refusing loudly is correct behavior.** SQLite raises `NotImplementedError`
naming the missing capability instead of writing an empty GeoPackage. That is
the engine's hard-error philosophy applied to engines: the failure lands on the
node that needs the capability, not three nodes downstream.

What is *not* a boundary any more is ordinary attribute work. Nodes no longer
call `src.connection.sql(...)`; they call `src.sql(...)` and ask the backend to
render add/drop/rename via the projection helpers. A new backend that
implements the contract can run the attribute catalog on day one.

## Writing a new backend

A new engine (an OGR/GDAL driver, a pandas engine, a DuckDB variant) implements
`Backend` and can sit in the same graph as any other. Checklist:

1. Subclass `Backend` and set `name`.
2. Declare `capabilities` honestly - an over-broad claim produces wrong SQL
   rather than a clear refusal.
3. Implement the methods. Keep `ensure_ready` idempotent.
4. Implement the three projection helpers. If your engine has native
   rename/exclude/replace syntax, use it; otherwise enumerate `columns`, which
   is why they are parameters.
5. Keep the `sql()` handle opaque - only your own `register`/`to_arrow_table`/
   `copy_to` should interpret it.
6. Make `to_arrow_table` always return a `pyarrow.Table` (drain a reader if your
   engine hands back a `RecordBatchReader`).
7. Register the class (`register_backend(MyEngine)` or the decorator).
8. Add a test under `nineshift/tests/` mirroring `test_backends.py`: contract
   surface, round-trip through `sql` → `to_arrow_table`, a `FeatureTable` that
   carries your backend, and - the valuable one - a real node run on your
   engine and compared against DuckDB.

The contract is deliberately coarse. If you find yourself wanting a richer
interface, prefer composing the existing methods over widening the ABC - the
seam's value is that it stays small enough to reimplement.