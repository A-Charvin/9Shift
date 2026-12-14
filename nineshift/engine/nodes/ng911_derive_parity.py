"""``ng911.derive_parity`` - derive RoadCenterLine parity from address ranges.

NENA ``Parity_L``/``Parity_R`` are single-character codes (domain
``O`` Odd / ``E`` Even / ``B`` Both / ``Z`` Zero). They are derived from the
range numbers only - never from geometry or digitisation direction, which
drifts inconsistently in maintained datasets (the same numbers-first rule as
the Frontenac Parity-QA check):

* endpoints both present, same parity → ``E``/``O``
* endpoints of differing parity (range spans both) → ``B``
* both endpoints zero → ``Z`` (no addresses on that side)
* either endpoint missing/unparseable → NULL (undetermined; the preview and
  validation phase flag these instead of guessing)

Reversed ranges (From > To) derive from the same endpoint pair; catching
them belongs to validation, not derivation. Zero endpoints inside an
otherwise present range are treated as the number zero - sentinel ranges
like ``0``-``0`` are the ``Z`` case above.
"""

from __future__ import annotations

from typing import Any

from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.nodes._sql import quote_ident
from nineshift.engine.nodes._transform import TransformNode
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError

__all__ = ["DeriveParity"]

_RANGE_PARAMS = ("left_from", "left_to", "right_from", "right_to")


class DeriveParity(TransformNode):
    type_id = "ng911.derive_parity"
    display_name = "Derive Parity (NG911)"
    category = "ng911"
    description = (
        "Add Parity_L / Parity_R (O/E/B/Z) derived from the four road "
        "address-range values (left/right from/to). Numbers only - geometry "
        "is never consulted. A side with no usable range stays blank."
    )

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        def field_prop(description: str) -> dict[str, Any]:
            return {"type": "string", "x-widget": "field", "description": description}

        return {
            "type": "object",
            "properties": {
                "left_from": field_prop("Left FROM address number (range start)."),
                "left_to": field_prop("Left TO address number (range end)."),
                "right_from": field_prop("Right FROM address number (range start)."),
                "right_to": field_prop("Right TO address number (range end)."),
                "parity_left_name": {
                    "type": "string",
                    "default": "Parity_L",
                    "description": "Name for the derived left-parity column.",
                },
                "parity_right_name": {
                    "type": "string",
                    "default": "Parity_R",
                    "description": "Name for the derived right-parity column.",
                },
            },
            "required": list(_RANGE_PARAMS),
            "additionalProperties": False,
        }

    # -- param readers ----------------------------------------------------
    def _range_field(self, key: str) -> str:
        raw = self.params.get(key)
        if raw is None or not str(raw).strip():
            raise SchemaError(
                f"{self.display_name} needs a '{key}'",
                field=key,
                hint="Name the address-range column for this side.",
            )
        return str(raw)

    def _output_name(self, key: str, default: str) -> str:
        raw = self.params.get(key)
        if raw is None:
            return default
        value = str(raw).strip()
        if not value:
            raise SchemaError(
                f"The '{key}' column name cannot be blank",
                field=key,
                hint=f"Give the column a name, or leave it blank for {default}.",
            )
        return value

    def _real(self, schema: Schema, key: str) -> str:
        requested = self._range_field(key)
        found = schema.get_field(requested)
        if found is None:
            from nineshift.engine.expr import suggest_field

            suggestion = suggest_field(requested, schema.field_names())
            hint = (
                f"Did you mean {suggestion.upper()}?"
                if suggestion is not None
                else "Available fields: " + ", ".join(schema.field_names())
            )
            raise SchemaError(
                f"Column {requested!r} is not in the incoming table",
                field=key,
                hint=hint,
            )
        if found.type is FieldType.GEOMETRY:
            raise SchemaError(
                "Address ranges cannot come from the geometry column",
                field=key,
                hint="Pick numeric address-range columns (e.g. FROM/TO).",
            )
        return found.name

    # -- schema -----------------------------------------------------------
    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)
        for key in _RANGE_PARAMS:
            self._real(in_schema, key)
        left_name = self._output_name("parity_left_name", "Parity_L")
        right_name = self._output_name("parity_right_name", "Parity_R")
        for name in (left_name, right_name):
            if in_schema.has_field(name):
                raise SchemaError(
                    f"Column {name!r} already exists",
                    field="parity_left_name" if name == left_name else "parity_right_name",
                    hint="Pick another name, or drop that column first.",
                )
        if left_name.lower() == right_name.lower():
            raise SchemaError(
                "Left and right parity columns need different names",
                field="parity_right_name",
                hint="Give the right-parity column its own name (e.g. Parity_R).",
            )
        out_fields = (
            *in_schema.fields,
            FieldDef(left_name, FieldType.VARCHAR, nullable=True, width=1),
            FieldDef(right_name, FieldType.VARCHAR, nullable=True, width=1),
        )
        out_schema = Schema(
            fields=out_fields,
            geometry_field=in_schema.geometry_field,
            crs=in_schema.crs,
            row_count=in_schema.row_count,
            provenance={**in_schema.provenance, "source": self.type_id},
        )
        return {"out": out_schema}

    # -- execution --------------------------------------------------------
    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        src = inputs["in"]
        out_schema = self.infer_schema({"in": src.schema})["out"]
        lf = self._real(src.schema, "left_from")
        lt = self._real(src.schema, "left_to")
        rf = self._real(src.schema, "right_from")
        rt = self._real(src.schema, "right_to")
        left_name = self._output_name("parity_left_name", "Parity_L")
        right_name = self._output_name("parity_right_name", "Parity_R")
        left_expr = _parity_sql(quote_ident(lf), quote_ident(lt))
        right_expr = _parity_sql(quote_ident(rf), quote_ident(rt))
        with registered({"in": src}) as aliases:
            rel = src.sql(
                f"SELECT *, {left_expr} AS {quote_ident(left_name)}, "
                f"{right_expr} AS {quote_ident(right_name)} FROM {aliases['in']}"
            )
        return {"out": self._table(src, rel, schema=out_schema)}


def _int_sql(column_sql: str) -> str:
    """Lenient integer read: text ranges ('8099', ' 12 ') parse, junk -> NULL."""
    return f"TRY_CAST(NULLIF(trim(CAST({column_sql} AS VARCHAR)), '') AS BIGINT)"


def _parity_sql(from_sql: str, to_sql: str) -> str:
    a = _int_sql(from_sql)
    b = _int_sql(to_sql)
    return (
        f"CASE WHEN {a} IS NULL OR {b} IS NULL THEN NULL "
        f"WHEN {a} = 0 AND {b} = 0 THEN 'Z' "
        f"WHEN ({a} % 2) <> ({b} % 2) THEN 'B' "
        f"WHEN ({a} % 2) = 0 THEN 'E' ELSE 'O' END"
    )
