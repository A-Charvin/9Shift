# 9Shift

![9Shift](docs/assets/reveal-v2-poster.png)

A free, open-source, offline-first NG911 data transformer for Canadian
municipal GIS teams. 9Shift turns rough address and road data into
carrier-ready NENA GIS Data Model v3 (Canadian profile) deliveries, and checks
finished files the way a carrier would - all on your own machine, with no
network at runtime.

It runs on a general data engine (DuckDB + GDAL) that also works headless from
Python, but the app itself is the NG911 workflow.

## What it does

- **Transform** - a guided wizard converts one NENA layer at a time (19
  layers) from a file or a live ArcGIS service. It suggests field matches,
  converts values into the NENA domains, derives parity and NGUIDs, parses
  full-text addresses, and writes an exact-schema FileGDB and GeoPackage.
- **Validate** - checks finished `.gdb`/`.gpkg` files against the data model
  and the carrier severity tables (declared schema metadata, identity,
  geometry, address ranges and parity, cross-layer checks), for one layer or
  a whole delivery, and exports the flagged features for source cleanup.
- **Deliver** - collects layers into a delivery, merges them into one FileGDB
  and one GeoPackage, and packages them with a manifest (plus per-NGUID
  snapshots for later delta updates).
- **Help** - the user guide is built into the app.

## Status

Under active development (0.9.2, pre-production pilot). The NG911 workflow is
functionally complete; distribution packaging and auto-update are the
remaining milestones. See [CHANGELOG.md](CHANGELOG.md).

## Known limitations

- **One manifest profile per delivery.** Layers from several authorities are
  kept separate (keyed by layer + place, one FileGDB per authority), but the
  package manifest records the profile of the authority that was configured
  last.
- **Source data problems are surfaced, not invented.** Missing names or
  ranges, invalid domain values and junk separators are flagged (and known
  spellings converted), but 9Shift never fabricates values - those must be
  fixed at the source by the data owner.
- **Format limits are reported, not hidden.** FileGDB DateTime carries no
  time-zone offset, and constraints such as NOT NULL cannot be applied over
  existing NULL values; Validate reports them.
- **Big layers take a while to read.** Tens of thousands of rows from a live
  ArcGIS service take minutes; writing is fast.

## Running from source

Prerequisites:

- Python 3.11+ with [uv](https://docs.astral.sh/uv/)
- [Bun](https://bun.sh) for the UI build (a local `tools/bun` is used when
  present)
- Windows for exact-schema NG911 output: the GDAL bindings are a Windows
  dependency, elsewhere the writer falls back to a plain GDAL write

```bash
uv sync            # create the environment and install dependencies
uv run nineshift --help
uv run pytest      # run the test suite
```

Run the app:

```bash
# Development: the engine API and the Vite UI as two processes
uv run uvicorn nineshift.api.main:app --port 8000
bun run --cwd ui dev            # open http://localhost:5173

# Production-style: one process serves the built UI and the API
bun run --cwd ui build
uv run uvicorn nineshift.api.main:app --port 8000   # open http://127.0.0.1:8000
```

Quality gates (ruff, mypy, pytest, UI typecheck/lint/tests/build):

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\check.ps1
```

## Distribution

`scripts/build-dist.ps1` assembles the unzip-and-run folder (Python runtime,
app, built UI, vendored DuckDB extensions, launcher) - see
[docs/distribution.md](docs/distribution.md).

## Documentation

- [User guide](docs/guide/README.md) - step-by-step use of the app.
- [The 9Shift interface](docs/gui.md) - the shell, the two modes, themes.
- [Architecture](docs/architecture.md) - how the code is organised.
- [Distribution](docs/distribution.md) - building the shippable folder.
- [Headless Python API](docs/headless.md) - build and run graphs in a script.
- [HTTP API](docs/http-api.md) - drive the engine over HTTP.
- [Flow file format](docs/flow-format.md) - the `*.nineshift.json` save format.
- [Backend guide](docs/backend-guide.md) - the pluggable backend seam.
- [Node authoring](docs/node-authoring.md) - writing your own node.

## The engine, headless

The engine is a Python package, so it can be scripted directly - for
automation or CI. This example reads a CSV of address points, builds geometry
from its lat/long columns, and writes a GeoPackage:

```python
import nineshift

wf = (
    nineshift.Workflow()
    .add("read1", "read.csv", path="addresses.csv",
         x_field="LONGITUDE", y_field="LATITUDE", source_crs=4326)
    .add("write1", "write.geopackage", path="out/addresses.gpkg", target_crs=26915)
    .connect("read1", "write1")
)
result = nineshift.run(wf, cache_dir=".nineshift-cache")
print(nineshift.rows(result, "write1"))
```

## License

MIT - see [LICENSE](LICENSE).
