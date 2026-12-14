"""``geometry.from_wkt`` - build a geometry column from WKT text.

The bridge from an attribute table to a spatial one: a CSV or Excel sheet that
carries a ``geometry``/``wkt``/``shape`` column of ``POINT(...)`` /
``POLYGON(...)`` strings becomes a real geometry layer without going back to
the reader. Optionally stamps a CRS on the result (``ST_SetCRS``); without one
the geometry is CRS-less, which every spatial writer downstream will refuse
with a fixable hint rather than guessing.
"""

from __future__ import annotations

import logging
from typing import Any

from nineshift.engine.model import FeatureTable, load_spatial, registered
from nineshift.engine.nodes._sql import quote_ident
from nineshift.engine.nodes._transform import TransformNode
from nineshift.engine.schema import CRS, FieldDef, FieldType, Schema, SchemaError

__all__ = ["FromWkt"]

logger = logging.getLogger(__name__)

DEFAULT_OUTPUT = "geometry"


class FromWkt(TransformNode):
    type_id = "geometry.from_wkt"
    display_name = "Build Geometry from WKT"
    category = "geospatial"
    description = "Build a geometry column from a WKT text column."

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "field": {"type": "string", "description": "Text column holding WKT."},
                "output_field": {
                    "type": "string",
                    "default": DEFAULT_OUTPUT,
                    "description": "Name for the new geometry column.",
                },
                "source_crs": {
                    "type": "integer",
                    "description": "EPSG code of the WKT coordinates (e.g. 4326).",
                },
            },
            "required": ["field"],
            "additionalProperties": False,
        }

    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)
        wkt_field = str(self.params["field"])
        source = in_schema.get_field(wkt_field)
        if source is None:
            from nineshift.engine.expr import suggest_field

            hint = None
            suggestion = suggest_field(wkt_field, in_schema.field_names())
            if suggestion is not None:
                hint = f"Did you mean {suggestion.upper()}?"
            else:
                hint = "Available fields: " + ", ".join(in_schema.field_names())
            raise SchemaError(
                f"Column {wkt_field!r} is not in the incoming table",
                field="field",
                hint=hint,
            )
        if source.type is not FieldType.VARCHAR:
            raise SchemaError(
                f"Column {wkt_field!r} is {source.type.value}, not text",
                field="field",
                hint="WKT lives in a text column.",
            )

        out_name = str(self.params.get("output_field") or DEFAULT_OUTPUT)
        epsg = self.params.get("source_crs")
        crs = CRS.from_epsg(int(epsg)) if epsg is not None else None

        fields = list(in_schema.fields)
        geom_field = FieldDef(name=out_name, type=FieldType.GEOMETRY, crs=crs)
        existing_idx = next(
            (i for i, f in enumerate(fields) if f.name == out_name), None
        )
        if existing_idx is not None:
            fields[existing_idx] = geom_field
        else:
            fields.append(geom_field)

        out_schema = Schema(
            fields=tuple(fields),
            geometry_field=out_name,
            crs=crs,
            row_count=in_schema.row_count,
            provenance={**in_schema.provenance, "source": self.type_id},
        )
        return {"out": out_schema}

    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        src = inputs["in"]
        src.engine.require("spatial")
        out_schema = self.infer_schema({"in": src.schema})["out"]
        wkt_field = str(self.params["field"])
        out_name = str(self.params.get("output_field") or DEFAULT_OUTPUT)
        epsg = self.params.get("source_crs")

        load_spatial(src.connection)
        geom_expr = f"ST_GeomFromText({quote_ident(wkt_field)})"
        if epsg is not None:
            geom_expr = f"ST_SetCRS({geom_expr}, 'EPSG:{int(epsg)}')"

        with registered({"in": src}) as aliases:
            alias = aliases["in"]
            if out_schema.get_field(out_name) is not None and any(
                f.name == out_name for f in src.schema.fields
            ):
                rel = src.sql(
                    f"SELECT * REPLACE ({geom_expr} AS {quote_ident(out_name)}) FROM {alias}"
                )
            else:
                rel = src.sql(
                    f"SELECT *, {geom_expr} AS {quote_ident(out_name)} FROM {alias}"
                )
        return {"out": self._table(src, rel, schema=out_schema)}
