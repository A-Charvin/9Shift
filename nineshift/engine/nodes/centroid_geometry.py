"""``geometry.centroid`` - replace each geometry with the centre of its extent.

Turns polygons and lines into a single representative point (for labelling, for
point-based joins, or to reduce a parcel layer to dots). For a point the
centroid is the point itself, so the node is a safe no-op on point layers. The
port's geometry name and CRS are unchanged.
"""

from __future__ import annotations

import logging
from typing import Any

from nineshift.engine.nodes._geometry import GeometryReplaceNode

__all__ = ["CentroidGeometry"]

logger = logging.getLogger(__name__)


class CentroidGeometry(GeometryReplaceNode):
    type_id = "geometry.centroid"
    display_name = "Centroid"
    category = "geospatial"
    description = "Replace each geometry with the centre of its extent (a point)."

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {"type": "object", "properties": {}, "additionalProperties": False}

    def _geom_expr(self, geom: str) -> str:
        return f"ST_Centroid({self._col(geom)})"
