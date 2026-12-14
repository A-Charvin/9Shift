# 9Shift architecture

How the pieces fit together. The internal NG911 working brief is kept
outside the public repository; this file is the map of the code.

## Runtime shape

```
┌────────────────────────────┐        HTTP (localhost)        ┌──────────────────────────────┐
│  Desktop UI                │  ───────────────────────────►  │  FastAPI app                 │
│  React + Vite (ui/)        │  ◄───────────────────────────  │  nineshift/api/main.py       │
│  built to static assets    │        JSON                    │                              │
└────────────────────────────┘                                └──────────────┬───────────────┘
                                                                             │ in-process
                                                              ┌──────────────▼───────────────┐
                                                              │  Engine                     │
                                                              │  nineshift/engine           │
                                                              │  workflow nodes + executor  │
                                                              └──────────────┬───────────────┘
                                                                             │ SQL / COPY
                                                              ┌──────────────▼───────────────┐
                                                              │  DuckDB (spatial ext)       │
                                                              │  + GDAL for FGDB/GPKG       │
                                                              └──────────────────────────────┘
```

Everything runs locally: the UI is static assets, the API is one Python process,
and the engine works on DuckDB in memory. No network is needed at runtime.

## Repository tree

```
9Shift/
├─ nineshift/                  Python package (engine + API + CLI)
│  ├─ api/                     FastAPI endpoints
│  │  ├─ main.py               app assembly
│  │  ├─ run.py                run a workflow graph
│  │  ├─ nodes.py              node catalog
│  │  ├─ ng911.py              /ng911/* wizard support (layers, suggest, preview, package, validate)
│  │  ├─ browse.py             filesystem browsing (file picker backend)
│  │  ├─ jobs.py, system.py    background jobs, health/system info
│  │  └─ schemas.py, functions.py, schema_propagate.py
│  ├─ engine/                  the workflow engine
│  │  ├─ executor.py           runs a graph, routes data between nodes
│  │  ├─ node.py, registry.py  node contract + catalog
│  │  ├─ schema.py             table schema model (types, widths)
│  │  ├─ expr.py, conditions.py SQL expression compile/validate
│  │  ├─ model.py              FeatureTable (relation + schema)
│  │  ├─ nodes/               the transform catalog (readers, writers, transforms)
│  │  ├─ ng911_schema_data.py  generated NENA v3 tables (layers, fields, domains)
│  │  ├─ ng911_suggest.py      field-matching heuristics for the wizard
│  │  ├─ ng911_validate.py     carrier-style validation on finished layers
│  │  ├─ ng911_schema_patch.py exact schema metadata on written FGDB/GPKG
│  │  └─ ng911_delta.py        delta snapshots/retirement logic
│  ├─ backends/                DuckDB backend wrapper
│  ├─ deps/                    dependency bootstrapping
│  ├─ cli.py                   `nineshift` command-line entry
│  ├─ headless.py              run workflows without the UI
│  └─ tests/                   pytest suite
├─ ui/                         React + Vite front end
│  ├─ src/
│  │  ├─ App.tsx               shell: Transform / Validate modes, theme, About
│  │  ├─ api.ts                typed HTTP client for every endpoint
│  │  ├─ components/
│  │  │  ├─ Ng911Wizard.tsx    the step wizard (carrier -> source -> mapping -> ... -> run)
│  │  │  ├─ Ng911Validate.tsx  validation mode
│  │  │  ├─ ExpressionEditor.tsx  visual expression builder
│  │  │  ├─ FileBrowser.tsx   filesystem picker dialog
│  │  │  ├─ AboutDialog.tsx, Icons.tsx
│  │  ├─ workflow/            pure logic (no React)
│  │  │  ├─ ng911Wizard.ts    mapping merge, effective mappings, graph builder
│  │  │  ├─ runGraph.ts, params.ts, connectionRules.ts, layout.ts ...
│  │  ├─ hooks/               useWorkflow, useRun
│  │  └─ styles/              tokens.css (theme) + app.css (components)
│  └─ package.json
├─ docs/                        architecture.md, distribution.md, guide/ (user guide)
├─ scripts/check.ps1           all quality gates
├─ tools/bun/                  pinned Bun for building the UI
├─ templates/, workflows/      example flows
├─ reference/                  vendored NENA/carrier material (gitignored, not shipped)
└─ pyproject.toml, uv.lock     Python project + lock
```

## The engine

A workflow is a directed graph of nodes. Each node declares input/output ports,
a parameter schema and an implementation; the executor registers each node's
output as a DuckDB relation and passes it to the next node.

```
read.* ──► transform ──► ... ──► write.gdb / write.geopackage
(readers: csv, excel, arcgis, geopackage, shapefile ...   writers per format)
```

`FeatureTable` is the unit of data: a DuckDB relation plus a `Schema`
(field names, logical types, geometry field, CRS). Nodes never materialise full
datasets into Python - they stay in SQL and only sample when needed.

## The NG911 wizard pipeline

The wizard builds this graph per run (`ui/src/workflow/ng911Wizard.ts`):

```
source(s) ──► [row.union] ──► [ng911.parse_address] ──► [ng911.derive_parity]
          ──► [ng911.nguid] ──► ng911.build_layer ──► write.gdb
                                              └──► write.geopackage
```

- `ng911.build_layer` projects the source into the full NENA v3 Canadian field
  list: copy (with conversions, blank fallback, or a SQL expression), combine,
  or set a value. Required fields must be mapped.
- `write.gdb` / `write.geopackage` write the layer, then the schema patch
  applies the model's exact widths, domains, types and nullability.
- The wizard collects outputs into a submission basket; packaging merges
  same-format files into one FileGDB / GeoPackage and zips them with a
  manifest (profile, hashes, per-NGUID snapshots).
- Validate is separate: it reads finished files and runs content checks plus
  declared-schema checks, for one layer or every NENA layer in the file.

## The UI

`App.tsx` is the shell (mode tabs, theme toggle, About). `Ng911Wizard` owns the
six-step state machine and talks to the API through `api.ts`. Pure logic -
suggestions merging, effective mappings, graph building, default paths - lives
in `workflow/ng911Wizard.ts` so it can be unit-tested without React. Styling is
`tokens.css` (theme variables) + `app.css` (component classes), with Radix
primitives for dialogs, tabs, switches, tooltips and toasts.

## Where data lives

- Outputs and packages: `~/9Shift/Outputs` (`Untitled/` for bare names,
  `ng911-packages/`, `ng911-deltas/`).
- Saved wizard profiles and the submission basket: browser `localStorage`.
- NENA schema: generated tables in `ng911_schema_data.py`, regenerated from the
  vendored model YAML under `reference/` (gitignored, never shipped).

## Extending

- New transform: add a node under `engine/nodes/`, register it, add tests.
- New NENA layer or model update: update `ng911_schema_data.py` from the model
  YAML, then the validator/wizard pick it up from the same tables.
- New endpoint: `api/<area>.py` router + a typed function in `ui/src/api.ts`.
