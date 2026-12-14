# Validating output

Validation is separate from transformation: it reads a finished `.gdb` or
`.gpkg` exactly as a carrier would receive it.

## Running a validation

1. Switch to **Validate output**.
2. Choose the dataset file (`.gdb` folder or `.gpkg`). Browse… works the same
   as in the wizard.
3. Choose the layer, or tick **Check every NENA layer in the file** to check a
   whole delivery. Multi-layer runs validate one layer at a time and show
   `Checking <layer> (i/n)…` with each report appearing as it finishes.
4. **Run validation**.

## Reading the report

Each row is one finding: severity, check name, how many features, and a
short explanation with example NGUIDs. The summary line counts rows and
findings by severity.

Severities follow the Bell/TELUS tables:

- **Critical** - blocks the upload (missing required values, wrong geometry
  type, NGUID not unique or malformed, schema mismatch).
- **Severe** - the bad features are held back; the rest can provision
  (duplicate addresses, address outside its road range, invalid code).
- **Warning** - the file provisions but something may impair function
  (parity mismatch, single-point range, blank AddCode, unsnapped endpoints).

Warning findings do not stop delivery. Critical and Severe should be fixed or
explained before sending.

## What is checked

The **What do these checks mean?** section in the app summarizes the
families:

- **Schema** - field presence, data types, text widths, coded domains and
  required-field nullability against the NENA v3 model.
- **Identity and required values** - NGUID uniqueness and format, empty
  required fields.
- **Geometry** - geometry type, NULL geometry, WGS84, short/duplicate
  features, self-intersections, slivers.
- **Address ranges and parity** - reversed or negative ranges, single-point
  ranges, gaps and overlaps between connected same-street segments, parity
  mismatches, continuity.
- **Cross-layer** - civic addresses inside their road range (fishbone, needs
  both SSAP and RCL), point side of the road, road segmentation at boundary
  polygons, admin attribute versus polygon, containment.

## Exporting flagged features

After a single-layer report, **Export flagged features…** writes every
offending row (not just the examples) to a GeoPackage of your choosing. The
file has one layer, `<Layer>_issues`, with all original columns plus a
`failed_check` column naming each rule a row broke. Open it in your GIS,
filter by `failed_check`, fix the rows at the source and re-run.

## Boundary checks

With a polygon file (for example an A3 or PSAP boundary layer) you can also run:

- **Check segmentation** (roads) - road segments that cross a polygon boundary
  without being split there.
- **Check admin match** - the feature's A-level attribute against the polygon
  that contains it.
- **Check containment** - features outside all polygons.
