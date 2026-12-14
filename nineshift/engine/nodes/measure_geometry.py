"""``geometry.measure`` - add an area, length, or perimeter field.

The measurement is computed in the layer's own CRS units (square metres for a
UTM layer, square degrees for WGS 84 - which is why measuring area in
longitude/latitude is meaningless; reproject to a projected CRS first if the
numbers must be real ground units). The geometry is left in place; a new
``DOUBLE`` column carries the measurement.
"""

from __future__ import annotations

import logging
from typing import Any

from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.nodes._geometry import GeometryNode
from nineshift.engine.nodes._sql import quote_ident
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError

__all__ = ["MeasureGeometry"]

logger = logging.getLogger(__name__)

_MEASURES = {
    "area": "ST_Area",
    "length": "ST_Length",
    "perimeter": "ST_Perimeter",
}


class MeasureGeometry(GeometryNode):
    type_id = "geometry.measure"
    display_name = "Measure"
    category = "geospatial"
    description = "Add an area, length, or perimeter field computed from the geometry."

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "field": {"type": "string", "description": "Name for the new measurement column."},
                "measure": {
                    "type": "string",
                    "enum": sorted(_MEASURES),
                    "description": "Which measurement to compute.",
                },
            },
            "required": ["field", "measure"],
            "additionalProperties": False,
        }

    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)
        geom = self._require_geometry(in_schema)
        new_name = str(self.params["field"])
        existing = in_schema.get_field(new_name)
        if existing is not None:
            raise SchemaError(
                f"Field {existing.name!r} already exists",
                field="field",
                hint="Pick a different name, or use a Create Field node to overwrite.",
            )
        new_field = FieldDef(name=new_name, type=FieldType.DOUBLE)
        fields = in_schema.fields + (new_field,)
        out_schema = Schema(
            fields=fields,
            geometry_field=in_schema.geometry_field,
            crs=in_schema.crs,
            row_count=in_schema.row_count,
            provenance={**in_schema.provenance, "source": self.type_id},
        )
        logger.debug("measure: %s(%s) -> %s", self.params["measure"], geom, new_name)
        return {"out": out_schema}

    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        src = inputs["in"]
        src.engine.require("spatial")
        out_schema = self.infer_schema({"in": src.schema})["out"]
        geom = self._require_geometry(src.schema)
        new_name = str(self.params["field"])
        func = _MEASURES[str(self.params["measure"])]

        with registered({"in": src}) as aliases:
            rel = src.sql(
                f"SELECT *, {func}({quote_ident(geom)}) AS {quote_ident(new_name)} "
                f"FROM {aliases['in']}"
            )
        return {"out": self._table(src, rel, schema=out_schema)}
