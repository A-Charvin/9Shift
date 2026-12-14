"""``geometry.make_valid`` - repair invalid geometries.

A slice of real municipal data - old coverages, hand-digitised parcels,
buffer-and-dissolve output - contains self-intersections, bowties, and unclosed
rings that GDAL happily stores but many operations choke on. ``ST_MakeValid``
repairs these into valid geometry (possibly a multi-part), so downstream
overlay, simplify, and write steps stop failing on bad input. The port's
geometry name and CRS are unchanged.
"""

from __future__ import annotations

import logging
from typing import Any

from nineshift.engine.nodes._geometry import GeometryReplaceNode

__all__ = ["MakeValidGeometry"]

logger = logging.getLogger(__name__)


class MakeValidGeometry(GeometryReplaceNode):
    type_id = "geometry.make_valid"
    display_name = "Make Valid"
    category = "geospatial"
    description = "Repair invalid geometries (self-intersections, unclosed rings, …)."

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {"type": "object", "properties": {}, "additionalProperties": False}

    def _geom_expr(self, geom: str) -> str:
        return f"ST_MakeValid({self._col(geom)})"
