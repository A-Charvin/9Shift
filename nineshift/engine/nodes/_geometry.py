"""Shared plumbing for geometry transforms.

A geometry transform is a :class:`TransformNode` that requires its input to
carry a geometry column. Most of them replace that column with a derived one
(buffer, centroid, simplify, …) and keep the CRS and the column *name*, so the
port stays spatial and downstream writers keep working. The two that change the
shape instead - ``geometry.reproject`` (new CRS) and ``geometry.from_wkt``
(builds a geometry where there was none) - build a new ``Schema`` and say so.
"""

from __future__ import annotations

from typing import Any

from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.nodes._sql import quote_ident
from nineshift.engine.nodes._transform import TransformNode
from nineshift.engine.schema import Schema, SchemaError

__all__ = ["GeometryNode", "GeometryReplaceNode"]


class GeometryNode(TransformNode):
    """Base for transforms that require the incoming table to carry geometry."""

    def _require_geometry(self, in_schema: Schema) -> str:
        """Return the geometry column name, or a fixable error if there is none."""
        if in_schema.geometry_field is None:
            raise SchemaError(
                f"{self.display_name} needs a geometry column, "
                "but the incoming table has none",
                field="geometry",
                hint="Build geometry first - set an X/Y pair or a WKT column on the "
                "reader, or add a 'Build Geometry from WKT' node upstream.",
            )
        return in_schema.geometry_field


class GeometryReplaceNode(GeometryNode):
    """A transform that replaces the geometry column with a derived one.

    Subclasses implement :meth:`_geom_expr` - the DuckDB expression producing
    the new geometry from the named input geometry column. The column *name*
    and the CRS are preserved, so the port stays spatial and the row shape is
    unchanged; only the geometry values differ.
    """

    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)
        self._require_geometry(in_schema)
        return {"out": in_schema}

    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        src = inputs["in"]
        self.infer_schema({"in": src.schema})
        # Every node in this family builds geometry with ST_* functions.
        src.engine.require("spatial")
        geom = self._require_geometry(src.schema)
        expr = self._geom_expr(geom)
        with registered({"in": src}) as aliases:
            rel = src.sql(
                src.engine.select_replacing(
                    aliases["in"], src.schema.field_names(), {geom: expr}
                )
            )
        return {"out": self._table(src, rel)}

    def _geom_expr(self, geom: str) -> str:
        """The DuckDB expression for the new geometry, given the input column."""
        raise NotImplementedError

    @staticmethod
    def _col(geom: str) -> str:
        return quote_ident(geom)

    @staticmethod
    def _num(value: Any) -> str:  # noqa: ANN401 - a JSON number from params
        return repr(float(value))
