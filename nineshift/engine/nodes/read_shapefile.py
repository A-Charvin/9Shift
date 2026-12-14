"""``read.shapefile`` - read a Shapefile (``.shp``) as a layer.

GDAL reads the sibling ``.dbf``/``.shx``/``.prj`` files off the ``.shp`` path,
so the node takes the ``.shp`` and never asks the user to pick sidecars.
"""

from __future__ import annotations

from nineshift.engine.nodes._vector import VectorReader

__all__ = ["ReadShapefile"]


class ReadShapefile(VectorReader):
    type_id = "read.shapefile"
    display_name = "Read Shapefile"
    category = "input"
    description = "Read a Shapefile (.shp), including its .dbf attributes."
    file_hint = "a .shp file"
