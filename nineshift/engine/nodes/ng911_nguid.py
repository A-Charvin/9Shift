"""``ng911.nguid`` - mint a NENA NG911 globally unique ID (NGUID).

The NGUID is the primary key of every NG911 GIS layer (NENA-STA-006.3-2026):
an ``urn:emergency:uid:gis:`` URN joining a layer indicator, the row's local
id, and the provisioning agency's fully-qualified domain name, e.g.
``urn:emergency:uid:gis:SSAP:101:ng911.example.gov``.

This node only *mints* the value. Whether the local id is unique, and whether
the indicator/agency match the authoritative provisioning record, is QC that
belongs to a later validation step - this node deliberately does not check it.
A NULL local id mints a NULL NGUID (SQL ``||`` propagates NULL), never a
half-formed URN.
"""

from __future__ import annotations

import re
from typing import Any

from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.nodes._sql import quote_ident, sql_lit
from nineshift.engine.nodes._transform import TransformNode
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError

__all__ = ["MintNguid"]

_INDICATOR = re.compile(r"^[A-Za-z0-9]+$")


class MintNguid(TransformNode):
    type_id = "ng911.nguid"
    display_name = "Mint NGUID (NG911)"
    category = "ng911"
    description = (
        "Add an NG911 NGUID column: "
        "'urn:emergency:uid:gis:' + layer indicator + your local ID column + "
        "your agency domain (e.g. urn:emergency:uid:gis:SSAP:101:example.gov). "
        "A blank local ID gives a blank NGUID."
    )

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "field": {
                    "type": "string",
                    "x-widget": "field",
                    "description": "Local ID column to build the NGUID from "
                    "(e.g. ADDRESS_ID). Its values become the middle part of the URN.",
                },
                "layer_indicator": {
                    "type": "string",
                    "description": "Short layer tag for the URN, letters/digits "
                    "only (e.g. SSAP, RCL, PSAP). You choose it with your data "
                    "provider.",
                },
                "agency_id": {
                    "type": "string",
                    "description": "Your agency's fully-qualified domain name "
                    "(must contain a dot, e.g. ng911.example.gov). It ends the URN.",
                },
                "name": {
                    "type": "string",
                    "default": "NGUID",
                    "description": "Name for the new NGUID column. Default: NGUID.",
                },
            },
            "required": ["field", "layer_indicator", "agency_id"],
            "additionalProperties": False,
        }

    # -- param readers ----------------------------------------------------
    def _field_param(self) -> str:
        name = self.params.get("field")
        if name is None or not str(name).strip():
            raise SchemaError(
                f"{self.display_name} needs a 'field'",
                field="field",
                hint="Name the local ID column to build the NGUID from.",
            )
        return str(name)

    def _indicator(self) -> str:
        raw = self.params.get("layer_indicator")
        value = "" if raw is None else str(raw).strip()
        if not value:
            raise SchemaError(
                "Mint NGUID needs a 'layer_indicator'",
                field="layer_indicator",
                hint="Give the short layer tag, e.g. SSAP or RCL.",
            )
        if not _INDICATOR.fullmatch(value):
            raise SchemaError(
                f"Layer indicator {value!r} has characters other than letters/digits",
                field="layer_indicator",
                hint="Use letters and digits only, e.g. SSAP or RCL (no ':').",
            )
        return value

    def _agency(self) -> str:
        raw = self.params.get("agency_id")
        value = "" if raw is None else str(raw).strip()
        if not value:
            raise SchemaError(
                "Mint NGUID needs an 'agency_id'",
                field="agency_id",
                hint="Give your agency domain, e.g. ng911.example.gov.",
            )
        if "." not in value:
            raise SchemaError(
                f"Agency ID {value!r} does not look like a domain name",
                field="agency_id",
                hint="Use the fully-qualified domain, e.g. ng911.example.gov.",
            )
        return value

    def _output_name(self) -> str:
        raw = self.params.get("name")
        if raw is None:
            return "NGUID"
        value = str(raw).strip()
        if not value:
            raise SchemaError(
                "The NGUID column name cannot be blank",
                field="name",
                hint="Give the new column a name, e.g. NGUID, or leave it blank "
                "to use the default.",
            )
        return value

    # -- schema -----------------------------------------------------------
    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)
        # Validate the text params here so the inspector flags them live.
        self._indicator()
        self._agency()
        name = self._output_name()

        requested = self._field_param()
        source = in_schema.get_field(requested)
        if source is None:
            from nineshift.engine.expr import suggest_field

            suggestion = suggest_field(requested, in_schema.field_names())
            hint = (
                f"Did you mean {suggestion.upper()}?"
                if suggestion is not None
                else "Available fields: " + ", ".join(in_schema.field_names())
            )
            raise SchemaError(
                f"Column {requested!r} is not in the incoming table",
                field="field",
                hint=hint,
            )
        if source.type is FieldType.GEOMETRY:
            raise SchemaError(
                "Cannot mint an NGUID from the geometry column",
                field="field",
                hint="Pick your local ID attribute column (e.g. ADDRESS_ID).",
            )
        if in_schema.has_field(name):
            raise SchemaError(
                f"Column {name!r} already exists",
                field="name",
                hint="Pick another name, or drop that column first.",
            )

        out_fields = (*in_schema.fields, FieldDef(name, FieldType.VARCHAR, nullable=True))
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
        found = src.schema.get_field(self._field_param())
        assert found is not None  # infer_schema already checked
        indicator = self._indicator()
        agency = self._agency()
        name = self._output_name()

        prefix = sql_lit(f"urn:emergency:uid:gis:{indicator}:")
        # Trim the local id: " 123 " would mint a URN with spaces, and a
        # blank-as-space id must mint NULL (caught as required-empty later),
        # never a half-formed "...: :agency" URN. Integral doubles from
        # numeric ID columns (Kingston ADDRESS_ID reads as 26905.0) lose
        # the ".0" - but genuine text ids like "00123" keep their zeros,
        # so only the decimal-integral spelling is rewritten.
        raw_id = f"trim(CAST({quote_ident(found.name)} AS VARCHAR))"
        local_id = (
            f"CASE WHEN regexp_matches({raw_id}, '^-?\\d+\\.0+$') "
            f"THEN CAST(TRY_CAST({raw_id} AS BIGINT) AS VARCHAR) "
            f"ELSE {raw_id} END"
        )
        expr = (
            f"CASE WHEN {local_id} = '' THEN NULL "
            f"ELSE {prefix} || {local_id} "
            f"|| {sql_lit(':')} || {sql_lit(agency)} END"
        )
        with registered({"in": src}) as aliases:
            rel = src.sql(f"SELECT *, {expr} AS {quote_ident(name)} FROM {aliases['in']}")
        return {"out": self._table(src, rel, schema=out_schema)}
