"""``join.spatial`` - enrich left rows with right rows they overlap in space.

The bread-and-butter spatial operation: take address *points* and attach the
*parcel polygon* each one falls inside, or take parcel polygons and tag them with
the school-attendance zone they intersect. The predicate is chosen from a small
plain-language list (``intersects``, ``within``, ``contains``, ``touches`` …)
that maps straight onto DuckDB-spatial's ``ST_*`` functions - 9Shift writes no
geometry maths of its own.

Both inputs must carry geometry. A row of the left table is kept once per right
row that matches, so a left point in two overlapping zones yields two rows -
standard SQL join semantics, surfaced honestly rather than hidden.
"""

from __future__ import annotations

import logging
from typing import Any

from nineshift.engine.model import FeatureTable, load_spatial
from nineshift.engine.nodes._join import JoinNode
from nineshift.engine.schema import Schema, SchemaError

__all__ = ["SpatialJoin"]

logger = logging.getLogger(__name__)

# Plain-language predicate -> the ST_* function that implements it, and the
# short phrase shown in the UI description. Direction matters: the expression is
# ``ST_<fn>(left, right)``, so "within" means the *left* geometry is inside the
# right one (a point within a parcel), which is what people expect.
_PREDICATES: dict[str, str] = {
    "intersects": "ST_Intersects",
    "within": "ST_Within",
    "contains": "ST_Contains",
    "touches": "ST_Touches",
    "crosses": "ST_Crosses",
    "overlaps": "ST_Overlaps",
    "disjoint": "ST_Disjoint",
    "covered_by": "ST_CoveredBy",
    "covers": "ST_Covers",
}


class SpatialJoin(JoinNode):
    type_id = "join.spatial"
    display_name = "Spatial Join"
    category = "geospatial"
    description = "Attach right-hand rows to left rows they overlap in space."

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "predicate": {
                    "type": "string",
                    "enum": list(_PREDICATES),
                    "default": "intersects",
                    "description": "How the two geometries must relate.",
                },
            },
            "required": ["predicate"],
            "additionalProperties": False,
        }

    def _predicate(self) -> str:
        name = str(self.params.get("predicate", "intersects"))
        try:
            return _PREDICATES[name]
        except KeyError:
            allowed = ", ".join(_PREDICATES)
            raise SchemaError(
                f"Unknown spatial predicate {name!r}",
                field="predicate",
                hint=f"Choose one of: {allowed}.",
            ) from None

    def _require_geometry(self, schema: Schema, side: str) -> str:
        if schema.geometry_field is None:
            raise SchemaError(
                f"The {side} input to Spatial Join has no geometry column",
                field="predicate",
                hint="Both inputs must carry geometry. Build geometry upstream "
                "(set X/Y or a WKT column on the reader, or add a "
                "'Build Geometry from WKT' node).",
            )
        return schema.geometry_field

    def _on(self, left: Schema, right: Schema) -> str:
        lg = self._require_geometry(left, "left")
        rg = self._require_geometry(right, "right")
        fn = self._predicate()
        return f"{fn}(l.{self._col(lg)}, r.{self._col(rg)})"

    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        inputs["left"].engine.require("spatial")
        load_spatial(inputs["left"].connection)
        return super().run(inputs)
