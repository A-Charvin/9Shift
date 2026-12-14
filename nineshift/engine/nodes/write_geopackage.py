"""``write.geopackage`` - persist a ``FeatureTable`` to a GeoPackage.

GDAL writes one layer per file, named after the file stem. Writing to a path
that already exists replaces that layer rather than adding a second one, so the
node says so in a warning instead of letting a silent overwrite surprise anyone.
"""

from __future__ import annotations

import logging
import os
from typing import Any, ClassVar

from nineshift.engine.model import FeatureTable
from nineshift.engine.ng911_schema_patch import gdal_available, is_nena_layer
from nineshift.engine.nodes._sql import quote_ident
from nineshift.engine.nodes._writer import VectorWriter
from nineshift.engine.schema import CRS, Schema

__all__ = ["WriteGeopackage"]

logger = logging.getLogger(__name__)


class WriteGeopackage(VectorWriter):
    type_id = "write.geopackage"
    display_name = "Write GeoPackage"
    category = "output"
    description = "Write the table to a GeoPackage, optionally reprojecting."
    default_driver = "GPKG"
    file_hint = "a .gpkg path"
    output_extensions: ClassVar[tuple[str, ...]] = (".gpkg",)
    output_default_extension: ClassVar[str] = ".gpkg"
    # GPKG layers may hold features with NULL geometry; GDAL writes an
    # attribute-only table as exactly that.
    requires_geometry = False

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                **cls._output_properties(),
                "layer_name": {
                    "type": "string",
                    "description": "Layer name; the file name is used if omitted.",
                },
            },
            "required": ["path"],
            "additionalProperties": False,
        }

    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        out = super().infer_schema(input_schemas)
        path = self.params.get("path")
        if isinstance(path, str) and os.path.exists(path):
            warnings = list(out["out"].provenance.get("warnings", []))
            warnings.append(
                f"{os.path.basename(path)} already exists; its layer is replaced by this run."
            )
            out["out"] = Schema(
                fields=out["out"].fields,
                geometry_field=out["out"].geometry_field,
                crs=out["out"].crs,
                row_count=out["out"].row_count,
                provenance={**out["out"].provenance, "warnings": warnings},
            )
        return out

    def _geometry_type_option(self, src: FeatureTable, relation_sql: str) -> str | None:
        """Declared GPKG geometry type for single-family tables.

        The NENA template declares concrete types (POINT / MULTILINESTRING /
        MULTIPOLYGON); a generic GEOMETRY declaration is the fallback for
        mixed-family or geometry-less tables. Singles promote to multi for
        line/polygon families, as GDAL does on write.
        """
        geom = src.geometry_field
        if geom is None:
            return None
        geom_sql = quote_ident(geom)
        rows = src.connection.sql(
            f"SELECT DISTINCT ST_GeometryType({geom_sql}) FROM ({relation_sql}) AS t "
            f"WHERE {geom_sql} IS NOT NULL"
        ).fetchall()
        types = {str(r[0]).upper() for r in rows if r and r[0] is not None}
        if not types:
            return None
        if types <= {"LINESTRING", "MULTILINESTRING"}:
            return "MULTILINESTRING"
        if types <= {"POLYGON", "MULTIPOLYGON"}:
            return "MULTIPOLYGON"
        if types == {"POINT"}:
            return "POINT"  # template point layers declare POINT
        if types <= {"POINT", "MULTIPOINT"}:
            return "MULTIPOINT"
        if types == {"GEOMETRYCOLLECTION"}:
            return "GEOMETRYCOLLECTION"
        return None

    def _write(self, src: FeatureTable, relation_sql: str, out_crs: CRS | None) -> None:
        # GDAL names a GeoPackage layer after the file stem and truncates it at
        # the *first dot*, so "addresses.v2.gpkg" would silently become the
        # layer "addresses". Always pass an explicit name.
        layer = self.params.get("layer_name") or _layer_name_from_path(str(self.params["path"]))
        if is_nena_layer(str(layer), src.schema.field_names()) and gdal_available():
            self._write_nena(
                src,
                relation_sql,
                out_crs,
                self._resolve_output_path(str(self.params["path"])),
                str(layer),
                self.default_driver,
                self._geometry_type_option(src, relation_sql),
            )
            return
        opts = ["FORMAT GDAL", f"DRIVER '{self.default_driver}'"]
        gtype = self._geometry_type_option(src, relation_sql)
        if gtype is not None:
            opts.append(f"GEOMETRY_TYPE '{gtype}'")
        if out_crs is not None:
            opts.append(f"SRS '{out_crs.authority_string()}'")
        opts.append(f"LAYER_NAME '{_sql_escape(str(layer))}'")
        self._copy(src, relation_sql, opts)


def _layer_name_from_path(path: str) -> str:
    """A safe layer name derived from the file name (no dots, no directories)."""
    base = os.path.basename(path)
    stem = base[: base.rfind(".")] if "." in base else base
    return stem or "layer"


def _sql_escape(text: str) -> str:
    return text.replace("'", "''")
