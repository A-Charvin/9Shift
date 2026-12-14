# Distribution build

The app ships as an **unzip-and-run folder**: one folder with the
Python runtime, the app, the built UI, the vendored DuckDB extensions and a
launcher. No installer, no network at runtime.

## Build it

```powershell
# once: the environment and a UI build
uv sync
tools\bun\bun.exe run --cwd ui build

# assemble (add -Zip for a zip)
powershell -ExecutionPolicy Bypass -File .\scripts\build-dist.ps1
```

Result: `dist-app\` (~500 MB unpacked; mostly GDAL, pyarrow and the DuckDB
extensions), or `dist-app.zip` (~200 MB) with `-Zip`.

## Layout

```
dist-app/
├─ 9Shift.bat                    launcher
├─ app/
│  ├─ nineshift/                 the Python package
│  ├─ docs/guide/                the in-app user guide (served by /guide)
│  └─ ui/dist/                   the built UI (served by FastAPI)
├─ python/                       Python runtime + site-packages
└─ extensions/
   └─ v<duckdb>/windows_amd64/    spatial, excel (vendored)
```

The launcher sets three variables and starts the app:

- `PYTHONPATH` → `app`
- `NINESHIFT_UI_DIR` → `app\ui\dist`
- `NINESHIFT_DUCKDB_EXTENSION_DIR` → `extensions`

DuckDB loads its extensions from that folder (the backend sets
`extension_directory` and disables auto-install when the variable is set), so
nothing is downloaded at runtime. FastAPI serves both the API and the UI on
`http://127.0.0.1:8000/` - one process, one origin (no CORS in the packaged app).

## What is excluded

- Development packages (mypy, pytest, ruff, httpx, coverage...) and caches.
- The package's own tests.
- DuckDB `httpfs` and `parquet` extensions (not used; parquet is built in).

## Known limits

- Windows only (the vendored extension folder is `windows_amd64` and
  the exact-schema writer uses the Windows GDAL wheel).
- The launcher is unsigned - Windows SmartScreen will warn on first run until
  a code-signing certificate is used.
- Auto-update is not built yet; the plan is GitHub Releases plus a
  "check for updates" action in About.
