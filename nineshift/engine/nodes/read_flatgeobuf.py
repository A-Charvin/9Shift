"""``read.flatgeobuf`` - read a FlatGeobuf (``.fgb``).

FlatGeobuf carries the CRS in its own header, so GDAL reports the layer's CRS
without any sidecar.
"""

from __future__ import annotations

from nineshift.engine.nodes._vector import VectorReader

__all__ = ["ReadFlatgeobuf"]


class ReadFlatgeobuf(VectorReader):
    type_id = "read.flatgeobuf"
    display_name = "Read FlatGeobuf"
    category = "input"
    description = "Read a FlatGeobuf (.fgb), a compact cloud-friendly format."
    file_hint = "a .fgb file"
