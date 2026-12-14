"""``write.shapefile`` - write an ESRI Shapefile (``.shp``).

GDAL writes the ``.shx``/``.dbf``/``.prj`` sidecars alongside the ``.shp``.
Shapefile field names are capped at 10 characters, so GDAL truncates longer
names - the node surfaces that as a warning rather than failing the write.
"""

from __future__ import annotations

import logging
from typing import Any, ClassVar

from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes._writer import VectorWriter
from nineshift.engine.schema import CRS, Schema, SchemaError

__all__ = ["WriteShapefile"]

logger = logging.getLogger(__name__)

#: dBASE's field-name limit; longer names are truncated by the driver.
DBF_NAME_LIMIT = 10


class WriteShapefile(VectorWriter):
    type_id = "write.shapefile"
    display_name = "Write Shapefile"
    category = "output"
    description = "Write the table to an ESRI Shapefile, optionally reprojecting."
    default_driver = "ESRI Shapefile"
    file_hint = "a .shp path"
    output_extensions: ClassVar[tuple[str, ...]] = (".shp",)
    output_default_extension: ClassVar[str] = ".shp"
    # The Shapefile driver writes an attribute-only table (unknown geometry
    # type, every feature empty) without complaint.
    requires_geometry = False

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": cls._output_properties(),
            "required": ["path"],
            "additionalProperties": False,
        }

    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        out = super().infer_schema(input_schemas)
        in_schema = input_schemas["in"]
        long_names = [f.name for f in in_schema.fields if len(f.name) > DBF_NAME_LIMIT]
        if long_names:
            warnings = list(out["out"].provenance.get("warnings", []))
            warnings.append(
                "Shapefile field names are limited to "
                f"{DBF_NAME_LIMIT} characters; these were shortened: "
                + ", ".join(long_names[:5])
                + ("..." if len(long_names) > 5 else "")
            )
            out["out"] = Schema(
                fields=out["out"].fields,
                geometry_field=out["out"].geometry_field,
                crs=out["out"].crs,
                row_count=out["out"].row_count,
                provenance={**out["out"].provenance, "warnings": warnings},
            )
        return out

    def _write(self, src: FeatureTable, relation_sql: str, out_crs: CRS | None) -> None:
        opts = ["FORMAT GDAL", f"DRIVER '{self.default_driver}'"]
        if out_crs is not None:
            opts.append(f"SRS '{out_crs.authority_string()}'")
        try:
            self._copy(src, relation_sql, opts)
        except SchemaError:
            raise
        except Exception as exc:
            raise SchemaError(
                f"Could not write the Shapefile: {exc}",
                field="path",
                hint=(
                    "Shapefiles cannot hold a geometry column with mixed types, "
                    "or a NULL geometry. Check the incoming data, or write GeoPackage instead."
                ),
            ) from exc
