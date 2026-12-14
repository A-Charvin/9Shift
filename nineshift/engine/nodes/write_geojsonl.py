"""``write.geojsonl`` - write newline-delimited GeoJSON (``.geojsonl``).

One feature per line, which streams well and diffs cleanly - useful for handing
a slice of a larger dataset to someone else.

**GeoJSONL is always longitude/latitude.** GDAL's ``GeoJSONSeq`` driver defaults
to RFC 7946, which requires WGS 84, and it *silently reprojects* on the way out:
pass it EPSG:26915 (metres) and it writes lon/lat degrees, discards the ``SRS``
you asked for, and stores no CRS in the file at all. There is no ``.prj``, no
``crs`` member, nothing - so the CRS cannot survive the round trip.

So this writer does not pretend otherwise:

* it always writes **EPSG:4326**, reprojecting first when the input is in
  another CRS, and
* it says so in a warning on the schema, so nobody downstream mistakes the
  numbers for metres.

Pass ``LAYER_CREATION_OPTIONS 'RFC7946=NO'`` only if you want projected
coordinates kept as-is; 9Shift does not do that, because a GeoJSONL file with
metre coordinates and no CRS record is unreadable by everything else.
"""

from __future__ import annotations

from typing import Any, ClassVar

from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes._writer import VectorWriter
from nineshift.engine.schema import CRS, Schema

__all__ = ["WriteGeojsonl"]

#: RFC 7946 mandates WGS 84; the driver enforces it by reprojecting on write.
GEOJSONL_CRS = 4326


class WriteGeojsonl(VectorWriter):
    type_id = "write.geojsonl"
    display_name = "Write GeoJSONL"
    category = "output"
    description = "Write one GeoJSON feature per line (always WGS 84)."
    default_driver = "GeoJSONSeq"
    file_hint = "a .geojsonl path"
    output_extensions: ClassVar[tuple[str, ...]] = (".geojsonl", ".jsonl", ".ndjson")
    output_default_extension: ClassVar[str] = ".geojsonl"
    # The GeoJSONSeq driver writes geometry-less rows as null-geometry
    # features, same as GeoJSON.
    requires_geometry = False

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": cls._output_properties(),
            "required": ["path"],
            "additionalProperties": False,
        }

    # -- contract ---------------------------------------------------------
    def _output_crs(self, in_schema: Schema) -> tuple[CRS | None, bool]:
        """GeoJSONL is always WGS 84, whatever the input CRS is."""
        target = CRS.from_epsg(GEOJSONL_CRS)
        if in_schema.crs is None:
            return target, False
        if in_schema.crs.is_equal(target):
            return target, False
        return target, True

    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        out = super().infer_schema(input_schemas)
        warnings = list(out["out"].provenance.get("warnings", []))
        warnings.append(
            "GeoJSONL is always written as WGS 84 longitude/latitude "
            "(the format requires it); coordinates are reprojected if needed."
        )
        out["out"] = Schema(
            fields=out["out"].fields,
            geometry_field=out["out"].geometry_field,
            crs=CRS.from_epsg(GEOJSONL_CRS),
            row_count=out["out"].row_count,
            provenance={**out["out"].provenance, "warnings": warnings},
        )
        return out

    def _write(self, src: FeatureTable, relation_sql: str, out_crs: CRS | None) -> None:
        # No SRS option: GeoJSONSeq is RFC 7946 and reprojects to WGS 84 itself.
        # Passing SRS 'EPSG:26915' would be a lie - it writes degrees anyway.
        self._copy(src, relation_sql, ["FORMAT GDAL", f"DRIVER '{self.default_driver}'"])
