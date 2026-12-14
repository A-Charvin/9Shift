"""``ng911.build_layer`` - project source fields into a full NENA layer.

This is the transformation heart of the wizard: the user (or a saved
per-place profile) declares, per NENA target field, where its values come
from. The output always carries the layer's **complete Canadian field
list** in schema order - unmapped optional fields ship present-but-empty,
exactly as carriers require. Schema-required fields must be mapped (or
given a constant), otherwise inference refuses: without them the delivery
cannot succeed.

Row operations (v1):

``copy``
    One source field, cast to the target type. For domain targets,
    known spellings convert automatically to the canonical domain value
    (``ST``/``Street``/upper-case variants -> ``Street``, ``S.`` ->
    ``South``); an optional ``value_map`` overrides any conversion.
    Values matching nothing (no explicit map, no automatic conversion)
    follow the row's ``on_unmatched`` policy (coded domains only):
    ``passthrough`` (default - ship as-is so preview/validation flag
    them), ``null`` (blank them; NENA §3.4 sanctioned fallback), or
    ``other`` (the domain's ``Other``/``Unknown`` escape value, where
    one exists - RoadClass, Placement; most domains have none and the
    policy is refused there). A ``value_map`` entry of JSON ``null``
    blanks that exact source value.
``concat``
    Several source fields joined with ``separator`` (default space),
    blank parts skipped - the split-field case (body + type + directional).
``constant``
    One literal for every row (``Country=CA``, agency IDs, dates…).

Geometry from the source passes through untouched (first column); it is
never a mapping target. Parsing full-text addresses and deriving parity
stay separate upstream nodes (``ng911.parse_address``,
``ng911.derive_parity``); this node composes their outputs.
"""

from __future__ import annotations

from typing import Any

from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.ng911_schema_data import DOMAINS, LAYER_FIELDS, ca_fields
from nineshift.engine.nodes._sql import quote_ident, sql_lit
from nineshift.engine.nodes._transform import TransformNode
from nineshift.engine.nodes.ng911_parse_address import _DIRECTIONALS, _SUFFIXES
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError

__all__ = ["BuildNg911Layer"]

_OPS = ("copy", "concat", "constant")

_TYPE_MAP: dict[str, FieldType] = {
    "TEXT": FieldType.VARCHAR,
    "DATETIME": FieldType.TIMESTAMP,
    "INTEGER": FieldType.INTEGER,
    "REAL": FieldType.DOUBLE,
    "BOOLEAN": FieldType.BOOLEAN,
}


class _Mapping:
    """One parsed mapping row."""

    __slots__ = (
        "target", "op", "sources", "separator", "constant", "value_map",
        "on_unmatched", "fallback", "expression",
    )

    def __init__(
        self,
        target: str,
        op: str,
        sources: list[str],
        separator: str,
        constant: Any,
        value_map: dict[str, Any],
        on_unmatched: str = "passthrough",
        fallback: str = "",
        expression: str = "",
    ) -> None:
        self.target = target
        self.op = op
        self.sources = sources
        self.separator = separator
        self.constant = constant
        self.value_map = value_map
        self.on_unmatched = on_unmatched
        self.fallback = fallback
        self.expression = expression


class BuildNg911Layer(TransformNode):
    type_id = "ng911.build_layer"
    display_name = "Build NENA Layer (NG911)"
    category = "ng911"
    description = (
        "Project your fields into a complete NENA v3 layer: every Canadian "
        "field is present in order, mapped, constant, or blank. Required "
        "fields must be mapped. Use copy (with optional value conversion), "
        "concat for split fields, or a constant per row."
    )

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "layer": {
                    "type": "string",
                    "enum": sorted(LAYER_FIELDS),
                    "description": "Target NENA layer (e.g. "
                    "SiteStructureAddressPoint, RoadCenterLine).",
                },
                "mappings": {
                    "type": "array",
                    "x-widget": "rows",
                    "description": "One row per NENA target field to fill. "
                    "Fields with no row ship blank (required fields refuse).",
                    "items": {
                        "type": "object",
                        "properties": {
                            "target": {
                                "type": "string",
                                "description": "NENA field name to fill.",
                            },
                            "op": {
                                "type": "string",
                                "enum": list(_OPS),
                                "default": "copy",
                                "description": "copy one field, concat several, "
                                "or constant for every row.",
                            },
                            "sources": {
                                "type": "array",
                                "items": {"type": "string", "x-widget": "field"},
                                "description": "Source column(s) for copy/concat.",
                            },
                            "separator": {
                                "type": "string",
                                "default": " ",
                                "description": "Joiner for concat (default space).",
                            },
                            "constant": {
                                "description": "Literal value for every row "
                                "(op=constant). Pulled from domain lists in profiles.",
                            },
                            "value_map": {
                                "type": "object",
                                "description": "Exact source-value conversions "
                                "to domain values, e.g. {\"S.\": \"South\"}. "
                                "Unlisted values follow on_unmatched. A null "
                                "value blanks that exact source value.",
                            },
                            "on_unmatched": {
                                "type": "string",
                                "enum": ["passthrough", "null", "other"],
                                "default": "passthrough",
                                "description": "Coded-domain values matching "
                                "no conversion: keep as-is (passthrough), "
                                "blank (null), or the domain's Other/Unknown "
                                "escape (other; refused where none exists).",
                            },
                            "fallback": {
                                "type": "string",
                                "description": "Optional second source field "
                                "used when the first is blank (for example "
                                "NAME_FULL when the body name has gaps).",
                            },
                            "expression": {
                                "type": "string",
                                "description": "DuckDB SQL expression for a "
                                "constant mapping (advanced): source fields "
                                "can be referenced by name, e.g. CASE WHEN "
                                "MUNICIPALITY = 'X' THEN 'Y' ELSE NULL END. "
                                "Takes precedence over constant.",
                            },
                        },
                        "required": ["target"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["layer", "mappings"],
            "additionalProperties": False,
        }

    # -- param readers ----------------------------------------------------
    def _layer(self) -> str:
        raw = self.params.get("layer")
        layer = "" if raw is None else str(raw).strip()
        if layer not in LAYER_FIELDS:
            raise SchemaError(
                f"Unknown NENA layer {layer!r}",
                field="layer",
                hint="Pick one of: " + ", ".join(sorted(LAYER_FIELDS)) + ".",
            )
        return layer

    def _mappings(self) -> tuple[_Mapping, ...]:
        raw = self.params.get("mappings")
        if not isinstance(raw, list):
            raise SchemaError(
                f"{self.display_name} needs a 'mappings' table",
                field="mappings",
                hint="Add at least one row mapping a NENA field to your data.",
            )
        out: list[_Mapping] = []
        for index, item in enumerate(raw):
            if not isinstance(item, dict):
                raise SchemaError(
                    f"Mapping row {index + 1} is not a table row",
                    field="mappings",
                    hint="Each row needs 'target' and its operation.",
                )
            target = str(item.get("target") or "").strip()
            if not target:
                raise SchemaError(
                    f"Mapping row {index + 1} names no target field",
                    field="target",
                    hint="Name the NENA field this row fills.",
                )
            op = str(item.get("op") or "copy").strip()
            if op not in _OPS:
                raise SchemaError(
                    f"Mapping row {index + 1} uses unknown operation {op!r}",
                    field="op",
                    hint=f"Use one of: {', '.join(_OPS)}.",
                )
            raw_sources = item.get("sources") or []
            sources = [str(s) for s in raw_sources] if isinstance(raw_sources, list) else []
            raw_map = item.get("value_map") or {}
            value_map = (
                {str(k): v for k, v in raw_map.items()} if isinstance(raw_map, dict) else {}
            )
            if isinstance(raw_map, dict) and any(
                isinstance(v, (dict, list)) for v in raw_map.values()
            ):
                raise SchemaError(
                    f"Mapping row {index + 1} value_map values must be single values",
                    field="value_map",
                    hint="Map each source value to one domain value.",
                )
            on_unmatched = str(item.get("on_unmatched") or "passthrough").strip()
            if on_unmatched not in ("passthrough", "null", "other"):
                raise SchemaError(
                    f"Mapping row {index + 1} uses unknown on_unmatched "
                    f"{on_unmatched!r}",
                    field="on_unmatched",
                    hint="Use passthrough, null, or other.",
                )
            out.append(
                _Mapping(
                    target=target,
                    op=op,
                    sources=sources,
                    separator=str(item.get("separator") or " "),
                    constant=item.get("constant"),
                    value_map=value_map,
                    on_unmatched=on_unmatched,
                    fallback=str(item.get("fallback") or "").strip(),
                    expression=str(item.get("expression") or "").strip(),
                )
            )
        return tuple(out)

    # -- schema -----------------------------------------------------------
    def _skeleton(self, layer: str) -> tuple[tuple[str, FieldType, int, bool, str], ...]:
        """(name, logical type, width, required, domain) per CA field."""
        rows: list[tuple[str, FieldType, int, bool, str]] = []
        for name, ftype, length, required, domain, _rule in ca_fields(layer):
            rows.append((name, _TYPE_MAP.get(ftype.upper(), FieldType.VARCHAR),
                         length, required, domain))
        return tuple(rows)

    def _check_mappings(
        self, in_schema: Schema, layer: str
    ) -> dict[str, _Mapping]:
        skeleton = self._skeleton(layer)
        known = {name.lower(): name for name, *_ in skeleton}
        by_target: dict[str, _Mapping] = {}
        for row in self._mappings():
            canonical = known.get(row.target.lower())
            if canonical is None:
                raise SchemaError(
                    f"{row.target!r} is not a field of {layer} (Canadian profile)",
                    field="target",
                    hint="Available fields: " + ", ".join(n for n, *_ in skeleton),
                )
            if row.op in ("copy", "concat") and not any(
                s.strip() for s in row.sources
            ):
                # Untouched placeholder row (e.g. wizard-seeded required field
                # with no source picked yet): counts as unmapped, so a
                # required target fails with the clear missing-field error
                # below instead of a copy-arity error, and an optional one
                # ships present-but-empty from the skeleton.
                continue
            if canonical.lower() in by_target:
                raise SchemaError(
                    f"{canonical!r} is mapped more than once",
                    field="target",
                    hint="Give each NENA field exactly one mapping row.",
                )
            by_target[canonical.lower()] = _Mapping(
                canonical, row.op, row.sources, row.separator, row.constant,
                row.value_map, row.on_unmatched, row.fallback, row.expression,
            )
            if row.on_unmatched == "other":
                domain = next(
                    (d for n, _t, _w, _r, d in skeleton if n == canonical), ""
                )
                if _escape_value(domain) is None:
                    raise SchemaError(
                        f"{canonical!r} has no Other/Unknown value in its "
                        f"domain ({domain or 'none'}), so on_unmatched='other' "
                        "cannot apply",
                        field="on_unmatched",
                        hint="Use 'null' to blank unmatched values, or "
                        "'passthrough' to keep them for review.",
                    )
            if row.op == "copy" and len(row.sources) != 1:
                raise SchemaError(
                    f"Mapping for {canonical!r} uses 'copy' with "
                    f"{len(row.sources)} source(s)",
                    field="sources",
                    hint="Copy takes exactly one source; use concat for several.",
                )
            if row.op == "concat" and not row.sources:
                raise SchemaError(
                    f"Mapping for {canonical!r} uses 'concat' with no sources",
                    field="sources",
                    hint="Name the source columns to join.",
                )
            if row.fallback:
                if row.op != "copy":
                    raise SchemaError(
                        f"Mapping for {canonical!r} sets a fallback but is not "
                        "a copy",
                        field="fallback",
                        hint="Fallbacks apply to copy mappings (the fallback is "
                        "used when the copied field is blank).",
                    )
                fb = in_schema.get_field(row.fallback)
                if fb is None:
                    raise SchemaError(
                        f"Fallback column {row.fallback!r} for {canonical!r} is "
                        "not in the incoming table",
                        field="fallback",
                        hint="Available fields: " + ", ".join(in_schema.field_names()),
                    )
                if fb.type is FieldType.GEOMETRY:
                    raise SchemaError(
                        f"Fallback column {row.fallback!r} for {canonical!r} is "
                        "the geometry column",
                        field="fallback",
                        hint="Fallbacks are attribute columns only.",
                    )
            if row.expression:
                if row.op != "constant":
                    raise SchemaError(
                        f"Mapping for {canonical!r} sets an expression but is not "
                        "Set a value",
                        field="expression",
                        hint="Expressions replace the constant value - choose "
                        "Set a value first.",
                    )
                from nineshift.engine.expr import validate_expression

                # Unknown field names / syntax errors become clear hints here,
                # before a run starts.
                validate_expression(row.expression, in_schema)
            for source in row.sources:
                found = in_schema.get_field(source)
                if found is None:
                    from nineshift.engine.expr import suggest_field

                    suggestion = suggest_field(source, in_schema.field_names())
                    hint = (
                        f"Did you mean {suggestion.upper()}?"
                        if suggestion is not None
                        else "Available fields: " + ", ".join(in_schema.field_names())
                    )
                    raise SchemaError(
                        f"Source column {source!r} for {canonical!r} is not in the "
                        "incoming table",
                        field="sources",
                        hint=hint,
                    )
                if found.type is FieldType.GEOMETRY:
                    raise SchemaError(
                        f"Source column {source!r} for {canonical!r} is the geometry column",
                        field="sources",
                        hint="Geometry passes through automatically; map attributes only.",
                    )
        missing = [
            name
            for name, _t, _w, required, _d in skeleton
            if required and name.lower() not in by_target
        ]
        if missing:
            raise SchemaError(
                "Required NENA fields have no mapping: " + ", ".join(missing),
                field="mappings",
                hint="Map each required field (or give it a constant) - without "
                "them the delivery cannot succeed.",
            )
        return by_target

    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)
        layer = self._layer()
        by_target = self._check_mappings(in_schema, layer)
        _ = by_target  # mapping validity is the check; shapes come from skeleton
        fields: list[FieldDef] = []
        geom = in_schema.geometry_field
        if geom is not None:
            geom_def = in_schema.get_field(geom)
            assert geom_def is not None  # schema guarantees it
            fields.append(geom_def)
        for name, logical, width, required, _domain in self._skeleton(layer):
            field = FieldDef(
                name,
                logical,
                nullable=not required,
                width=width if (logical is FieldType.VARCHAR and width > 0) else None,
            )
            fields.append(field)
        out_schema = Schema(
            fields=tuple(fields),
            geometry_field=geom,
            crs=in_schema.crs,
            row_count=in_schema.row_count,
            provenance={**in_schema.provenance, "source": self.type_id},
        )
        return {"out": out_schema}

    # -- execution --------------------------------------------------------
    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        src = inputs["in"]
        out_schema = self.infer_schema({"in": src.schema})["out"]
        layer = self._layer()
        by_target = self._check_mappings(src.schema, layer)
        engine = src.engine

        projections: list[str] = []
        geom = src.schema.geometry_field
        if geom is not None:
            projections.append(quote_ident(geom))
        for name, logical, _width, _required, domain in self._skeleton(layer):
            row = by_target.get(name.lower())
            duck_type = logical.value
            if row is None:
                expr = f"CAST(NULL AS {duck_type})"
            elif row.op == "constant":
                if row.expression:
                    source = f"({row.expression})"
                    expr = (
                        engine.cast_to(source, duck_type)
                        if duck_type == "VARCHAR"
                        else f"TRY_CAST({source} AS {duck_type})"
                    )
                else:
                    expr = _constant_sql(engine, row.constant, duck_type)
            elif row.op == "concat":
                parts = []
                for s in row.sources:
                    found = src.schema.get_field(s)
                    assert found is not None  # _check_mappings already checked
                    col = quote_ident(found.name)
                    # '<Null>' is a literal sentinel some Esri services ship
                    # in text fields (seen Kingston + Lennox & Addington).
                    parts.append(
                        f"CASE WHEN upper(trim(CAST({col} AS VARCHAR))) = '<NULL>' "
                        f"THEN NULL ELSE NULLIF(trim(CAST({col} AS VARCHAR)), '') END"
                    )
                joined = f"concat_ws({sql_lit(row.separator)}, {', '.join(parts)})"
                all_null = " AND ".join(f"{p} IS NULL" for p in parts)
                joined_case = f"CASE WHEN {all_null} THEN NULL ELSE {joined} END"
                expr = (
                    engine.cast_to(joined_case, duck_type)
                    if duck_type == "VARCHAR"
                    else f"TRY_CAST({joined_case} AS {duck_type})"
                )
            else:  # copy
                found0 = src.schema.get_field(row.sources[0])
                assert found0 is not None  # _check_mappings already checked
                base = quote_ident(found0.name)
                if row.fallback:
                    # Blank in the primary field -> use the fallback (for
                    # example NAME_FULL when STREET_BODY_NAME is empty).
                    fb = src.schema.get_field(row.fallback)
                    assert fb is not None  # _check_mappings already checked
                    base = (
                        f"COALESCE(NULLIF(trim(CAST({base} AS VARCHAR)), ''), "
                        f"{quote_ident(fb.name)})"
                    )
                auto = auto_conversions(domain)
                # Blank spellings (incl. blank-as-space sentinels) ship NULL,
                # never a typed cast of '' - and junk that cannot cast to a
                # numeric/date target (embedded suffixes "236A", fractions
                # "123 1/2") becomes NULL via TRY_CAST so preview/validation
                # flag it instead of the whole run dying in the cast.
                text = f"trim(CAST({base} AS VARCHAR))"
                # An empty-string value_map entry means "pass through" (the
                # wizard editor stores blanks for untouched distinct values).
                explicit_map = {
                    k: v for k, v in row.value_map.items() if str(v).strip() != ""
                }
                if explicit_map or auto:
                    explicit = {k.upper(): v for k, v in explicit_map.items()}
                    whens = [
                        f"WHEN {text} = {sql_lit(key)} THEN "
                        f"{_constant_sql(engine, value, duck_type)}"
                        for key, value in explicit_map.items()
                    ]
                    whens += [
                        f"WHEN upper(rtrim({text}, '.')) = {sql_lit(key)} THEN "
                        f"{_constant_sql(engine, canonical, duck_type)}"
                        for key, canonical in auto.items()
                        if key not in explicit
                    ]
                    whens.append(
                        f"WHEN upper({text}) = '<NULL>' THEN CAST(NULL AS {duck_type})"
                    )
                    whens.append(f"WHEN {text} = '' THEN CAST(NULL AS {duck_type})")
                    else_expr = (
                        engine.cast_to(text, duck_type)
                        if duck_type == "VARCHAR"
                        else f"TRY_CAST({base} AS {duck_type})"
                    )
                    else_expr = _policy_else(
                        engine, row, domain, duck_type, else_expr
                    )
                    expr = f"CASE {' '.join(whens)} ELSE {else_expr} END"
                elif duck_type == "VARCHAR":
                    cast_expr = _policy_else(
                        engine, row, domain, duck_type,
                        engine.cast_to(text, duck_type),
                    )
                    expr = (
                        f"CASE WHEN {text} = '' OR upper({text}) = '<NULL>' "
                        f"THEN CAST(NULL AS {duck_type}) ELSE {cast_expr} END"
                    )
                else:
                    cast_expr = _policy_else(
                        engine, row, domain, duck_type,
                        f"TRY_CAST({base} AS {duck_type})",
                    )
                    expr = (
                        f"CASE WHEN {text} = '' OR upper({text}) = '<NULL>' "
                        f"THEN CAST(NULL AS {duck_type}) ELSE {cast_expr} END"
                    )
            projections.append(f"{expr} AS {quote_ident(name)}")

        with registered({"in": src}) as aliases:
            rel = src.sql(
                f"SELECT {', '.join(projections)} FROM {aliases['in']}"
            )
        return {"out": self._table(src, rel, schema=out_schema)}


def _escape_value(domain: str) -> str | None:
    """The domain's Other/Unknown escape member, if it defines one."""
    values = DOMAINS.get(domain) or ()
    for candidate in ("Other", "Unknown", "other", "unknown"):
        if candidate in values:
            return candidate
    return None


def _policy_else(
    engine: Any, row: _Mapping, domain: str, duck_type: str, passthrough: str
) -> str:
    """ELSE expression for unmatched coded-domain values (copy op only)."""
    values = DOMAINS.get(domain) or ()
    coded = bool(values) and not (
        len(values) == 1 and values[0].startswith("RANGE:")
    )
    if not coded or row.on_unmatched == "passthrough":
        return passthrough
    if row.on_unmatched == "null":
        return f"CAST(NULL AS {duck_type})"
    escape = _escape_value(domain)
    if escape is None:  # _check_mappings refuses 'other' here at infer time
        return passthrough
    return _constant_sql(engine, escape, duck_type)


# Admin-level-1 full names -> codes (CA provinces/territories + US states).
_ADMIN1_NAMES: dict[str, str] = {
    "ALBERTA": "AB", "BRITISH COLUMBIA": "BC", "MANITOBA": "MB",
    "NEW BRUNSWICK": "NB", "NEWFOUNDLAND AND LABRADOR": "NL",
    "NEWFOUNDLAND": "NL", "NOVA SCOTIA": "NS", "NORTHWEST TERRITORIES": "NT",
    "NUNAVUT": "NU", "ONTARIO": "ON", "PRINCE EDWARD ISLAND": "PE",
    "QUEBEC": "QC", "QUÉBEC": "QC", "SASKATCHEWAN": "SK", "YUKON": "YT",
    "ALABAMA": "AL", "ALASKA": "AK", "AMERICAN SAMOA": "AS", "ARIZONA": "AZ",
    "ARKANSAS": "AR", "CALIFORNIA": "CA", "COLORADO": "CO", "CONNECTICUT": "CT",
    "DELAWARE": "DE", "DISTRICT OF COLUMBIA": "DC", "FLORIDA": "FL",
    "GEORGIA": "GA", "GUAM": "GU", "HAWAII": "HI", "IDAHO": "ID",
    "ILLINOIS": "IL", "INDIANA": "IN", "IOWA": "IA", "KANSAS": "KS",
    "KENTUCKY": "KY", "LOUISIANA": "LA", "MAINE": "ME", "MARYLAND": "MD",
    "MASSACHUSETTS": "MA", "MICHIGAN": "MI", "MINNESOTA": "MN",
    "MISSISSIPPI": "MS", "MISSOURI": "MO", "MONTANA": "MT", "NEBRASKA": "NE",
    "NEVADA": "NV", "NEW HAMPSHIRE": "NH", "NEW JERSEY": "NJ",
    "NEW MEXICO": "NM", "NEW YORK": "NY", "NORTH CAROLINA": "NC",
    "NORTH DAKOTA": "ND", "NORTHERN MARIANA ISLANDS": "MP", "OHIO": "OH",
    "OKLAHOMA": "OK", "OREGON": "OR", "PENNSYLVANIA": "PA",
    "PUERTO RICO": "PR", "RHODE ISLAND": "RI", "SOUTH CAROLINA": "SC",
    "SOUTH DAKOTA": "SD", "TENNESSEE": "TN", "TEXAS": "TX", "UTAH": "UT",
    "VERMONT": "VT", "VIRGINIA": "VA", "WASHINGTON": "WA",
    "WEST VIRGINIA": "WV", "WISCONSIN": "WI", "WYOMING": "WY",
}


def auto_conversions(domain: str) -> dict[str, str]:
    """Upper-cased source spellings -> canonical domain value (deterministic).

    Table-driven (suffix/directional spellings) so the CASE stays bounded,
    plus exhaustive case variants for small domains. Explicit user
    ``value_map`` entries always win over these.
    """
    # Legacy (MSAG) fields MUST carry the MSAG casing exactly (§3.5/§5) -
    # automatic case conversion would silently rewrite it. Explicit
    # user value_maps still apply.
    if domain == "LegacyStreetNameDirectional":
        return {}
    values = DOMAINS.get(domain) or ()
    if not values or (len(values) == 1 and values[0].startswith("RANGE:")):
        return {}
    allowed = set(values)
    out: dict[str, str] = {}
    for table in (_SUFFIXES, _DIRECTIONALS):
        for upper_key, canonical in table.items():
            if canonical in allowed:
                out[upper_key] = canonical
    if domain == "Parity":
        # Source parity fields spell the codes as words (Frontenac PARITY:
        # EVEN/ODD/NONE). EVEN/ODD/BOTH/MIXED are deterministic; NONE is a
        # no-information sentinel and deliberately not converted.
        for word, code in (("EVEN", "E"), ("ODD", "O"), ("BOTH", "B"), ("MIXED", "B")):
            if code in allowed:
                out.setdefault(word, code)
    if domain == "AdministrativeLevels1":
        # Province/state names -> codes ('Ontario' -> 'ON'). Deterministic
        # dictionary; only entries whose code is in the domain are added.
        for name, code in _ADMIN1_NAMES.items():
            if code in allowed:
                out.setdefault(name, code)
    # Case variants of every domain value (incl. the 389-value street-type
    # domain: 'MEWS' -> 'Mews'). Explicit value_maps still win.
    for value in values:
        out.setdefault(value.upper(), value)
    return out


def _constant_sql(engine: Any, value: Any, duck_type: str) -> str:
    if value is None:
        return f"CAST(NULL AS {duck_type})"
    if isinstance(value, bool):
        literal = "TRUE" if value else "FALSE"
    elif isinstance(value, (int, float)):
        literal = repr(value)
    else:
        literal = sql_lit(str(value))
    if duck_type == "VARCHAR":
        return str(engine.cast_to(literal, duck_type))
    # Junk literals for typed targets become NULL (flagged in preview)
    # instead of aborting the run inside the cast.
    return f"TRY_CAST({literal} AS {duck_type})"
