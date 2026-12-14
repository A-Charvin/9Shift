"""Cached CSV header/type peek, plus a spatial-file peek for the vector readers.

``infer_schema`` must be pure and fast (<5ms per call, brief §2.5), so it never
touches a file directly. Instead it reads a *peek* result cached by
``(path, mtime, size, delimiter)``. The first peek reads at most ``max_bytes``
(64 KiB) of the file for dialect detection; type inference is delegated to
DuckDB's own ``read_csv_auto`` so the peek's types match what ``run`` will
produce, keeping ``infer_schema`` and ``run`` symmetric.

The same cache backs the spatial readers: ``peek_vector`` asks GDAL for a
layer's columns and CRS through ``ST_Read``, so ``infer_schema`` stays a pure
cache lookup for GeoPackage/Shapefile/GeoJSON/FlatGeobuf inputs too.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from typing import Any

import clevercsv
import duckdb

from nineshift.engine.schema import CRS, FieldDef, FieldType

__all__ = [
    "PeekResult",
    "VectorPeekResult",
    "clear_peek_cache",
    "connect_with_spatial",
    "crs_from_type",
    "list_layers",
    "peek_csv",
    "peek_vector",
    "peek_xlsx",
    "xlsx_read_options",
]

logger = logging.getLogger(__name__)

# path -> (signature, PeekResult)
_PEEK_CACHE: dict[str, tuple[tuple[float, int, str | None], PeekResult]] = {}

# path -> (signature, VectorPeekResult). The signature includes the layer, since
# a GeoPackage can hold many layers with different shapes.
_VECTOR_CACHE: dict[str, tuple[tuple[float, int, str | None], VectorPeekResult]] = {}

#: GDAL's synthetic row-id column, spelled differently per driver (``fid`` for
#: GeoPackage, ``OGC_FID`` for Shapefile and GeoJSON). Never data.
_FID_FIELDS = frozenset({"fid", "ogc_fid"})

#: A column name that is purely numeric - what a headerless sheet's first data
#: row looks like once ``read_xlsx`` eats it as a header. A real header row is
#: human text, so all-numeric names mean there was probably no header.
_NUMERIC_NAME_RE = re.compile(r"^-?\d+(\.\d+)?$")


@dataclass(frozen=True)
class PeekResult:
    """The inferred shape of a CSV file, plus how it was parsed."""

    path: str
    fields: tuple[FieldDef, ...]
    delimiter: str
    encoding: str = "utf-8"

    def column_names(self) -> list[str]:
        return [f.name for f in self.fields]

    def types(self) -> dict[str, FieldType]:
        return {f.name: f.type for f in self.fields}


@dataclass(frozen=True)
class VectorPeekResult:
    """The inferred shape of a spatial file: its layer, columns, geometry, CRS.

    ``layer`` is the GDAL layer name a reader must pass to ``ST_Read`` to get
    exactly this shape; a single-layer file reports its own name.
    """

    path: str
    layer: str
    fields: tuple[FieldDef, ...]
    geometry_field: str
    crs: CRS | None

    def column_names(self) -> list[str]:
        return [f.name for f in self.fields]

    def types(self) -> dict[str, FieldType]:
        return {f.name: f.type for f in self.fields}


def clear_peek_cache() -> None:
    """Drop all cached peeks (used by tests and long-lived API processes)."""
    _PEEK_CACHE.clear()
    _VECTOR_CACHE.clear()


def _sql_lit(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


# -- CSV -------------------------------------------------------------------
def _detect_delimiter(text: str) -> str:
    try:
        dialect = clevercsv.Sniffer().sniff(text)
        if dialect is not None and dialect.delimiter:
            return str(dialect.delimiter)
    except Exception as exc:  # clevercsv raises a variety of errors on odd input
        logger.debug("clevercsv sniff failed, defaulting to comma: %s", exc)
    return ","


def _infer_fields_via_duckdb(path: str, delimiter: str) -> tuple[FieldDef, ...]:
    """Use DuckDB read_csv_auto to recover column names + types."""
    con = duckdb.connect()
    try:
        delim_expr = f"chr({ord(delimiter)})"
        # strict_mode=false: hand-edited or concatenated files with mixed line
        # endings otherwise fail DuckDB's dialect sniffing outright, even
        # though the rows parse cleanly. Peek and run use the same options so
        # the inferred types always match what run produces.
        describe = con.execute(
            f"DESCRIBE SELECT * FROM read_csv_auto("
            f"{_sql_lit(path)}, delim={delim_expr}, header=true, strict_mode=false)"
        )
        rows = describe.fetchall()
    finally:
        con.close()
    fields: list[FieldDef] = []
    for row in rows:
        col_name = str(row[0])
        col_type = str(row[1])
        fields.append(FieldDef(name=col_name, type=FieldType.from_duckdb(col_type)))
    return tuple(fields)


def _fallback_fields(path: str, delimiter: str) -> tuple[FieldDef, ...]:
    """Minimal header-only fallback (all VARCHAR) if DuckDB parsing fails."""
    with open(path, encoding="utf-8-sig", errors="replace") as fh:
        header = fh.readline().rstrip("\r\n")
    names = header.split(delimiter) if delimiter else header.split(",")
    return tuple(FieldDef(name=n.strip().strip('"'), type=FieldType.VARCHAR) for n in names)


def peek_csv(
    path: str,
    *,
    delimiter: str | None = None,
    max_bytes: int = 65536,
) -> PeekResult:
    """Return (cached) shape info for ``path``.

    On a cache hit (same mtime/size/delimiter) the identical ``PeekResult``
    object is returned. Any stat change invalidates the entry.
    """
    stat = os.stat(path)
    signature = (stat.st_mtime, stat.st_size, delimiter)
    cached = _PEEK_CACHE.get(path)
    if cached is not None and cached[0] == signature:
        return cached[1]

    with open(path, "rb") as fh:
        raw = fh.read(max_bytes)
    text = raw.decode("utf-8-sig", errors="replace")

    detected = delimiter or _detect_delimiter(text)

    try:
        fields = _infer_fields_via_duckdb(path, detected)
        if not fields:
            fields = _fallback_fields(path, detected)
    except Exception as exc:
        logger.warning("DuckDB type inference failed for %s: %s", path, exc)
        fields = _fallback_fields(path, detected)

    result = PeekResult(path=path, fields=fields, delimiter=detected)
    _PEEK_CACHE[path] = (signature, result)
    return result


# -- spatial ---------------------------------------------------------------
def connect_with_spatial() -> Any:
    """A backend session connection with the spatial extension loaded."""
    from nineshift.backends.duckdb_backend import DuckDBBackend

    return DuckDBBackend.create().connection


def list_layers(path: str) -> list[str]:
    """GDAL layer names in ``path`` (a single-layer file reports its own name)."""
    con = connect_with_spatial()
    try:
        # The path is a bound parameter, so it must be passed raw - _sql_lit()
        # would add quotes and DuckDB would look for a file literally named
        # "'C:/.../out.gpkg'".
        rows = con.execute("SELECT layers FROM ST_Read_Meta(?)", [path]).fetchall()
    finally:
        con.close()
    layers = rows[0][0] if rows else []
    return [str(layer["name"]) for layer in layers]


def peek_vector(path: str, *, layer: str | None = None) -> VectorPeekResult:
    """Return (cached) shape info for a spatial file's layer.

    Asks GDAL through ``ST_Read`` rather than reading rows, so the cost is one
    metadata query. ``ST_Read`` renames the geometry column to ``geom`` for
    every driver, so the geometry field is looked up by type, not by name.
    """
    stat = os.stat(path)
    signature = (stat.st_mtime, stat.st_size, layer)
    cached = _VECTOR_CACHE.get(path)
    if cached is not None and cached[0] == signature:
        return cached[1]

    con = connect_with_spatial()
    try:
        layers = list_layers(path)
        chosen = layer or (layers[0] if layers else None)
        if chosen is None:
            raise ValueError(f"No readable layer found in {path}")
        if layer is not None and layer not in layers:
            raise ValueError(
                f"No layer named {layer!r} in {path} (found: {', '.join(layers)})"
            )
        relation = con.sql(
            f"SELECT * FROM ST_Read({_sql_lit(path)}, layer={_sql_lit(chosen)})"
        )
        columns = [str(c) for c in relation.columns]
        types = [str(t) for t in relation.types]
    finally:
        con.close()

    geometry_field = ""
    crs: CRS | None = None
    fields: list[FieldDef] = []
    for name, type_name in zip(columns, types, strict=True):
        if str(name).lower() in _FID_FIELDS:
            # GDAL's synthetic row id - not data, and dropped on read so it
            # cannot collide with the target format's own FID on write.
            continue
        if "GEOMETRY" in type_name.upper():
            geometry_field = name
            crs = crs_from_type(type_name)
            fields.append(
                FieldDef(name=name, type=FieldType.GEOMETRY, nullable=True, crs=crs)
            )
        else:
            fields.append(FieldDef(name=name, type=FieldType.from_duckdb(type_name)))

    if not fields:
        raise ValueError(f"No columns found in {path}")

    result = VectorPeekResult(
        path=path,
        layer=chosen,
        fields=tuple(fields),
        geometry_field=geometry_field,
        crs=crs,
    )
    _VECTOR_CACHE[path] = (signature, result)
    return result


def peek_xlsx(path: str) -> PeekResult:
    """Return (cached) shape info for an Excel workbook's first sheet.

    ``read_xlsx`` reports numeric columns as ``DOUBLE`` (Excel has one number
    type), so a count column reads back as a double - an accepted cost of
    reading spreadsheets, where the stored type genuinely is a float.

    Whether the sheet has a header row is not guessed. ``read_xlsx`` always
    treats the first row as column names (``header=true``), the common case and
    what ``run`` must agree with. A headerless sheet whose first row is all
    numbers therefore surfaces as all-numeric column names, which is warned
    about rather than silently accepted.
    """
    stat = os.stat(path)
    signature = (stat.st_mtime, stat.st_size, None)
    cached = _PEEK_CACHE.get(path)
    if cached is not None and cached[0] == signature:
        return cached[1]

    con = duckdb.connect()
    try:
        con.execute("INSTALL excel")
        con.execute("LOAD excel")
        describe = con.execute(
            f"DESCRIBE SELECT * FROM read_xlsx({_sql_lit(path)}, {xlsx_read_options(path)})"
        )
        rows = describe.fetchall()
    finally:
        con.close()

    fields = tuple(
        FieldDef(name=str(row[0]), type=FieldType.from_duckdb(str(row[1]))) for row in rows
    )
    if not fields:
        raise ValueError(f"No columns found in {path}")

    # A headerless sheet whose first row is all numbers surfaces as all-numeric
    # column names (read_xlsx ate the data row as a header). Say so plainly.
    if all(_NUMERIC_NAME_RE.match(f.name) for f in fields):
        logger.warning(
            "%s appears to have no header row; its columns are named after the "
            "first data row (e.g. %s). Add a header row to name them.",
            path,
            ", ".join(f.name for f in fields[:3]),
        )

    result = PeekResult(path=path, fields=fields, delimiter="")
    _PEEK_CACHE[path] = (signature, result)
    return result


def xlsx_read_options(path: str) -> str:
    """The ``read_xlsx`` options clause for ``path``.

    Always ``header=true, all_varchar=true``: the spreadsheet's first row is
    treated as column names, and every column is read as text. This avoids the
    type-mismatch failure where ``DESCRIBE`` samples a column as DOUBLE but the
    full read meets text in that column. Typed columns come from an explicit
    ``attribute.manage`` cast step the user chooses.
    """
    return "header=true, all_varchar=true"


def crs_from_type(type_name: str) -> CRS | None:
    """Pull the EPSG code out of a ``GEOMETRY('EPSG:4326')`` type string.

    DuckDB surfaces the layer CRS in the column type; ``ST_CRS_To_EPSG`` does
    not exist in this build, and reading it any other way means a second GDAL
    query per peek.
    """
    upper = type_name.upper()
    if "EPSG:" not in upper:
        return None
    tail = upper.split("EPSG:", 1)[1]
    digits = ""
    for char in tail:
        if char.isdigit():
            digits += char
        else:
            break
    return CRS.from_epsg(int(digits)) if digits else None
