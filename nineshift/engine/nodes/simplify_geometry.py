"""``geometry.simplify`` - reduce a geometry's vertex count within a tolerance.

Large parcel and shoreline layers carry far more vertices than a 1:24k map can
show, which makes files huge and every downstream operation slow. Simplification
drops vertices that are within ``tolerance`` (in CRS units) of the line between
their neighbours, keeping the shape recognisable. ``preserve_topology`` keeps
the result valid at the cost of occasionally keeping a vertex it would
otherwise drop.
"""

from __future__ import annotations

import logging
from typing import Any

from nineshift.engine.nodes._geometry import GeometryReplaceNode

__all__ = ["SimplifyGeometry"]

logger = logging.getLogger(__name__)


class SimplifyGeometry(GeometryReplaceNode):
    type_id = "geometry.simplify"
    display_name = "Simplify"
    category = "geospatial"
    description = "Reduce a geometry's vertex count within a tolerance."

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "tolerance": {
                    "type": "number",
                    "description": "Maximum vertex movement, in the layer's CRS units.",
                },
                "preserve_topology": {
                    "type": "boolean",
                    "default": True,
                    "description": "Keep the simplified geometry valid.",
                },
            },
            "required": ["tolerance"],
            "additionalProperties": False,
        }

    def _geom_expr(self, geom: str) -> str:
        tol = self._num(self.params["tolerance"])
        if self.params.get("preserve_topology", True):
            return f"ST_SimplifyPreserveTopology({self._col(geom)}, {tol})"
        return f"ST_Simplify({self._col(geom)}, {tol})"
