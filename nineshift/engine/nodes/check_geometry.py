"""``validate.geometry_valid`` - fail if any geometry is invalid.

A slice of real municipal data - old coverages, hand-digitised parcels,
buffer-and-dissolve output - contains self-intersections, bowties, and unclosed
rings that store fine but break overlay, simplify, and write steps later.
``ST_IsValid`` flags them here, at the gate, instead of letting a confusing error
surface three nodes downstream.

The gate does not repair anything - that is ``geometry.make_valid``'s job - it
stops the flow and says so. Feed it through a Make Valid node upstream, or drop
the bad rows, then re-run. (This build of DuckDB spatial has no
``ST_IsValidReason``, so the gate shows the first offending geometry as WKT
rather than naming the exact flaw.)
"""

from __future__ import annotations

import logging
from typing import Any

from nineshift.engine.model import FeatureTable, load_spatial, registered
from nineshift.engine.nodes._sql import quote_ident
from nineshift.engine.nodes._validate import ValidationNode
from nineshift.engine.schema import Schema, SchemaError

__all__ = ["CheckGeometry"]

logger = logging.getLogger(__name__)


class CheckGeometry(ValidationNode):
    type_id = "validate.geometry_valid"
    display_name = "Check Geometry"
    category = "validation"
    description = "Stop if any geometry is invalid (self-intersections, unclosed rings, …)."

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {"type": "object", "properties": {}, "additionalProperties": False}

    def _check_config(self, schema: Schema) -> None:
        if schema.geometry_field is None:
            raise SchemaError(
                "This table has no geometry column to check",
                field=None,
                hint="Build geometry first - set an X/Y pair or a WKT column on the reader.",
            )

    def _validate(self, src: FeatureTable) -> None:
        geom = src.schema.geometry_field
        if geom is None:  # pragma: no cover - guarded by _check_config via infer_schema
            return
        src.engine.require("spatial")
        load_spatial(src.connection)
        col = quote_ident(geom)
        bad_expr = f"NOT ST_IsValid({col})"

        with registered({"in": src}) as aliases:
            alias = aliases["in"]
            bad = src.sql(
                f"SELECT COUNT(*) FROM {alias} WHERE {bad_expr}"
            ).fetchall()
            count = int(bad[0][0] or 0) if bad else 0
            if not count:
                return
            sample = src.sql(
                f"SELECT ST_AsText({col}) FROM {alias} WHERE {bad_expr} LIMIT 1"
            ).fetchall()

        example = sample[0][0] if sample else None
        shown = f" First: {example}." if example else ""
        raise SchemaError(
            f"{count} row{'s' if count != 1 else ''} have an invalid geometry.{shown}",
            field=None,
            hint="Add a Make Valid node upstream to repair the geometry, "
            "or remove the bad rows, then re-run.",
        )
