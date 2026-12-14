"""``write.geojson`` - write a GeoJSON ``FeatureCollection``.

The CRS is embedded as a ``crs`` member by GDAL when ``SRS`` is supplied, so a
non-WGS 84 output still round-trips. (RFC 7946 mandates WGS 84, but municipal
data is routinely handed over in a projected CRS, and silently reprojecting
behind the user's back is worse than honouring what they asked for.)
"""

from __future__ import annotations

from typing import Any, ClassVar

from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes._writer import VectorWriter
from nineshift.engine.schema import CRS

__all__ = ["WriteGeojson"]


class WriteGeojson(VectorWriter):
    type_id = "write.geojson"
    display_name = "Write GeoJSON"
    category = "output"
    description = "Write the table to GeoJSON, optionally reprojecting."
    default_driver = "GeoJSON"
    file_hint = "a .geojson path"
    output_extensions: ClassVar[tuple[str, ...]] = (".geojson", ".json")
    output_default_extension: ClassVar[str] = ".geojson"
    # A plain attribute table is valid GeoJSON: GDAL writes each feature with
    # "geometry": null, which RFC 7946 explicitly allows.
    requires_geometry = False

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                **cls._output_properties(),
                "layer_name": {
                    "type": "string",
                    "description": "FeatureCollection name written into the file.",
                },
            },
            "required": ["path"],
            "additionalProperties": False,
        }

    def _write(self, src: FeatureTable, relation_sql: str, out_crs: CRS | None) -> None:
        opts = ["FORMAT GDAL", f"DRIVER '{self.default_driver}'"]
        if out_crs is not None:
            opts.append(f"SRS '{out_crs.authority_string()}'")
        layer = self.params.get("layer_name")
        if layer:
            opts.append(f"LAYER_NAME '{_sql_escape(str(layer))}'")
        self._copy(src, relation_sql, opts)


def _sql_escape(text: str) -> str:
    return text.replace("'", "''")
