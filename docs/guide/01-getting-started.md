# Getting started

## What 9Shift is

9Shift is a local application for transforming municipal GIS data into NG911
deliveries and validating them. It runs entirely on your own computer: your
data never leaves the machine and no internet connection is needed at runtime.

The app has two modes, switched at the top:

- **Transform** - the wizard that converts a source dataset into a NENA layer.
- **Validate output** - checks a finished `.gdb` or `.gpkg` file.

## What you can feed it

Sources can be:

- Files: CSV, TSV, TXT, Excel (`.xlsx`), GeoJSON, GeoPackage (`.gpkg`),
  Shapefile (`.shp`) and GeoParquet.
- A live ArcGIS REST service URL (FeatureServer or MapServer layer), read
  directly - no download step needed.
- Several sources at once: they are combined (stacked) into one table, which
  is useful when a municipality publishes its addresses in pieces.

Outputs are written as an Esri File Geodatabase (`.gdb`) and a GeoPackage
(`.gpkg`), in WGS84 (EPSG:4326) for carrier delivery.

## Opening the app

When a wizard step asks for a location, use **Browse…** to open the file
picker. It lists your drives and folders; the path bar at the top can be
edited - type or paste a folder and press Enter to jump there. File
Geodatabases (`.gdb`) are folders, so they are shown as selectable
"geodatabase" entries instead of being entered.

## Themes

The sun/moon button in the top bar switches between light and dark mode. The
choice is remembered. Light mode uses a warm paper palette rather than pure
white, and both palettes are contrast-checked.

## Where your files go

Outputs are written under `~/9Shift/Outputs`:

- `Untitled/` - bare output names land here.
- `ng911-packages/` - packaged deliveries.
- `ng911-deltas/` - delta packages.
- `ng911-exports/` - flagged-feature exports.

Saved mapping profiles and the delivery list live in the app's local storage.
