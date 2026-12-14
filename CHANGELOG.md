# Changelog

Semantic versioning ([semver.org](https://semver.org/)): minor =
new capability, patch = fixes, major = breaking delivery-format change.
Versions are kept in sync across `pyproject.toml`, `ui/package.json`,
and `ui/src/workflow/about.ts` (guarded by `test_version_sync.py`).

## [0.9.2] - 2026-12-12

- Validate can export the flagged features: every row that fails a check is
  written to its own GeoPackage with a `failed_check` column naming the rules
  it broke (all offending rows, not just the report samples). Available in
  the Validate view after a report.

## [0.9.1] - 2026-12-12

Schema-exact delivery and mapping usability.

- Written FGDB/GPKG layers now carry the NENA v3 model's exact field
  widths, coded/range domains, logical types and required-field
  nullability (GDAL post-write pass; GDAL bindings added as a Windows
  dependency). Fields whose data already holds NULLs keep NULLs allowed
  and are flagged by Validate instead of losing their width.
- Validate reads the file's declared schema too (types, widths, domains,
  nullability), validates every NENA layer in one file, and has a help
  section explaining the check families.
- Mapping: suggestions are tagged (orange), a word-concept pass matches
  abbreviated source names, blank fallbacks (St_Name from NAME_FULL),
  advanced DuckDB expressions for Set a value, a datetime picker with
  Now, opt-in full-text parsing, a live field checklist with per-row
  remove, bulk add, and a sortable file picker with an editable path bar.
- Submission packaging merges same-format layer files into one FileGDB
  and one GeoPackage before zipping (manifest and per-NGUID snapshots
  updated to the merged files).
- Range continuity ignores no-range connectors and compares ranges
  direction-agnostically; `ISLAND WATER ACCESS` normalizes to `Island`.

## [0.9.0] - 2026-12-11

Initial tracked release (pre-packaging pilot).

- Wizard-first transform: carrier/agency setup → layer/source (files and
  live ArcGIS URLs, bulk union) → tiered field mapping with suggestions,
  value conversions and unmatched-value policy → questions (address
  parsing, parity derivation, NGUID minting, AddCode) → preview → run.
- Output: NENA-STA-006.3-2026 Canadian profile layers as FGDB +
  GeoPackage (WGS84), zipped for the Bell/TELUS portal with snapshot
  manifests; delta packaging vs previous runs (Expire-stamped retirements).
  Written layers carry the model's exact field widths, coded/range
  domains and required-field nullability (post-write GDAL schema pass);
  fields whose data already holds NULLs keep NULLs allowed instead of
  losing their width, and Validate flags them.
- Separate Validate mode mirroring carrier Critical/Severe/Warning
  severities, plus NSGIC diagnostics ported from a municipal NG911
  data auditor (range continuity, point-side, boundary topology,
  segmentation, admin match, containment; fishbone/point-side are
  source-data diagnostics, Warning severity).
- Battle-tested against real-world municipal open data.
- Accessibility pass: light/dark mode toggle (sun/moon icon, persisted,
  defaults to the OS preference), larger type scale, and a contrast-audited
  light palette (all text pairs at least 4.5:1, control borders at least
  3:1). Copy uses plain hyphens throughout.
