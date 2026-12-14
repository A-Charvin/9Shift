"""``read.geopackage`` - read a layer from a GeoPackage (``.gpkg``)."""

from __future__ import annotations

from nineshift.engine.nodes._vector import VectorReader

__all__ = ["ReadGeopackage"]


class ReadGeopackage(VectorReader):
    type_id = "read.geopackage"
    display_name = "Read GeoPackage"
    category = "input"
    description = "Read a layer from a GeoPackage (.gpkg)."
    file_hint = "a .gpkg file"
