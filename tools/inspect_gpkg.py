"""Inspect a GeoPackage (or any spatial table) and print what a person can check.

Usage:
    uv run python tools/inspect_gpkg.py out/vertical_slice.gpkg [layer]

Reports row count, columns with their DuckDB types, the geometry column and its
type, the CRS, and the first few rows. Used to verify a Portage run produced the
output that was actually asked for, rather than trusting the exit code.
"""

from __future__ import annotations

import re
import sys

import duckdb

con = duckdb.connect()
con.sql("INSTALL spatial")
con.sql("LOAD spatial")

path = sys.argv[1] if len(sys.argv) > 1 else "out/vertical_slice.gpkg"
layer = sys.argv[2] if len(sys.argv) > 2 else None

source = f"ST_Read('{path}')"
if layer:
    source = f"ST_Read('{path}', layer='{layer}')"

print(f"=== {path}" + (f" layer={layer}" if layer else "") + " ===")

described = con.sql(f"DESCRIBE SELECT * FROM {source}").fetchall()
geom_cols = [(d[0], d[1]) for d in described if d[1] == "GEOMETRY" or d[1].startswith("GEOMETRY")]
cols = [(d[0], d[1]) for d in described]

total = con.sql(f"SELECT COUNT(*) FROM {source}").fetchall()
print(f"rows: {total[0][0] if total else '?'}")
print("columns:")
for name, kind in cols:
    note = "  <- geometry" if kind.startswith("GEOMETRY") else ""
    print(f"  {name:<18} {kind}{note}")

# The DESCRIBE type carries the EPSG, e.g. GEOMETRY('EPSG:26915'). Geometry type
# comes from the data itself.
for name, kind in geom_cols:
    match = re.search(r"EPSG:(\d+)", kind)
    print(f"crs: {match.group(1) if match else '?'}")
    gtype = con.sql(f"SELECT DISTINCT ST_GeometryType({name}) FROM {source}").fetchall()
    print(f"geometry types: {sorted({str(t[0]) for t in gtype})}")

plain = [c for c, k in cols if not k.startswith("GEOMETRY")]
preview_sql = ", ".join(plain)
print("\nfirst rows:")
rows = con.sql(f"SELECT {preview_sql} FROM {source} LIMIT 5").fetchall()
for r in rows:
    print("  " + " | ".join("" if v is None else str(v) for v in r))
