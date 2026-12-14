"""``field.select`` - keep, drop, or reorder columns.

The everyday "I only need these columns" / "drop the junk" node. In ``keep``
mode the output columns are exactly the listed ones, in the listed order (so it
doubles as a reorderer); in ``drop`` mode everything *except* the listed ones
survives, in their original order. Dropping the geometry column clears the
port's geometry, so a spatial writer downstream refuses with a fixable hint
rather than writing NULL geometry.
"""

from __future__ import annotations

import logging
from typing import Any

from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.nodes._sql import quote_ident
from nineshift.engine.nodes._transform import TransformNode
from nineshift.engine.schema import FieldDef, Schema, SchemaError

__all__ = ["SelectFields"]

logger = logging.getLogger(__name__)


class SelectFields(TransformNode):
    type_id = "field.select"
    display_name = "Select Fields"
    category = "transform"
    description = "Keep, drop, or reorder columns by name."

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["keep", "drop"],
                    "default": "keep",
                    "description": "'keep' lists the columns to retain (in order); "
                    "'drop' lists the columns to remove.",
                },
                "fields": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Column names, in the order you want them.",
                },
            },
            "required": ["fields"],
            "additionalProperties": False,
        }

    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)
        mode = str(self.params.get("mode", "keep"))
        fields = [str(f) for f in self.params["fields"]]
        self._require_fields(in_schema, fields, label="field")

        if mode == "keep":
            out_fields = self._ordered(in_schema, fields)
        else:
            drop = {f.lower() for f in fields}
            out_fields = tuple(f for f in in_schema.fields if f.name.lower() not in drop)

        out_schema = self._rebuild(in_schema, out_fields)
        return {"out": out_schema}

    def _ordered(self, in_schema: Schema, names: list[str]) -> tuple[FieldDef, ...]:
        """Fields in the requested order (case-insensitive lookup)."""
        by_lower = {f.name.lower(): f for f in in_schema.fields}
        return tuple(by_lower[n.lower()] for n in names)

    def _rebuild(self, in_schema: Schema, fields: tuple[FieldDef, ...]) -> Schema:
        """A new schema whose geometry survives only if its column did."""
        geom = in_schema.geometry_field
        geom_kept = geom is not None and any(f.name == geom for f in fields)
        return Schema(
            fields=fields,
            geometry_field=geom if geom_kept else None,
            crs=in_schema.crs if geom_kept else None,
            row_count=in_schema.row_count,
            provenance={**in_schema.provenance, "source": self.type_id},
        )

    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        src = inputs["in"]
        out_schema = self.infer_schema({"in": src.schema})["out"]
        mode = str(self.params.get("mode", "keep"))
        fields = [str(f) for f in self.params["fields"]]

        with registered({"in": src}) as aliases:
            alias = aliases["in"]
            if mode == "keep":
                cols = ", ".join(quote_ident(self._resolve(src, n)) for n in fields)
                rel = src.sql(f"SELECT {cols} FROM {alias}")
            else:
                # The backend renders the drop: ``* EXCLUDE`` where available,
                # an explicit surviving-column list where not.
                rel = src.sql(
                    src.engine.select_excluding(
                        alias,
                        src.schema.field_names(),
                        [self._resolve(src, n) for n in fields],
                    )
                )

        return {"out": self._table(src, rel, schema=out_schema)}

    def _resolve(self, src: FeatureTable, name: str) -> str:
        """The real (case-correct) column name for ``name`` as spelled on input."""
        for col in src.columns():
            if col.lower() == name.lower():
                return col
        raise SchemaError(  # pragma: no cover - infer_schema already checked
            f"Field {name!r} is not in the incoming table",
            hint="Available fields: " + ", ".join(src.columns()),
        )
