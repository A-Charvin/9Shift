"""``read.geojsonl`` - read newline-delimited GeoJSON (``.geojsonl``).

GDAL's ``GeoJSONSeq`` driver reads one feature per line; the node's file
picker only needs the one path.
"""

from __future__ import annotations

from nineshift.engine.nodes._vector import VectorReader

__all__ = ["ReadGeojsonl"]


class ReadGeojsonl(VectorReader):
    type_id = "read.geojsonl"
    display_name = "Read GeoJSONL"
    category = "input"
    description = "Read newline-delimited GeoJSON (.geojsonl / .ndgeojson)."
    file_hint = "a .geojsonl file"
