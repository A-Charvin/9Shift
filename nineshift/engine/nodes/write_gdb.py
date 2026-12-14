"""``write.gdb`` - persist a ``FeatureTable`` to an Esri File Geodatabase.

DuckDB's GDAL layer writes FileGDB via the OpenFileGDB driver, which demands
an explicit ``GEOMETRY_TYPE`` (verified by spike: bare driver-only COPY fails
with "OpenFileGDB requires 'GEOMETRY_TYPE' parameter"). The type is taken
from the first non-NULL geometry in the table; mixed-geometry inputs are
refused with a fixable hint instead of failing inside GDAL. A ``.gdb`` path
is a directory - GDAL creates it; the layer is named with ``LAYER_NAME``
(``LAYER`` is not a DuckDB COPY option and fails to bind).
"""

from __future__ import annotations

import logging
import os
import shutil
from typing import Any, ClassVar

from nineshift.engine.model import FeatureTable
from nineshift.engine.ng911_schema_patch import gdal_available, is_nena_layer
from nineshift.engine.nodes._sql import quote_ident
from nineshift.engine.nodes._writer import VectorWriter
from nineshift.engine.schema import CRS, SchemaError

__all__ = ["WriteFileGeodatabase"]

logger = logging.getLogger(__name__)

_ALLOWED_TYPES = (
    "POINT",
    "LINESTRING",
    "POLYGON",
    "MULTIPOINT",
    "MULTILINESTRING",
    "MULTIPOLYGON",
    "GEOMETRYCOLLECTION",
)


class WriteFileGeodatabase(VectorWriter):
    type_id = "write.gdb"
    display_name = "Write File Geodatabase"
    category = "output"
    description = (
        "Write the table to an Esri File Geodatabase (.gdb folder), "
        "optionally reprojecting. The layer name defaults to the file name."
    )
    default_driver = "OpenFileGDB"
    file_hint = "a .gdb path"
    output_extensions: ClassVar[tuple[str, ...]] = (".gdb",)
    output_default_extension: ClassVar[str] = ".gdb"
    # FileGDB feature classes are typed geometries; an attribute-only table
    # has no GEOMETRY_TYPE to declare (inherited requires_geometry=True).

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                **cls._output_properties(),
                "layer_name": {
                    "type": "string",
                    "description": "Feature class (layer) name inside the .gdb; "
                    "the file name is used if omitted.",
                },
            },
            "required": ["path"],
            "additionalProperties": False,
        }

    def _geometry_type(self, src: FeatureTable, relation_sql: str) -> str:
        geom = src.geometry_field
        assert geom is not None  # infer_schema requires geometry for this writer
        rows = src.connection.sql(
            f"SELECT DISTINCT ST_GeometryType({quote_ident(geom)}) FROM ({relation_sql}) AS t "
            f"WHERE {quote_ident(geom)} IS NOT NULL"
        ).fetchall()
        types = [str(r[0]) for r in rows if r and r[0] is not None]
        if not types:
            raise SchemaError(
                "Every geometry is NULL, so no FileGDB geometry type can be declared",
                field="path",
                hint="Build geometry upstream first, or write a GeoPackage instead "
                "(attribute-only layers are allowed there).",
            )
        if len(types) > 1:
            # Single+multi of the same family (roads with some multipart
            # segments) promote to the multi type - GDAL lifts the singles.
            families = {
                frozenset({"LINESTRING", "MULTILINESTRING"}): "MULTILINESTRING",
                frozenset({"POINT", "MULTIPOINT"}): "MULTIPOINT",
                frozenset({"POLYGON", "MULTIPOLYGON"}): "MULTIPOLYGON",
            }
            promoted = families.get(frozenset(t.upper() for t in types))
            if promoted is not None:
                return promoted
            raise SchemaError(
                f"Mixed geometry types ({', '.join(sorted(types))}) cannot go into one "
                "FileGDB feature class",
                field="path",
                hint="Split the table by geometry type upstream, or promote to a "
                "single multi-type with a geometry node first.",
            )
        gtype = types[0].upper()
        if gtype not in _ALLOWED_TYPES:
            raise SchemaError(
                f"Geometry type {types[0]!r} cannot be declared in a FileGDB",
                field="path",
                hint=f"Use one of: {', '.join(t.title() for t in _ALLOWED_TYPES)}.",
            )
        # Line/polygon feature classes are declared multi, matching the
        # NENA template FCs (Multi Line String / Multi Polygon); GDAL
        # promotes single geometries on write.
        return {"LINESTRING": "MULTILINESTRING", "POLYGON": "MULTIPOLYGON"}.get(
            gtype, gtype
        )

    def _write(self, src: FeatureTable, relation_sql: str, out_crs: CRS | None) -> None:
        # GDAL refuses COPY into an existing .gdb; replace it wholesale,
        # mirroring write.geopackage's layer-replace semantics.
        resolved = self._resolve_output_path(str(self.params["path"]))
        if os.path.isdir(resolved):
            shutil.rmtree(resolved)
        elif os.path.exists(resolved):
            os.unlink(resolved)
        gtype = self._geometry_type(src, relation_sql)
        layer = self.params.get("layer_name") or _layer_name_from_path(
            str(self.params["path"])
        )
        if is_nena_layer(str(layer), src.schema.field_names()) and gdal_available():
            self._write_nena(
                src, relation_sql, out_crs, resolved, str(layer), self.default_driver, gtype
            )
            return
        opts = [
            "FORMAT GDAL",
            f"DRIVER '{self.default_driver}'",
            f"GEOMETRY_TYPE '{gtype}'",
        ]
        if out_crs is not None:
            opts.append(f"SRS '{out_crs.authority_string()}'")
        opts.append(f"LAYER_NAME '{_sql_escape(str(layer))}'")
        self._copy(src, relation_sql, opts)


def _layer_name_from_path(path: str) -> str:
    """A safe layer name derived from the file name (no dots, no directories)."""
    base = os.path.basename(path.replace("\\", "/"))
    stem = base[: base.rfind(".")] if "." in base else base
    return stem or "layer"


def _sql_escape(text: str) -> str:
    return text.replace("'", "''")
