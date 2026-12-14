"""``row.filter`` - keep (or split) rows by a validated DuckDB SQL expression."""

from __future__ import annotations

import logging
from typing import Any, ClassVar

from nineshift.engine.expr import validate_expression
from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.node import Node, PortSpec
from nineshift.engine.schema import Schema, SchemaError

__all__ = ["RowFilter"]

logger = logging.getLogger(__name__)


class RowFilter(Node):
    type_id = "row.filter"
    display_name = "Filter Rows"
    category = "transform"
    description = "Keep rows where a SQL expression is true; optionally emit the rest."
    input_ports: ClassVar[dict[str, PortSpec]] = {"in": PortSpec("in", "Rows")}
    output_ports: ClassVar[dict[str, PortSpec]] = {
        "passed": PortSpec("passed", "Passed", geometry=True),
        "failed": PortSpec("failed", "Failed", geometry=True),
    }

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "expression": {
                    "type": "string",
                    "description": "DuckDB SQL boolean expression, e.g. STATE = 'MN'.",
                },
                "emit_failed": {
                    "type": "boolean",
                    "default": False,
                    "description": "Also output rows that do not match (the complement).",
                },
            },
            "required": ["expression"],
            "additionalProperties": False,
        }

    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        if "in" not in input_schemas:
            raise SchemaError(
                "Filter node has no input connected",
                hint="Connect an upstream node to this filter's input port.",
            )
        in_schema = input_schemas["in"]
        validate_expression(str(self.params["expression"]), in_schema)
        # Filtering preserves the row shape; the failed port has the same shape.
        return {"passed": in_schema, "failed": in_schema}

    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        src = inputs["in"]
        expression = str(self.params["expression"])
        # Validate up front so a bad expression fails before we touch data.
        self.infer_schema({"in": src.schema})

        with registered({"in": src}) as aliases:
            alias = aliases["in"]
            passed_rel = src.sql(f"SELECT * FROM {alias} WHERE ({expression})")
            if self.params.get("emit_failed"):
                failed_rel = src.sql(f"SELECT * FROM {alias} WHERE NOT ({expression})")
            else:
                failed_rel = src.sql(f"SELECT * FROM {alias} WHERE FALSE")

        def _table(rel: Any) -> FeatureTable:
            return FeatureTable(
                relation=rel,
                schema=src.schema,
                connection=src.connection,
                crs=src.crs,
                geometry_field=src.geometry_field,
                provenance={"source": "row.filter", "expression": expression},
            )

        return {"passed": _table(passed_rel), "failed": _table(failed_rel)}
