# The 9Shift interface

9Shift is a single-page desktop app served locally: the FastAPI process serves
both the API and the built UI on <http://127.0.0.1:8000>. There is no canvas
editor in 9Shift - the interface is the NG911 workflow (the engine can still be
driven as a graph from Python or the HTTP API; see the other docs).

## Starting it

Development runs two processes:

```bash
uv run uvicorn nineshift.api.main:app --port 8000
bun run --cwd ui dev        # open http://localhost:5173
```

The dev server proxies `/api/*` to port 8000. A production-style build serves
everything from one process:

```bash
bun run --cwd ui build
uv run uvicorn nineshift.api.main:app --port 8000   # open http://127.0.0.1:8000
```

## The shell

The header holds:

- the 9Shift lockup,
- the two modes: **Transform** and **Validate output**,
- the version, the light/dark toggle, **Help** (the built-in user guide) and
  **About**,
- a status line for the current engine run (`Ready`, `Transforming…`,
  `Done`, `Failed`).

Below it is the active view.

## Transform

The six-step wizard: carrier and agency, layer and source, field mapping,
layer questions, preview, run and package. A run writes one NENA layer as a
FileGDB and a GeoPackage and adds it to the delivery list; packaging merges the
delivery into one FileGDB and one GeoPackage inside a zip with a manifest.
The full walkthrough is in the [user guide](guide/02-transform-wizard.md).

## Validate output

Point it at a finished `.gdb`/`.gpkg`, pick a layer (or check every NENA layer
in the file), and read the report grouped by carrier severity. Flagged features
can be exported to their own GeoPackage for cleanup. See
[Validating output](guide/04-validate.md).

## Themes

The sun/moon button switches light and dark mode; the choice is remembered.
Both palettes are contrast-checked, and light mode uses warm paper neutrals
rather than pure white.
