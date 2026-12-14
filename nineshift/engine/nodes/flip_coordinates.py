"""``geometry.flip_coordinates`` - swap X and Y on every geometry.

The single most common coordinate bug in municipal data: a source that stored
latitude, longitude but was declared longitude, latitude (or vice versa), so
every point lands in the wrong hemisphere. Rather than reproject - which cannot
fix swapped axes - this node exchanges the two ordinates. It is the fix for
"I set the CRS right and my points are still in the ocean."
"""

from __future__ import annotations

import logging
from typing import Any

from nineshift.engine.nodes._geometry import GeometryReplaceNode

__all__ = ["FlipCoordinates"]

logger = logging.getLogger(__name__)


class FlipCoordinates(GeometryReplaceNode):
    type_id = "geometry.flip_coordinates"
    display_name = "Flip X/Y"
    category = "geospatial"
    description = "Swap X and Y on every geometry (fixes lat/long swapped at the source)."

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {"type": "object", "properties": {}, "additionalProperties": False}

    def _geom_expr(self, geom: str) -> str:
        return f"ST_FlipCoordinates({self._col(geom)})"
