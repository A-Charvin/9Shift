"""``geometry.buffer`` - grow (or shrink) every geometry by a fixed distance.

The classic "find everything within N metres" / "give this point a catchment"
operation. A positive distance grows a geometry, a negative one shrinks it (and
can collapse a small polygon to nothing - expected for an erosion). The result
is always a polygon, but the port's geometry name and CRS are unchanged, so a
writer downstream does not care that points became areas.
"""

from __future__ import annotations

import logging
from typing import Any

from nineshift.engine.nodes._geometry import GeometryReplaceNode

__all__ = ["BufferGeometry"]

logger = logging.getLogger(__name__)


class BufferGeometry(GeometryReplaceNode):
    type_id = "geometry.buffer"
    display_name = "Buffer"
    category = "geospatial"
    description = "Grow or shrink each geometry by a fixed distance."

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "distance": {
                    "type": "number",
                    "description": "Buffer distance in the layer's CRS units "
                    "(negative shrinks).",
                },
            },
            "required": ["distance"],
            "additionalProperties": False,
        }

    def _geom_expr(self, geom: str) -> str:
        return f"ST_Buffer({self._col(geom)}, {self._num(self.params['distance'])})"
