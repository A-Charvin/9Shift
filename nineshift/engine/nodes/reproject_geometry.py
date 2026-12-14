"""``geometry.reproject`` - change a layer's coordinate reference system.

Standalone reprojection (the writers also reproject on the way out, but having
it as a node lets you reproject mid-pipeline, preview the result, or branch to
two target CRSs). It needs the *source* CRS to do the maths, so an incoming
table with no CRS is refused with a fixable hint - reprojecting an unknown CRS
would just be a guess that silently corrupts coordinates.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any

from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.nodes._geometry import GeometryNode
from nineshift.engine.nodes._sql import quote_ident
from nineshift.engine.schema import CRS, Schema, SchemaError

__all__ = ["ReprojectGeometry"]

logger = logging.getLogger(__name__)


class ReprojectGeometry(GeometryNode):
    type_id = "geometry.reproject"
    display_name = "Reproject"
    category = "geospatial"
    description = "Reproject a layer to a different coordinate reference system."

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "target_crs": {
                    "type": "integer",
                    "description": "Target EPSG code, e.g. 26915 for UTM zone 15N.",
                },
            },
            "required": ["target_crs"],
            "additionalProperties": False,
        }

    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)
        self._require_geometry(in_schema)
        if in_schema.crs is None:
            raise SchemaError(
                "Cannot reproject: the incoming table has no CRS",
                field="target_crs",
                hint="Set the source CRS on the reader (or on an earlier step) so the "
                "engine knows what it is converting from.",
            )
        target = CRS.from_epsg(int(self.params["target_crs"]))
        out_schema = replace(
            in_schema,
            crs=target,
            provenance={**in_schema.provenance, "source": self.type_id},
        )
        return {"out": out_schema}

    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        src = inputs["in"]
        src.engine.require("spatial")
        out_schema = self.infer_schema({"in": src.schema})["out"]
        geom = self._require_geometry(src.schema)
        source_crs = src.crs
        assert source_crs is not None  # infer_schema guarantees it
        target = int(self.params["target_crs"])

        with registered({"in": src}) as aliases:
            rel = src.sql(
                "SELECT * REPLACE ("
                f"ST_Transform({quote_ident(geom)}, "
                f"'{source_crs.authority_string()}', 'EPSG:{target}') "
                f"AS {quote_ident(geom)}"
                f") FROM {aliases['in']}"
            )
        return {"out": self._table(src, rel, schema=out_schema)}
