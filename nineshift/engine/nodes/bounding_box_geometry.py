"""``geometry.bounding_box`` - replace each geometry with its enclosing rectangle.

The axis-aligned extent of a geometry, as a rectangle. Useful for coarse
"does this fall in the right part of the county" checks, for indexing, and for
turning a messy polygon into a simple footprint for a quick map. The result is
always a (possibly degenerate) polygon; the port's name and CRS are unchanged.
"""

from __future__ import annotations

import logging
from typing import Any

from nineshift.engine.nodes._geometry import GeometryReplaceNode

__all__ = ["BoundingBoxGeometry"]

logger = logging.getLogger(__name__)


class BoundingBoxGeometry(GeometryReplaceNode):
    type_id = "geometry.bounding_box"
    display_name = "Bounding Box"
    category = "geospatial"
    description = "Replace each geometry with its axis-aligned enclosing rectangle."

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {"type": "object", "properties": {}, "additionalProperties": False}

    def _geom_expr(self, geom: str) -> str:
        return f"ST_Envelope({self._col(geom)})"
