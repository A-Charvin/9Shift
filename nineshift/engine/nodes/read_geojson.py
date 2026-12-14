"""``read.geojson`` - read a GeoJSON ``FeatureCollection``.

``ST_Read`` honours a GeoJSON ``crs`` member (an EPSG 26915 file reads back as
EPSG:26915), and treats a file with no ``crs`` member as WGS 84 - the RFC 7946
default, so no guessing is needed.
"""

from __future__ import annotations

from nineshift.engine.nodes._vector import VectorReader

__all__ = ["ReadGeojson"]


class ReadGeojson(VectorReader):
    type_id = "read.geojson"
    display_name = "Read GeoJSON"
    category = "input"
    description = "Read a GeoJSON FeatureCollection (.geojson)."
    file_hint = "a .geojson file"
