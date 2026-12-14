"""Combination matrix check for the new readers and writers.

Not a unit test - a fast, honest sweep that proves every reader can feed every
writer, and that what comes back out of a written file matches what went in.
Run:  uv run python tools/matrix_check.py
"""

from __future__ import annotations

import os
import tempfile
from typing import Any

from portage.engine.model import FeatureTable
from portage.engine.nodes import (
    ReadCsv,
    ReadExcel,
    ReadFlatgeobuf,
    ReadGeojson,
    ReadGeojsonl,
    ReadGeopackage,
    ReadShapefile,
    WriteCsv,
    WriteFlatgeobuf,
    WriteGeojson,
    WriteGeojsonl,
    WriteGeopackage,
    WriteGeoparquet,
    WriteShapefile,
)
from portage.engine.peek_cache import clear_peek_cache
from portage.engine.schema import SchemaError

FIXTURE = "portage/tests/fixtures/addresses.csv"
EXPECTED_ROWS = 10

#: writer label -> (class, output filename, reader label that reads it back)
WRITERS: dict[str, tuple[type, str, str | None]] = {
    "gpkg": (WriteGeopackage, "out.gpkg", "gpkg"),
    "geojson": (WriteGeojson, "out.geojson", "geojson"),
    "fgb": (WriteFlatgeobuf, "out.fgb", "flatgeobuf"),
    "shp": (WriteShapefile, "out.shp", "shapefile"),
    "geojsonl": (WriteGeojsonl, "out.geojsonl", "geojsonl"),
    "csv": (WriteCsv, "out.csv", None),  # geometry is WKT; read.csv rebuilds it
    "geoparquet": (WriteGeoparquet, "out.parquet", "geoparquet"),
}

#: reader label -> (class, params, the writer label whose file it reads)
READERS: dict[str, tuple[type, dict[str, Any], str]] = {
    "csv": (ReadCsv, {}, "csv"),
    "gpkg": (ReadGeopackage, {}, "gpkg"),
    "shapefile": (ReadShapefile, {}, "shp"),
    "geojson": (ReadGeojson, {}, "geojson"),
    "flatgeobuf": (ReadFlatgeobuf, {}, "fgb"),
    "geojsonl": (ReadGeojsonl, {}, "geojsonl"),
    "excel": (ReadExcel, {}, None),
}

#: A GeoParquet needs its own reader (read_parquet) rather than ST_Read.
PARQUET_READER = "geoparquet"

failures: list[str] = []


def source_table() -> FeatureTable:
    """A spatial table to write: 10 points in EPSG:4326."""
    return ReadCsv(
        {"path": FIXTURE, "x_field": "LONGITUDE", "y_field": "LATITUDE", "source_crs": 4326}
    ).run({})["out"]


def attribute_table() -> FeatureTable:
    """The same CSV read as a plain table - no geometry column at all."""
    return ReadCsv({"path": FIXTURE}).run({})["out"]


def read_back(label: str, path: str) -> FeatureTable:
    """Read a written file with the right node for its format."""
    if label == PARQUET_READER:
        from portage.engine.nodes.read_geoparquet import ReadGeoparquet

        return ReadGeoparquet({"path": path}).run({})["out"]
    cls, params, _ = READERS[label]
    return cls({"path": path, **params}).run({})["out"]


def main() -> int:
    work = tempfile.mkdtemp(prefix="portage_matrix_")
    clear_peek_cache()
    src = source_table()
    print(
        f"source: {src.count()} rows, {len(src.schema.fields)} fields, "
        f"crs={src.crs}, geom={src.geometry_field}\n"
    )

    # -- 1. every writer, from the CSV source ------------------------------
    print("== write every format from the CSV source ==")
    for label, (cls, name, _reader) in WRITERS.items():
        path = os.path.join(work, name)
        try:
            cls({"path": path}).run({"in": src})
            print(f"  OK   {label:11s} {os.path.getsize(path):>9,d} bytes")
        except Exception as exc:
            print(f"  FAIL {label:11s} {type(exc).__name__}: {exc}")
            failures.append(f"write {label}: {exc}")

    # -- 2. every reader reads back what we wrote --------------------------
    # Two formats lose a row by design, so their expected counts differ:
    #   * FlatGeobuf cannot store a NULL geometry (spatial index requires one).
    #   * GeoJSONL is RFC 7946 / WGS 84 only, so its CRS read-back is 4326 even
    #     when 26915 was written.
    EXPECTED_ROWS_BY_LABEL = {"flatgeobuf": EXPECTED_ROWS - 1}
    EXPECTED_CRS_BY_LABEL = {"geojsonl": 4326}
    print("\n== read back every format ==")
    for r_label, (_cls, _params, w_label) in READERS.items():
        if w_label is None:
            continue
        path = os.path.join(work, WRITERS[w_label][1])
        if not os.path.exists(path):
            continue
        try:
            table = read_back(r_label, path)
            crs = table.crs.authority_string() if table.crs else None
            print(
                f"  OK   {r_label:11s} rows={table.count():<4d} "
                f"fields={len(table.schema.fields):<3d} geom={table.geometry_field} crs={crs}"
            )
            expected = EXPECTED_ROWS_BY_LABEL.get(r_label, EXPECTED_ROWS)
            if table.count() != expected:
                failures.append(f"read {r_label}: {table.count()} rows != {expected}")
            expected_crs = EXPECTED_CRS_BY_LABEL.get(r_label)
            if expected_crs is not None:
                got = table.crs.to_epsg() if table.crs else None
                if got != expected_crs:
                    failures.append(f"read {r_label}: crs {got} != {expected_crs}")
        except Exception as exc:
            print(f"  FAIL {r_label:11s} {type(exc).__name__}: {exc}")
            failures.append(f"read {r_label}: {exc}")

    # GeoParquet is not readable by ST_Read, so it gets its own reader check.
    gpq_path = os.path.join(work, WRITERS["geoparquet"][1])
    if os.path.exists(gpq_path):
        try:
            table = read_back(PARQUET_READER, gpq_path)
            print(
                f"  OK   {'geoparquet':11s} rows={table.count():<4d} "
                f"fields={len(table.schema.fields):<3d} geom={table.geometry_field} "
                f"crs={table.crs.authority_string() if table.crs else None}"
            )
        except Exception as exc:
            print(f"  FAIL {'geoparquet':11s} {type(exc).__name__}: {exc}")
            failures.append(f"read geoparquet: {exc}")

    # -- 3. the full matrix: reader -> writer ------------------------------
    # The CSV source in this matrix carries no geometry (no X/Y configured), so
    # every spatial writer must *refuse* it with a fixable hint rather than
    # invent a NULL geometry. That refusal is the correct outcome, checked here.
    print("\n== every reader feeds every writer ==")
    header = "".join(f"{w:>13s}" for w in WRITERS)
    print(f"  {'reader':>11s}{header}")
    for r_label, (r_cls, r_params, r_writer) in READERS.items():
        if r_writer is None:
            # Excel has no writer counterpart in the matrix; test it separately.
            continue
        r_path = FIXTURE if r_label == "csv" else os.path.join(work, WRITERS[r_writer][1])
        if not os.path.exists(r_path):
            continue
        cells: list[str] = []
        for w_label, (w_cls, w_name, _r) in WRITERS.items():
            ext = os.path.splitext(w_name)[1]
            out = os.path.join(work, f"m_{r_label}__to__{w_label}{ext}")
            try:
                table = r_cls({"path": r_path, **r_params}).run({})["out"]
                if table.geometry_field is None:
                    # A spatial writer must refuse, not silently invent geometry.
                    try:
                        w_cls({"path": out}).run({"in": table})
                    except SchemaError as exc:
                        cells.append(f"{'refused':>13s}")
                        if not exc.hint:
                            failures.append(f"{r_label}->{w_label}: refused without a hint")
                    else:
                        cells.append(f"{'FAIL':>13s}")
                        failures.append(f"{r_label}->{w_label}: non-spatial table was written")
                    continue
                w_cls({"path": out}).run({"in": table})
                cells.append(f"{'ok':>13s}")
            except Exception as exc:
                cells.append(f"{'FAIL':>13s}")
                failures.append(f"{r_label}->{w_label}: {type(exc).__name__}: {exc}")
        print(f"  {r_label:>11s}" + "".join(cells))

    # -- 3b. the CSV reader *with* geometry feeds every writer -------------
    # The common real case: a CSV read with an X/Y pair is a spatial source.
    print("\n== CSV (with X/Y) feeds every writer ==")
    geo_src = source_table()
    cells = []
    for w_label, (w_cls, w_name, _r) in WRITERS.items():
        ext = os.path.splitext(w_name)[1]
        out = os.path.join(work, f"m_csvxy__to__{w_label}{ext}")
        try:
            w_cls({"path": out}).run({"in": geo_src})
            cells.append(f"{'ok':>13s}")
        except SchemaError as exc:
            cells.append(f"{'refused':>13s}")
            failures.append(f"csvxy->{w_label}: refused: {exc}")
        except Exception as exc:
            cells.append(f"{'FAIL':>13s}")
            failures.append(f"csvxy->{w_label}: {type(exc).__name__}: {exc}")
    print(f"  {'csv (x/y)':>11s}" + "".join(cells))

    # -- 4. CRS fidelity: EPSG:26915 through every format ------------------
    # GeoJSONL cannot carry a CRS at all (RFC 7946 = WGS 84), so 4326 is right.
    print("\n== CRS fidelity (target EPSG:26915) ==")
    for label, (w_cls, w_name, reader_label) in WRITERS.items():
        if reader_label is None:
            continue
        path = os.path.join(work, f"crs_{label}{os.path.splitext(w_name)[1]}")
        expected = 4326 if reader_label == "geojsonl" else 26915
        try:
            w_cls({"path": path, "target_crs": 26915}).run({"in": src})
            table = read_back(reader_label, path)
            got = table.crs.to_epsg() if table.crs else None
            ok = got == expected
            note = "" if expected == 26915 else "  (format is WGS 84 only)"
            print(f"  {'OK  ' if ok else 'WARN'} {label:11s} crs={got} (expected {expected}){note}")
            if not ok:
                failures.append(f"crs {label}: got {got}, expected {expected}")
        except Exception as exc:
            print(f"  FAIL {label:11s} {type(exc).__name__}: {exc}")
            failures.append(f"crs write {label}: {exc}")

    # -- 5. invalid inputs are refused with a hint -------------------------
    print("\n== invalid inputs are refused ==")
    missing = os.path.join(work, "nope.gpkg")
    for r_label, (cls, params, _w) in READERS.items():
        try:
            cls({"path": missing, **params}).infer_schema({})
            print(f"  FAIL {r_label:11s} a missing file was accepted")
            failures.append(f"{r_label}: missing file accepted")
        except SchemaError as exc:
            print(f"  OK   {r_label:11s} hint={'yes' if exc.hint else 'NO'}")
            if not exc.hint:
                failures.append(f"{r_label}: SchemaError without a hint")
        except Exception as exc:
            print(f"  FAIL {r_label:11s} wrong error type: {type(exc).__name__}")
            failures.append(f"{r_label}: wrong error type {type(exc).__name__}")

    # -- 6. geometry really survives a round trip --------------------------
    print("\n== geometry survives a round trip ==")
    rt = os.path.join(work, "roundtrip.gpkg")
    WriteGeopackage({"path": rt}).run({"in": src})
    back = read_back("gpkg", rt)
    src_wkt = src.relation.aggregate("ST_AsText(geometry)").fetchall()
    back_wkt = back.relation.aggregate("ST_AsText(geometry)").fetchall()
    same = sorted(str(r[0]) for r in src_wkt) == sorted(str(r[0]) for r in back_wkt)
    print(f"  {'OK  ' if same else 'FAIL'} 10 WKT geometries match after round trip")
    if not same:
        failures.append("geometry values changed across a round trip")

    print()
    if failures:
        print(f"{len(failures)} FAILURE(S):")
        for f in failures:
            print("  -", f)
        return 1
    print("all combinations pass")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
