"""NG911 dataset validation - post-transform QC with carrier severities.

Deliberately *not* a transform node: validation runs on finished output
(built FGDB/GPKG layers), never inside the conversion chain, so transformed
data is checked exactly as a carrier would receive it. Severities mirror
the Bell / TELUS tables:

* Critical - upload-blocking (required empty, wrong geometry type,
  NGUID not unique / malformed)
* Severe - bad features held back (duplicate civic address, address point
  outside its road range, reversed/negative ranges, domain violations)
* Warning - provisions but may impair function (parity mismatch, mixed or
  single-point ranges, width overflows)

Checks are intentionally the mechanical subset: schema-required presence,
column types and projection (NSGIC schema gate), geometry types, NGUID
identity, coded-domain membership, width limits, range sanity, connected
range continuity (RoadRanger rule), numbers-first parity derivation (the
Frontenac Parity-QA rule), boundary overlap/gaps/slivers, and a tiered
fishbone civic-in-range join (assembled/bare/stripped keys, WAO skipped,
per the Frontenac NG911 Data Auditor) when both SSAP and RCL layers are
supplied. Segmentation needs polygon layers (validate_segmentation);
point-side/admin-side/containment checks remain future work.
"""

from __future__ import annotations

import math
import re
from typing import Any

from nineshift.engine.ng911_schema_data import (
    DOMAINS,
    LAYER_GEOMETRY,
    LAYER_INDICATORS,
    ca_fields,
)
from nineshift.engine.nodes._sql import quote_ident, sql_lit

__all__ = [
    "validate_admin",
    "validate_containment",
    "validate_pair",
    "validate_point_side",
    "validate_relation",
    "validate_segmentation",
]

_SEVERITY_ORDER = {"Critical": 0, "Severe": 1, "Warning": 2}
#: NENA model type -> accepted OGR field type names (declared-schema checks).
_OGR_TYPE_ACCEPT: dict[str, tuple[str, ...]] = {
    "TEXT": ("String", "WideString"),
    "INTEGER": ("Integer", "Integer64"),
    "REAL": ("Real",),
    "DATETIME": ("DateTime", "Date"),
}
# Single and multi forms are both legitimate feature-class geometries
# (an FGDB Polyline class routinely holds multipart segments); "wrong
# geometry type" means the wrong family entirely (points in a line layer).
_GEOM_EXPECTED = {
    "POINT": {"POINT", "MULTIPOINT"},
    "POLYLINE": {"LINESTRING", "MULTILINESTRING"},
    "POLYGON": {"POLYGON", "MULTIPOLYGON"},
}
_NGUID_RE = re.compile(r"^urn:emergency:uid:gis:[A-Za-z0-9]+:.+:.+$")


def _scalar(con: Any, sql: str) -> Any:
    rows = con.sql(sql).fetchall()
    return rows[0][0] if rows else None


def _ogr_scalar(ds: Any, sql: str) -> Any:
    """First column of the first row of an OGR SQL query, or None."""
    result = ds.ExecuteSQL(sql)
    if result is None:
        return None
    try:
        feature = result.GetNextFeature()
        return feature.GetField(0) if feature is not None else None
    finally:
        ds.ReleaseResultSet(result)


def _check(
    name: str,
    severity: str,
    count: int,
    message: str,
    samples: list[str] | None = None,
    details: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    if count <= 0:
        return None
    result: dict[str, Any] = {
        "name": name,
        "severity": severity,
        "count": int(count),
        "message": message,
        "samples": samples or [],
    }
    # Internal predicate for the flagged-features export; validate_relation
    # strips it from the public report unless asked to keep it.
    where = getattr(samples, "where", "")
    if where:
        result["where"] = where
    if details is not None:
        result["details"] = details
    return result


def _missing_sql(col: str) -> str:
    return f"{col} IS NULL OR trim(CAST({col} AS VARCHAR)) = ''"


class _Samples(list[str]):
    """Sample NGUIDs plus the SQL predicate they were selected by.

    Keeping the predicate lets the flagged-features export pull every
    offending row, not just the ten shown in the report.
    """

    where: str = ""


def _nguid_samples(con: Any, alias: str, where: str, columns: set[str]) -> _Samples:
    out = _Samples()
    out.where = where
    if "nguid" not in columns:
        return out
    rows = con.sql(
        f"SELECT {quote_ident('NGUID')} FROM {alias} WHERE {where} LIMIT 10"
    ).fetchall()
    out.extend(str(r[0]) for r in rows if r[0] is not None)
    return out


def _geom_column(columns: list[str]) -> str | None:
    lower = {c.lower(): c for c in columns}
    for candidate in ("shape", "geom", "geometry"):
        if candidate in lower:
            return lower[candidate]
    return None


def _type_family(duck_type: str) -> str:
    """Bucket a DuckDB type string into a schema family (NSGIC schema gate)."""
    t = duck_type.upper()
    if "GEOMETRY" in t:
        return "GEOMETRY"
    if "INT" in t:
        return "INTEGER"
    if any(k in t for k in ("DOUBLE", "FLOAT", "REAL", "DECIMAL")):
        return "REAL"
    if "TIMESTAMP" in t or "DATE" in t:
        return "DATETIME"
    if any(k in t for k in ("VARCHAR", "TEXT", "CHAR", "STRING")):
        return "TEXT"
    if "BOOL" in t:
        return "BOOLEAN"
    return t


# Expected schema type -> acceptable actual families. DATETIME accepts TEXT
# (GeoPackages commonly store datetimes as ISO text - NENA §3 acknowledges
# this); REAL accepts INTEGER (whole-number reals are unambiguous).
_TYPE_ACCEPT: dict[str, tuple[str, ...]] = {
    "TEXT": ("TEXT",),
    "INTEGER": ("INTEGER",),
    "REAL": ("REAL", "INTEGER"),
    "DATETIME": ("DATETIME", "TEXT"),
    "BOOLEAN": ("BOOLEAN",),
}


def _wkt_parts(wkt: str) -> list[list[tuple[float, ...]]]:
    """Coordinate sequences per geometry part/ring from WKT text."""
    parts: list[list[tuple[float, ...]]] = []
    for group in re.findall(r"\(([^()]*)\)", wkt or ""):
        pts: list[tuple[float, ...]] = []
        for token in group.split(","):
            fields = token.split()
            if not fields:
                continue
            try:
                pts.append(tuple(float(v) for v in fields))
            except ValueError:
                continue
        if pts:
            parts.append(pts)
    return parts


def validate_relation(
    con: Any,
    alias: str,
    layer: str,
    schema_path: str | None = None,
    keep_predicates: bool = False,
) -> dict[str, Any]:
    """Validate one registered relation as `layer`; returns the report dict.

    ``schema_path`` (the file the relation came from) enables the declared
    schema checks - field types, text widths, domain assignment, nullability -
    which need the GDAL bindings because DuckDB's read cannot see metadata.
    ``keep_predicates`` keeps each check's internal SQL predicate in the
    report (the flagged-features export needs it; the UI does not).
    """
    if layer not in LAYER_GEOMETRY:
        raise ValueError(f"Unknown layer {layer!r}")
    described = con.sql(f"DESCRIBE {alias}").fetchall()
    col_types = {str(r[0]).lower(): str(r[1]) for r in described}
    col_names = [str(r[0]) for r in described]
    col_set = {c.lower() for c in col_names}
    real = {c.lower(): c for c in col_names}
    total = int(_scalar(con, f"SELECT count(*) FROM {alias}") or 0)
    fields = ca_fields(layer)
    checks: list[dict[str, Any]] = []

    def add(result: dict[str, Any] | None) -> None:
        if result is not None:
            checks.append(result)

    # --- Critical: required fields present ---------------------------------
    missing_fields = [f[0] for f in fields if f[0].lower() not in col_set]
    if missing_fields:
        add(_check(
            "missing-fields", "Critical", len(missing_fields),
            "Layer is missing required column(s): " + ", ".join(missing_fields),
            details={"fields": missing_fields},
        ))
    # --- Critical: column types match the schema (NSGIC schema gate) -------
    type_mismatch: dict[str, str] = {}
    for fname, ftype, _len, _req, _dom, _rule in fields:
        actual = col_types.get(fname.lower())
        if actual is None:
            continue
        accept = _TYPE_ACCEPT.get(ftype.upper(), (ftype.upper(),))
        if _type_family(actual) not in accept:
            type_mismatch[fname] = f"expected {ftype.upper()}, got {actual}"
    if type_mismatch:
        add(_check(
            "type-mismatch", "Critical", len(type_mismatch),
            "Column types do not match the NENA schema",
            details=type_mismatch,
        ))

    # --- Severe: projection must be WGS84 (NSGIC; carriers require it) -----
    geom_col_for_crs = _geom_column(col_names)
    if geom_col_for_crs is not None:
        epsg_match = re.search(
            r"EPSG:(\d+)", col_types.get(geom_col_for_crs.lower(), ""), re.IGNORECASE
        )
        if epsg_match and int(epsg_match.group(1)) not in (4326, 4979):
            add(_check(
                "projection", "Severe", total,
                f"Geometry is in EPSG:{epsg_match.group(1)}; carrier delivery "
                "must be WGS84 (EPSG:4326, or 4979 for 3D)",
            ))

    required = [f[0] for f in fields if f[3] and f[0].lower() in col_set]
    if required:
        any_missing = " OR ".join(
            _missing_sql(quote_ident(real[f.lower()])) for f in required
        )
        breakout: dict[str, int] = {}
        for f in required:
            col = quote_ident(real[f.lower()])
            breakout[f] = int(_scalar(
                con,
                f"SELECT count(*) FROM {alias} WHERE {_missing_sql(col)}",
            ) or 0)
        add(_check(
            "required-empty", "Critical",
            int(_scalar(con, f"SELECT count(*) FROM {alias} WHERE {any_missing}") or 0),
            "Required field values are empty on some rows",
            _nguid_samples(con, alias, any_missing, col_set),
            details=breakout,
        ))

    # --- Critical: NGUID identity -------------------------------------------
    if "nguid" in col_set:
        ng = quote_ident(real["nguid"])
        dup_sql = (
            f"SELECT count(*) FROM (SELECT 1 FROM {alias} "
            f"WHERE {ng} IS NOT NULL GROUP BY {ng} HAVING count(*) > 1)"
        )
        add(_check(
            "nguid-not-unique", "Critical",
            int(_scalar(con, dup_sql) or 0),
            "NGUID values appear on more than one feature",
            _nguid_samples(
                con, alias,
                f"{ng} IS NOT NULL AND {ng} IN (SELECT {ng} FROM {alias} "
                f"WHERE {ng} IS NOT NULL GROUP BY {ng} HAVING count(*) > 1)",
                col_set,
            ),
        ))
        # Full scan in SQL (no sample cap): the indicator must also be this
        # layer's registry indicator when one is known - a well-formed URN
        # with the wrong indicator is still the wrong identity.
        indicator = LAYER_INDICATORS.get(layer)
        if indicator:
            pattern = rf"^urn:emergency:uid:gis:{re.escape(indicator)}:.+:.+$"
        else:
            pattern = r"^urn:emergency:uid:gis:[A-Za-z0-9]+:.+:.+$"
        bad_distinct_sql = (
            f"SELECT count(*) FROM (SELECT DISTINCT {ng} AS v FROM {alias} "
            f"WHERE {ng} IS NOT NULL) WHERE NOT regexp_matches(v, {sql_lit(pattern)})"
        )
        bad_format = int(_scalar(con, bad_distinct_sql) or 0)
        bad_where = (
            f"{ng} IS NOT NULL AND NOT regexp_matches(CAST({ng} AS VARCHAR), "
            f"{sql_lit(pattern)})"
        )
        add(_check(
            "nguid-malformed", "Critical", bad_format,
            "NGUID does not match "
            "urn:emergency:uid:gis:<indicator>:<id>:<agency>",
            _nguid_samples(con, alias, bad_where, col_set),
        ))

    # --- Critical/Severe: geometry ------------------------------------------
    geom = _geom_column(col_names)
    expected_geom = _GEOM_EXPECTED.get(LAYER_GEOMETRY[layer].upper(), set())
    if geom is not None and expected_geom:
        gq = quote_ident(geom)
        types_sql = (
            f"SELECT DISTINCT ST_GeometryType({gq}) FROM {alias} "
            f"WHERE {gq} IS NOT NULL"
        )
        types = [
            str(r[0]) for r in con.sql(types_sql).fetchall() if r[0]
        ]
        wrong = [t for t in types if t.upper() not in expected_geom]
        if wrong:
            add(_check(
                "geometry-type", "Critical",
                int(_scalar(
                    con, f"SELECT count(*) FROM {alias} WHERE {gq} IS NOT NULL"
                ) or 0),
                f"Geometry type(s) {', '.join(wrong)} do not match layer "
                f"geometry {layer} ({'/'.join(sorted(expected_geom))})",
                _nguid_samples(con, alias, f"{gq} IS NOT NULL", col_set),
            ))
        add(_check(
            "geometry-null", "Severe",
            int(_scalar(con, f"SELECT count(*) FROM {alias} WHERE {gq} IS NULL") or 0),
            "Rows with NULL geometry",
            _nguid_samples(con, alias, f"{gq} IS NULL", col_set),
        ))

    # --- Severe: coded domains; Warning: widths ------------------------------
    for name, _type, length, _req, domain, _rule in fields:
        if name.lower() not in col_set:
            continue
        col = quote_ident(real[name.lower()])
        # Place_Type: the generated IANA location-type list is the US
        # CLDXF domain; CLDXF-CA sets Domain: None (§5.78 - the guide's
        # own examples are French CA values like "aéroport"). Enforcing
        # the US list would false-flag legitimate Canadian values.
        if name == "Place_Type" and domain == "PlaceType":
            values: tuple[str, ...] = ()
        elif domain and domain in DOMAINS:
            values = DOMAINS[domain]
            if len(values) == 1 and values[0].startswith("RANGE:"):
                # Numeric range domain (AddressNumber, SpeedLimit, Lat/Long):
                # carriers hold out-of-range values (invalid speed limit is
                # their named Severe case), so check bounds, not just lists.
                _tag, lo, hi = values[0].split(":")
                num = f"TRY_CAST(NULLIF(trim(CAST({col} AS VARCHAR)), '') AS DOUBLE)"
                bad_range = int(_scalar(
                    con,
                    f"SELECT count(*) FROM {alias} WHERE {num} IS NOT NULL "
                    f"AND ({num} < {float(lo)} OR {num} > {float(hi)})",
                ) or 0)
                add(_check(
                    f"domain:{name}", "Severe", bad_range,
                    f"{name} values outside the {lo}..{hi} range",
                    _nguid_samples(
                        con, alias,
                        f"{num} IS NOT NULL AND ({num} < {float(lo)} OR {num} > {float(hi)})",
                        col_set,
                    ),
                ))
            # Empty coded lists are locally assigned at onboarding (AgencyID,
            # AdministrativeLevels2/3, AdditionalCode) - nothing to check yet.
            elif values:
                allowed = ", ".join(sql_lit(v) for v in values)
                trimmed = f"trim(CAST({col} AS VARCHAR))"
                bad_sql = (
                    f"SELECT count(*) FROM {alias} WHERE {col} IS NOT NULL "
                    f"AND {trimmed} <> '' AND {trimmed} NOT IN ({allowed})"
                )
                bad = int(_scalar(con, bad_sql) or 0)
                if bad:
                    offending = [
                        str(r[0]) for r in con.sql(
                            f"SELECT DISTINCT {trimmed} FROM {alias} "
                            f"WHERE {col} IS NOT NULL AND {trimmed} <> '' "
                            f"AND {trimmed} NOT IN ({allowed}) LIMIT 10"
                        ).fetchall()
                    ]
                    add(_check(
                        f"domain:{name}", "Severe", bad,
                        f"{name} values outside the {domain} domain",
                        offending,
                    ))
        if length > 0:
            over_sql = (
                f"SELECT count(*) FROM {alias} "
                f"WHERE length(CAST({col} AS VARCHAR)) > {int(length)}"
            )
            over_where = f"length(CAST({col} AS VARCHAR)) > {int(length)}"
            add(_check(
                f"width:{name}", "Warning", int(_scalar(con, over_sql) or 0),
                f"{name} exceeds its {length}-character width",
                _nguid_samples(con, alias, over_where, col_set),
            ))

    # --- SSAP: duplicate civic address ---------------------------------------
    # NSGIC/autoitor definition: same attribution across the civic fields.
    # The key must include Unit and the full street components, or legit
    # distinct addresses (different units on one street address; Main St
    # vs Main Ave) false-flag as duplicates.
    if layer == "SiteStructureAddressPoint":
        wanted = (
            "AddNum_Pre", "Add_Number", "AddNum_Suf", "AddNum_Cmp",
            "St_PreMod", "St_PreDir", "St_PreTyp", "St_PreSep",
            "St_Name", "St_PosTyp", "St_PosDir", "St_PosMod",
            "LSt_PreDir", "LSt_Name", "LSt_Typ", "LSt_PosDir",
            "Country", "A1", "A2", "A3", "A4", "A5", "AddCode",
            "Post_Code", "Post_Comm", "PostCodeEx", "ESN", "MSAGComm",
            "Place_Type", "Placement", "Site", "SubSite", "Structure",
            "Floor", "Unit", "UnitValue", "Room", "Seat",
        )
        key_parts = [p for p in wanted if p.lower() in col_set]
        if len(key_parts) >= 4:
            key_sql = ", ".join(quote_ident(real[p.lower()]) for p in key_parts)
            dup_sql = (
                f"SELECT count(*) FROM (SELECT 1 FROM {alias} "
                f"GROUP BY {key_sql} HAVING count(*) > 1)"
            )
            add(_check(
                "duplicate-address", "Severe",
                int(_scalar(con, dup_sql) or 0),
                "Duplicate civic addresses (identical civic attribution; "
                "units/types differ = distinct addresses)",
            ))

    # --- RCL: ranges and parity ----------------------------------------------
    if layer == "RoadCenterLine":
        for result in _rcl_range_checks(con, alias, real, col_set):
            add(result)
        for result in _rcl_parity_checks(con, alias, real, col_set):
            add(result)
        for result in _rcl_continuity_checks(con, alias, real, col_set):
            add(result)
        for result in _rcl_network_checks(con, alias, real, col_set):
            add(result)

    # --- NSGIC hygiene: blank strings, postal format, short/dup geometry ----
    # True NULLs, not blanks (NSGIC best practice): whitespace-only TEXT
    # values on finished files (our builder nulls these; other producers
    # ship them).
    text_present = [
        f[0] for f in fields
        if f[1].upper() == "TEXT" and f[0].lower() in col_set
    ]
    if text_present:
        any_blank_str = " OR ".join(
            f"({quote_ident(real[f.lower()])} IS NOT NULL AND "
            f"trim(CAST({quote_ident(real[f.lower()])} AS VARCHAR)) = '')"
            for f in text_present
        )
        add(_check(
            "blank-strings", "Warning",
            int(_scalar(con, f"SELECT count(*) FROM {alias} WHERE {any_blank_str}") or 0),
            "Rows with whitespace-only strings where true NULLs belong",
            _nguid_samples(con, alias, any_blank_str, col_set),
        ))

    # Canadian postal code format (only where populated; blank is the
    # authority's choice, malformed is a defect).
    _ca_postal = r"^[A-Za-z]\d[A-Za-z][ -]?\d[A-Za-z]\d$"

    def _postal_check(col_name: str, country_name: str | None) -> None:
        if col_name.lower() not in col_set:
            return
        pcol = quote_ident(real[col_name.lower()])
        cond = "TRUE"
        if country_name is not None and country_name.lower() in col_set:
            ccol = quote_ident(real[country_name.lower()])
            cond = f"upper(trim(CAST({ccol} AS VARCHAR))) = 'CA'"
        bad_postal = (
            f"{pcol} IS NOT NULL AND trim(CAST({pcol} AS VARCHAR)) <> '' "
            f"AND ({cond}) AND NOT regexp_matches("
            f"trim(CAST({pcol} AS VARCHAR)), {sql_lit(_ca_postal)})"
        )
        add(_check(
            f"postal-format:{col_name}", "Warning",
            int(_scalar(con, f"SELECT count(*) FROM {alias} WHERE {bad_postal}") or 0),
            f"{col_name} values that are not Canadian postal codes",
            _nguid_samples(con, alias, bad_postal, col_set),
        ))

    if layer == "SiteStructureAddressPoint":
        _postal_check("Post_Code", "Country")
    if layer == "RoadCenterLine":
        _postal_check("PostCode_L", "Country_L")
        _postal_check("PostCode_R", "Country_R")

    geom_family = LAYER_GEOMETRY[layer].upper()
    if geom is not None and geom_family == "POLYLINE":
        gq_line = quote_ident(geom)
        len_expr = f"ST_Length({gq_line})"
        add(_check(
            "short-feature", "Warning",
            int(_scalar(
                con,
                f"SELECT count(*) FROM {alias} WHERE {gq_line} IS NOT NULL "
                f"AND {len_expr} > 0 AND {len_expr} < 9e-5",
            ) or 0),
            "Road segments shorter than ~10 m (possible slivers/duplicates)",
            _nguid_samples(
                con, alias,
                f"{gq_line} IS NOT NULL AND {len_expr} > 0 AND {len_expr} < 9e-5",
                col_set,
            ),
        ))
    if layer == "RoadCenterLine" and geom is not None:
        gq_rcl = quote_ident(geom)
        dup_geom_where = (
            f"{gq_rcl} IS NOT NULL AND ST_AsText({gq_rcl}) IN ("
            f"SELECT ST_AsText({gq_rcl}) FROM {alias} "
            f"GROUP BY ST_AsText({gq_rcl}) HAVING count(*) > 1)"
        )
        add(_check(
            "duplicate-geometry", "Warning",
            int(_scalar(con, f"SELECT count(*) FROM {alias} WHERE {dup_geom_where}") or 0),
            "Road features with byte-identical geometry to another feature",
            _nguid_samples(con, alias, dup_geom_where, col_set),
        ))
        add(_check(
            "self-intersection", "Warning",
            int(_scalar(
                con,
                f"SELECT count(*) FROM {alias} WHERE {gq_rcl} IS NOT NULL "
                f"AND NOT ST_IsSimple({gq_rcl})",
            ) or 0),
            "Road features that intersect themselves",
            _nguid_samples(
                con, alias,
                f"{gq_rcl} IS NOT NULL AND NOT ST_IsSimple({gq_rcl})",
                col_set,
            ),
        ))
        # Duplicate consecutive vertices (python WKT pass - no vertex-dump
        # function in this DuckDB build).
        ng_sel = (
            quote_ident(real["nguid"]) if "nguid" in col_set else "''"
        )
        dup_vert = 0
        dup_vert_samples: list[str] = []
        for ng_val, wkt in con.sql(
            f"SELECT {ng_sel}, ST_AsText({gq_rcl}) FROM {alias} "
            f"WHERE {gq_rcl} IS NOT NULL"
        ).fetchall():
            hit = False
            for part in _wkt_parts(str(wkt or "")):
                if any(a == b for a, b in zip(part, part[1:], strict=False)):
                    hit = True
                    break
            if hit:
                dup_vert += 1
                if len(dup_vert_samples) < 10 and ng_val:
                    dup_vert_samples.append(str(ng_val))
        add(_check(
            "duplicate-vertex", "Warning", dup_vert,
            "Road features with consecutive duplicate vertices",
            dup_vert_samples,
        ))

    # --- NSGIC boundary hygiene: slivers + enclosed gaps ----------------------
    if geom_family == "POLYGON" and geom is not None:
        gq_poly = quote_ident(geom)
        sliver_cond = (
            "a > 0 AND p > 0 AND ((a < 8.1e-10 AND 2*a/p < 9e-6) "
            "OR (2*a/p < 9e-6 AND p/(2*sqrt(pi()*a)) > 5))"
        )
        # NB: ST_Length(polygon) is 0 in this DuckDB build - perimeter is
        # ST_Perimeter (their width/shape maths uses polygon length).
        add(_check(
            "sliver", "Warning",
            int(_scalar(
                con,
                f"SELECT count(*) FROM (SELECT ST_Area({gq_poly}) AS a, "
                f"ST_Perimeter({gq_poly}) AS p FROM {alias} "
                f"WHERE {gq_poly} IS NOT NULL) WHERE {sliver_cond}",
            ) or 0),
            "Sliver polygons (tiny and/or narrow needle-shaped boundaries)",
            _nguid_samples(
                con, alias,
                f"{gq_poly} IS NOT NULL AND ST_Area({gq_poly}) > 0 AND "
                f"ST_Perimeter({gq_poly}) > 0 AND "
                f"((ST_Area({gq_poly}) < 8.1e-10 AND "
                f"2*ST_Area({gq_poly})/ST_Perimeter({gq_poly}) < 9e-6) OR "
                f"(2*ST_Area({gq_poly})/ST_Perimeter({gq_poly}) < 9e-6 AND "
                f"ST_Perimeter({gq_poly})/(2*sqrt(pi()*ST_Area({gq_poly}))) > 5))",
                col_set,
            ),
        ))
        # Enclosed gaps: interior rings of the dissolved layer (their
        # dissolve-and-inspect-holes method), beyond ~1 m².
        gap_row = con.sql(
            f"WITH u AS (SELECT ST_Union_Agg({gq_poly}) AS x FROM {alias} "
            f"WHERE {gq_poly} IS NOT NULL), "
            f"parts AS (SELECT (ST_Dump(u.x))[i].geom AS part FROM u, "
            f"range(1, len(ST_Dump(u.x)) + 1) AS t(i)) "
            f"SELECT coalesce(sum(ST_NumInteriorRings(part)), 0), "
            f"coalesce(sum(ST_Area(ST_GeomFromText('POLYGON (' || "
            f"substr(ST_AsText(ST_ExteriorRing(part)), 12) || ')')) "
            f"- ST_Area(part)), 0) "
            f"FROM parts"
        ).fetchall()
        holes = int(gap_row[0][0]) if gap_row else 0
        hole_area = float(gap_row[0][1]) if gap_row else 0.0
        if holes > 0 and hole_area > 1e-10:
            add(_check(
                "boundary-gaps", "Severe", holes,
                "Enclosed gaps inside the dissolved boundary coverage "
                f"(total hole area {hole_area:.3e} sq degrees)",
                [f"{hole_area:.3e}"],
            ))

    # --- Carrier additions: civic minimum, AddCode, ServiceURI ----------------
    # Bell / TELUS civic minimum: Country + applicable admin levels + AddCode +
    # (thoroughfare+number | thoroughfare+distance marker | unique site |
    # unique structure | unique location marker). Schema-required checks
    # above cannot express that composite, so it lands here at Severe.
    if layer == "SiteStructureAddressPoint":
        def _present(col_name: str) -> str:
            if col_name.lower() not in col_set:
                return "FALSE"
            col = quote_ident(real[col_name.lower()])
            return f"({col} IS NOT NULL AND trim(CAST({col} AS VARCHAR)) <> '')"

        thoroughfare = (
            f"({_present('St_Name')} AND "
            f"({_present('Add_Number')} OR {_present('DistMarker')}))"
        )
        civic_ok = (
            f"({thoroughfare} OR {_present('Site')} "
            f"OR {_present('Structure')} OR {_present('LocMarker')})"
        )
        add(_check(
            "civic-minimum", "Severe",
            int(_scalar(con, f"SELECT count(*) FROM {alias} WHERE NOT {civic_ok}") or 0),
            "Civic locations below the carrier minimum (needs thoroughfare + "
            "number/marker, or a unique Site/Structure/Location Marker)",
            _nguid_samples(con, alias, f"NOT {civic_ok}", col_set),
        ))
        if "addcode" in col_set:
            col = quote_ident(real["addcode"])
            add(_check(
                "addcode-blank", "Warning",
                int(_scalar(con, f"SELECT count(*) FROM {alias} WHERE {_missing_sql(col)}") or 0),
                "AddCode blank (CLDXF-CA disambiguation code; carriers expect "
                "it populated where admin + street may not be unique)",
                _nguid_samples(con, alias, _missing_sql(col), col_set),
            ))
    if layer == "RoadCenterLine":
        for side_col in ("AddCode_L", "AddCode_R"):
            if side_col.lower() in col_set:
                col = quote_ident(real[side_col.lower()])
                blank_sql = _missing_sql(col)
                add(_check(
                    f"addcode-blank:{side_col}", "Warning",
                    int(_scalar(
                        con, f"SELECT count(*) FROM {alias} WHERE {blank_sql}"
                    ) or 0),
                    f"{side_col} blank (CLDXF-CA disambiguation code)",
                    _nguid_samples(con, alias, blank_sql, col_set),
                ))
    # --- Severe: polygon boundaries must not overlap (carriers' table) -----
    # Same-layer overlaps misroute calls (the ECRF picks a boundary by
    # location). Shared edges (intersection area 0) are fine; overlaps with
    # area beyond a ~10 cm² sliver at WGS84 degrees are flagged.
    if LAYER_GEOMETRY[layer].upper() == "POLYGON" and geom is not None and "nguid" in col_set:
        gq = quote_ident(geom)
        ng_a = quote_ident(real["nguid"])
        overlap_exists = (
            f"EXISTS (SELECT 1 FROM {alias} b WHERE "
            f"CAST(b.{ng_a} AS VARCHAR) <> CAST(a.{ng_a} AS VARCHAR) AND "
            f"ST_Area(ST_Intersection(a.{gq}, b.{gq})) > 1e-12)"
        )
        add(_check(
            "boundary-overlap", "Severe",
            int(_scalar(
                con, f"SELECT count(*) FROM {alias} a WHERE {overlap_exists}"
            ) or 0),
            "Boundary polygons that overlap another polygon in the same layer",
            _nguid_samples(con, f"{alias} a", overlap_exists, col_set),
        ))

    # URI-subtype fields (§5 P/U subtypes): AVcard_URI and AddDataURI must at
    # least look like URIs; a bare hostname provisions broken contact data.
    for uri_field, pattern in (
        ("AVcard_URI", r"^https?://[^/\s]+"),
        ("AddDataURI", r"^(https?|sips?):"),
    ):
        if uri_field.lower() in col_set:
            ucol = quote_ident(real[uri_field.lower()])
            bad_uri_sub = (
                f"{ucol} IS NOT NULL AND trim(CAST({ucol} AS VARCHAR)) <> '' AND "
                f"NOT regexp_matches(trim(CAST({ucol} AS VARCHAR)), {sql_lit(pattern)})"
            )
            add(_check(
                f"uri-format:{uri_field}", "Warning",
                int(_scalar(con, f"SELECT count(*) FROM {alias} WHERE {bad_uri_sub}") or 0),
                f"{uri_field} values that are not URIs",
                [str(r[0]) for r in con.sql(
                    f"SELECT DISTINCT trim(CAST({ucol} AS VARCHAR)) FROM {alias} "
                    f"WHERE {bad_uri_sub} LIMIT 10"
                ).fetchall()],
            ))

    # ServiceURI is routing-critical: a malformed URI provisions "valid but
    # incorrect" and can misroute calls (TELUS's named failure mode).
    if "serviceuri" in col_set:
        col = quote_ident(real["serviceuri"])
        bad_uri = (
            f"{col} IS NOT NULL AND trim(CAST({col} AS VARCHAR)) <> '' AND "
            f"NOT regexp_matches(trim(CAST({col} AS VARCHAR)), '^sips?:[^@\\s]+@[^@\\s]+')"
        )
        add(_check(
            "service-uri-format", "Warning",
            int(_scalar(con, f"SELECT count(*) FROM {alias} WHERE {bad_uri}") or 0),
            "ServiceURI values that are not sip:/sips: URIs",
            [str(r[0]) for r in con.sql(
                f"SELECT DISTINCT trim(CAST({col} AS VARCHAR)) FROM {alias} "
                f"WHERE {bad_uri} LIMIT 10"
            ).fetchall()],
        ))

    # --- Declared schema metadata (needs GDAL; DuckDB reads content only) ----
    if schema_path is not None:
        for result in _schema_metadata_checks(schema_path, layer):
            add(result)

    if not keep_predicates:
        for check in checks:
            check.pop("where", None)
    checks.sort(
        key=lambda c: (_SEVERITY_ORDER.get(c["severity"], 9), -c["count"], c["name"])
    )
    summary = {
        "Critical": sum(1 for c in checks if c["severity"] == "Critical"),
        "Severe": sum(1 for c in checks if c["severity"] == "Severe"),
        "Warning": sum(1 for c in checks if c["severity"] == "Warning"),
    }
    return {"layer": layer, "rows": total, "checks": checks, "summary": summary}


def _schema_metadata_checks(path: str, layer: str) -> list[dict[str, Any]]:
    """Declared-schema checks on a written FGDB/GPKG (GDAL metadata).

    Mirrors a carrier's schema gate: field types, text widths, coded/range
    domain assignment and nullability. Content-level checks live in
    validate_relation; this one reads what the file *declares*.
    """
    try:
        from osgeo import ogr
    except ImportError:
        return [{
            "name": "schema-metadata",
            "severity": "Warning",
            "count": 0,
            "message": "GDAL bindings unavailable - field types, widths, domains "
            "and nullability were not checked",
            "samples": [],
        }]
    ds = ogr.Open(str(path))
    if ds is None:
        return [{
            "name": "schema-open",
            "severity": "Critical",
            "count": 1,
            "message": f"Could not open {path} with GDAL for schema checks",
            "samples": [],
        }]
    try:
        layer_obj = ds.GetLayerByName(layer)
        if layer_obj is None:
            return [{
                "name": "schema-layer",
                "severity": "Critical",
                "count": 1,
                "message": f"{path} has no layer named {layer}",
                "samples": [
                    ds.GetLayerByIndex(i).GetName() for i in range(ds.GetLayerCount())
                ],
            }]
        defn = layer_obj.GetLayerDefn()
        type_bad: dict[str, str] = {}
        width_narrow: dict[str, str] = {}
        width_wide: dict[str, str] = {}
        domain_bad: dict[str, str] = {}
        nullable_bad: dict[str, str] = {}
        for name, ftype, length, required, domain, _rule in ca_fields(layer):
            index = defn.GetFieldIndex(name)
            if index < 0:
                continue  # presence is checked (Critical) by validate_relation
            field = defn.GetFieldDefn(index)
            accepted = _OGR_TYPE_ACCEPT.get(ftype.upper(), (ftype.upper(),))
            if field.GetTypeName() not in accepted:
                type_bad[name] = f"expected {ftype}, got {field.GetTypeName()}"
            if ftype.upper() == "TEXT" and length > 0:
                if field.GetWidth() < length:
                    width_narrow[name] = f"width {field.GetWidth()}, expected {length}"
                elif field.GetWidth() > length:
                    width_wide[name] = f"width {field.GetWidth()}, expected {length}"
            # Place_Type: CLDXF-CA sets Domain: None (see validate_relation).
            # Locally assigned domains (A2/A3, AddCode, postal...) have no
            # fixed list; when the field is entirely NULL there is nothing to
            # enumerate and no domain can be attached - skip it.
            if domain and domain in DOMAINS and not (
                name == "Place_Type" and domain == "PlaceType"
            ):
                has_fixed = bool(DOMAINS[domain])
                if not has_fixed:
                    has_values = _ogr_scalar(
                        ds, f'SELECT COUNT(*) FROM "{layer}" WHERE "{name}" IS NOT NULL'
                    )
                    if not has_values:
                        continue
                if field.GetDomainName() != domain:
                    domain_bad[name] = (
                        f"expected domain {domain}, got {field.GetDomainName() or 'none'}"
                    )
            if required and field.IsNullable():
                nullable_bad[name] = "required field allows NULL"

        checks: list[dict[str, Any]] = []

        def add(result: dict[str, Any] | None) -> None:
            if result is not None:
                checks.append(result)

        add(_check(
            "schema-type", "Critical", len(type_bad),
            "Field types do not match the NENA v3 model", details=type_bad,
        ))
        add(_check(
            "schema-width", "Critical", len(width_narrow),
            "Text fields narrower than the NENA v3 model", details=width_narrow,
        ))
        add(_check(
            "schema-width-wider", "Warning", len(width_wide),
            "Text fields wider than the NENA v3 model", details=width_wide,
        ))
        add(_check(
            "schema-domain", "Severe", len(domain_bad),
            "Fields missing their NENA coded domain", details=domain_bad,
        ))
        add(_check(
            "schema-nullable", "Severe", len(nullable_bad),
            "Required fields that allow NULL values", details=nullable_bad,
        ))
        return checks
    finally:
        ds = None


def _int_expr(real: dict[str, str], name: str) -> str:
    col = quote_ident(real[name.lower()])
    return f"TRY_CAST(NULLIF(trim(CAST({col} AS VARCHAR)), '') AS BIGINT)"


def _rcl_single(
    con: Any,
    alias: str,
    where: str,
    name: str,
    severity: str,
    message: str,
    col_set: set[str],
) -> dict[str, Any] | None:
    return _check(
        name, severity,
        int(_scalar(con, f"SELECT count(*) FROM {alias} WHERE {where}") or 0),
        message,
        _nguid_samples(con, alias, where, col_set),
    )


def _rcl_range_checks(
    con: Any, alias: str, real: dict[str, str], col_set: set[str]
) -> list[dict[str, Any] | None]:
    out: list[dict[str, Any] | None] = []
    sides = (("FromAddr_L", "ToAddr_L"), ("FromAddr_R", "ToAddr_R"))
    for frm, to in sides:
        if frm.lower() not in col_set or to.lower() not in col_set:
            continue
        a, b = _int_expr(real, frm), _int_expr(real, to)
        # From > To is NOT a carrier Severe: carriers list only negative
        # ranges. Segments digitised against the numbering direction
        # (common: Kawartha/Ottawa) legitimately carry From > To.
        out.append(_rcl_single(
            con, alias, f"{a} > {b}", f"range-reversed:{frm}", "Warning",
            f"{frm} is greater than {to} (segment digitised against the "
            "numbering direction; confirm local convention)", col_set,
        ))
        out.append(_rcl_single(
            con, alias, f"({a} < 0 OR {b} < 0)", f"range-negative:{frm}",
            "Severe", f"Negative values in {frm}/{to}", col_set,
        ))
        out.append(_rcl_single(
            con, alias, f"{a} = {b} AND {a} <> 0", f"range-single:{frm}",
            "Warning", f"Single-number range in {frm}/{to}", col_set,
        ))
    return out


def _expected_parity(a: str, b: str) -> str:
    return (
        f"CASE WHEN {a} IS NULL OR {b} IS NULL THEN NULL "
        f"WHEN {a} = 0 AND {b} = 0 THEN 'Z' "
        f"WHEN ({a} % 2) <> ({b} % 2) THEN 'B' "
        f"WHEN ({a} % 2) = 0 THEN 'E' ELSE 'O' END"
    )


def _rcl_parity_checks(
    con: Any, alias: str, real: dict[str, str], col_set: set[str]
) -> list[dict[str, Any] | None]:
    out: list[dict[str, Any] | None] = []
    sides = (
        ("FromAddr_L", "ToAddr_L", "Parity_L"),
        ("FromAddr_R", "ToAddr_R", "Parity_R"),
    )
    for frm, to, par in sides:
        if frm.lower() not in col_set or to.lower() not in col_set or par.lower() not in col_set:
            continue
        expected = _expected_parity(_int_expr(real, frm), _int_expr(real, to))
        stored = quote_ident(real[par.lower()])
        where = (
            f"{expected} IS NOT NULL AND "
            f"({stored} IS NULL OR CAST({stored} AS VARCHAR) <> {expected})"
        )
        out.append(_rcl_single(
            con, alias, where, f"parity-mismatch:{par}", "Warning",
            f"{par} disagrees with parity derived from {frm}/{to}", col_set,
        ))
    if "parity_l" in col_set and "parity_r" in col_set:
        left = quote_ident(real["parity_l"])
        right = quote_ident(real["parity_r"])
        where = (
            f"CAST({left} AS VARCHAR) = CAST({right} AS VARCHAR) "
            f"AND CAST({left} AS VARCHAR) IN ('E', 'O')"
        )
        out.append(_rcl_single(
            con, alias, where, "parity-same-both-sides", "Warning",
            "Parity_L and Parity_R carry the same code (E/O)", col_set,
        ))
    return out


def _as_int(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    try:
        f = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return int(f) if f == int(f) else None


def _no_range(lo: int | None, hi: int | None) -> bool:
    """True when a side has no address range (0/None both ends = Parity Z)."""
    return (lo is None or lo == 0) and (hi is None or hi == 0)


def _rcl_continuity_checks(
    con: Any, alias: str, real: dict[str, str], col_set: set[str]
) -> list[dict[str, Any] | None]:
    """Connected-segment range continuity (RoadRanger/NSGIC): segments that
    share an endpoint (within ~2 m) and the same assembled street name are
    range-ordered end->start; the next From should sit one parity step past
    the previous To (diff 0..2). diff > 2 = gap, diff < 0 = overlap, per side.
    """
    needed = {"fromaddr_l", "toaddr_l", "fromaddr_r", "toaddr_r"}
    geom = _geom_column(list(real.values()))
    if geom is None or not needed <= col_set or "st_name" not in col_set:
        return []
    name_fields = [
        f for f in (
            "St_PreMod", "St_PreDir", "St_PreTyp", "St_PreSep",
            "St_Name", "St_PosTyp", "St_PosDir", "St_PosMod",
        ) if f.lower() in col_set
    ]
    ng_sel = quote_ident(real["nguid"]) if "nguid" in col_set else "''"
    cols_sql = ", ".join(
        [ng_sel]
        + [quote_ident(real[f.lower()]) for f in name_fields]
        + [
            quote_ident(real[k.lower()])
            for k in ("FromAddr_L", "ToAddr_L", "FromAddr_R", "ToAddr_R")
        ]
        + [f"ST_AsText({quote_ident(geom)})"]
    )
    rows = con.sql(f"SELECT {cols_sql} FROM {alias}").fetchall()
    seg_names: list[str] = []
    segments: list[dict[str, Any]] = []
    for row in rows:
        idx = 1
        parts: list[str] = []
        for _f in name_fields:
            v = row[idx]
            idx += 1
            if v is not None and str(v).strip():
                parts.append(str(v).strip().upper())
        full_name = " ".join(parts)
        ranges = [_as_int(row[idx + i]) for i in range(4)]
        wkt = str(row[idx + 4] or "")
        pts_parts = _wkt_parts(wkt)
        if not full_name or not pts_parts:
            continue
        start = pts_parts[0][0]
        end = pts_parts[-1][-1]
        segments.append(
            {
                "nguid": str(row[0]) if row[0] else "",
                "name": full_name,
                "start": (start[0], start[1]),
                "end": (end[0], end[1]),
                "ranges": ranges,  # FL, TL, FR, TR
            }
        )
        seg_names.append(full_name)
    if not segments:
        return []

    tol = 1.8e-5  # ~2 m in degrees (their 2.0 native-unit tolerance)
    cell = tol
    index: dict[tuple[int, int], list[tuple[int, str, float, float]]] = {}

    def _cell(x: float, y: float) -> tuple[int, int]:
        return (math.floor(x / cell), math.floor(y / cell))

    for i, seg in enumerate(segments):
        sx, sy = seg["start"]
        ex, ey = seg["end"]
        index.setdefault(_cell(sx, sy), []).append((i, "start", sx, sy))
        index.setdefault(_cell(ex, ey), []).append((i, "end", ex, ey))

    gap_segs: set[int] = set()
    overlap_segs: set[int] = set()
    checked: set[tuple[int, int, str]] = set()
    for i, seg in enumerate(segments):
        for which, (px, py) in (("start", seg["start"]), ("end", seg["end"])):
            cx, cy = _cell(px, py)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for j, other_which, ox, oy in index.get((cx + dx, cy + dy), []):
                        if j == i:
                            continue
                        other = segments[j]
                        if other["name"] != seg["name"]:
                            continue
                        if math.hypot(ox - px, oy - py) > tol:
                            continue
                        if which == "end" and other_which == "start":
                            end_seg, start_seg, end_i, start_i = seg, other, i, j
                        elif which == "start" and other_which == "end":
                            end_seg, start_seg, end_i, start_i = other, seg, j, i
                        else:
                            continue
                        for side, a_idx in (("L", 1), ("R", 3)):
                            pair = (end_i, start_i, side)
                            if pair in checked:
                                continue
                            checked.add(pair)
                            # Skip reversed-digitised segments on this side:
                            # the end->start diff arithmetic assumes From<=To
                            # (mixed-direction networks otherwise false-flag;
                            # Kingston/Kawartha digitisation varies).
                            end_from = end_seg["ranges"][0 if side == "L" else 2]
                            start_from = start_seg["ranges"][0 if side == "L" else 2]
                            end_to_raw = end_seg["ranges"][a_idx]
                            start_to_raw = start_seg["ranges"][1 if side == "L" else 3]
                            # 0-0 is the Parity "Z" sentinel: no address range
                            # on that side. A range-less connector (lane,
                            # trail, private shortcut) must not invent
                            # overlaps or gaps against its neighbours.
                            if _no_range(end_from, end_to_raw) or _no_range(
                                start_from, start_to_raw
                            ):
                                continue
                            # Reversed range storage (From > To) means the
                            # geometry direction disagrees with the numbering;
                            # comparing the two segments then says nothing.
                            if (
                                end_from is not None and end_to_raw is not None
                                and end_from > end_to_raw
                            ) or (
                                start_from is not None and start_to_raw is not None
                                and start_from > start_to_raw
                            ):
                                continue
                            # Direction-agnostic: compare each segment's whole
                            # range on this side. The shared node is an
                            # overlap only when the ranges actually intersect;
                            # reversed digitisation (2009-2049 meeting
                            # 2001-2007) is a numbering reset, not an overlap.
                            a_pair = [v for v in (end_from, end_to_raw) if v is not None]
                            b_pair = [v for v in (start_from, start_to_raw) if v is not None]
                            # A side with a single endpoint has no usable range.
                            if len(a_pair) < 2 or len(b_pair) < 2:
                                continue
                            a_lo, a_hi = min(a_pair), max(a_pair)
                            b_lo, b_hi = min(b_pair), max(b_pair)
                            if max(a_lo, b_lo) < min(a_hi, b_hi):
                                overlap_segs.add(end_i)
                            elif b_lo - a_hi > 2:
                                gap_segs.add(end_i)

    def _samples(idxs: set[int]) -> list[str]:
        return [segments[i]["nguid"] for i in sorted(idxs)[:10] if segments[i]["nguid"]]

    return [
        _check(
            "range-overlap-connected", "Severe", len(overlap_segs),
            "Connected same-street segments whose address ranges overlap "
            "at the shared node",
            _samples(overlap_segs),
        ),
        _check(
            "range-gap-connected", "Warning", len(gap_segs),
            "Connected same-street segments with an address-range jump "
            "(>1 parity step) at the shared node",
            _samples(gap_segs),
        ),
    ]


def _rcl_network_checks(
    con: Any, alias: str, real: dict[str, str], col_set: set[str]
) -> list[dict[str, Any] | None]:
    """Endpoint-network hygiene (auditor port): kickbacks/spikes (interior
    vertex reversing >=170°), floating features (no endpoint within ~2 m of
    any other feature), and unsnapped endpoints (endpoint within ~5 m of
    another feature but not on it - overshoot/undershoot). Python pass over
    WKT with a bbox grid index, mirroring the auditor's tolerances.
    """
    geom = _geom_column(list(real.values()))
    if geom is None:
        return []
    ng_sel = quote_ident(real["nguid"]) if "nguid" in col_set else "''"
    rows = con.sql(
        f"SELECT {ng_sel}, ST_AsText({quote_ident(geom)}) FROM {alias} "
        f"WHERE {quote_ident(geom)} IS NOT NULL"
    ).fetchall()
    if len(rows) > 500_000:
        return []  # python network pass is not the place for mega-layers

    kickback_hits: list[str] = []
    for ng_val, wkt in rows:
        parts = _wkt_parts(str(wkt or ""))
        nguid = str(ng_val) if ng_val else ""
        hit = False
        for part in parts:
            for i in range(1, len(part) - 1):
                ax, ay = part[i][0] - part[i - 1][0], part[i][1] - part[i - 1][1]
                bx, by = part[i + 1][0] - part[i][0], part[i + 1][1] - part[i][1]
                la = math.hypot(ax, ay)
                lb = math.hypot(bx, by)
                if la < 1e-12 or lb < 1e-12:
                    continue
                cosang = max(-1.0, min(1.0, (ax * bx + ay * by) / (la * lb)))
                if math.degrees(math.acos(cosang)) >= 170.0:
                    hit = True
                    break
            if hit:
                break
        if hit:
            kickback_hits.append(nguid)

    results = [
        _check(
            "kickback-spike", "Warning", len(kickback_hits),
            "Road features with a sharp reversal (spike/kickback) at an "
            "interior vertex",
            kickback_hits[:10],
        )
    ]
    # Floating / unsnapped endpoints via a SQL endpoint join (the python
    # bbox-grid version explodes on degree-scale spans; DuckDB evaluates
    # ST_DWithin joins in C++). Per-endpoint nearest-other distance:
    # <=~2 m connected, <=~5 m near-miss (overshoot/undershoot), else the
    # endpoint floats. Skipped on very large layers.
    if len(rows) > 200_000:
        return results
    gq = quote_ident(geom)
    ng_sql = quote_ident(real["nguid"]) if "nguid" in col_set else "''"
    net_rows = con.sql(
        f"WITH feats AS ("
        f"SELECT row_number() OVER () AS fid, CAST({ng_sql} AS VARCHAR) AS ng, "
        f"{gq} AS g FROM {alias} WHERE {gq} IS NOT NULL), "
        f"ends AS ("
        f"SELECT fid, ST_StartPoint((p).geom) AS pt FROM feats, "
        f"unnest(ST_Dump(g)) AS t(p) "
        f"UNION ALL "
        f"SELECT fid, ST_EndPoint((p).geom) FROM feats, "
        f"unnest(ST_Dump(g)) AS t(p)), "
        f"near AS ("
        f"SELECT e.fid AS fid, min(ST_Distance(e.pt, f.g)) AS d "
        f"FROM ends e JOIN feats f "
        f"ON f.fid <> e.fid AND ST_DWithin(f.g, e.pt, 4.5e-5) "
        f"GROUP BY e.fid) "
        f"SELECT f.ng, "
        f"coalesce(bool_or(n.d <= 1.8e-5), FALSE) AS connected, "
        f"coalesce(bool_or(n.d > 1e-9 AND n.d <= 4.5e-5), FALSE) AS near_miss "
        f"FROM feats f LEFT JOIN near n ON n.fid = f.fid GROUP BY f.fid, f.ng"
    ).fetchall()
    floating = [str(r[0]) for r in net_rows if not r[1] and r[0]]
    unsnapped = [str(r[0]) for r in net_rows if r[2] and r[0]]
    results.append(
        _check(
            "floating-line", "Warning", len(floating),
            "Road features with no endpoint connected (within ~2 m) to any "
            "other road feature",
            floating[:10],
        )
    )
    results.append(
        _check(
            "unsnapped-endpoint", "Warning", len(unsnapped),
            "Road features with an endpoint near (~5 m) but not on another "
            "feature (possible overshoot/undershoot)",
            unsnapped[:10],
        )
    )
    return results


def validate_segmentation(
    con: Any, rcl_alias: str, poly_alias: str, poly_key: str
) -> dict[str, Any]:
    """Segmentation check: RCL features must not span a boundary-attribute
    change. A segment is flagged when it runs (with length, not just a
    touching endpoint) through more than one distinct `poly_key` value of
    the polygon layer - the carrier Severe "road not segmented at polygon
    boundary". `poly_key` is e.g. ``A3`` on A3Polygon or ``ServiceURN``
    on a service layer."""
    rcl_cols = [str(r[0]) for r in con.sql(f"DESCRIBE {rcl_alias}").fetchall()]
    poly_cols = [str(r[0]) for r in con.sql(f"DESCRIBE {poly_alias}").fetchall()]
    r_real = {c.lower(): c for c in rcl_cols}
    p_real = {c.lower(): c for c in poly_cols}
    r_geom = _geom_column(rcl_cols)
    p_geom = _geom_column(poly_cols)
    if r_geom is None or p_geom is None or poly_key.lower() not in p_real:
        return {
            "check": "segmentation",
            "severity": "Warning",
            "count": 0,
            "message": f"Skipped: need RCL geometry, polygon geometry, and "
            f"key column {poly_key!r} on the polygon layer.",
            "samples": [],
        }
    rg = quote_ident(r_geom)
    pg = quote_ident(p_geom)
    key_col = quote_ident(p_real[poly_key.lower()])
    spanning = (
        f"(SELECT count(DISTINCT CAST(p.{key_col} AS VARCHAR)) FROM {poly_alias} p "
        f"WHERE ST_Length(ST_Intersection(r.{rg}, p.{pg})) > 1e-9) > 1"
    )
    where_q = f"r.{rg} IS NOT NULL AND {spanning}"
    count = int(
        _scalar(con, f"SELECT count(*) FROM {rcl_alias} r WHERE {where_q}") or 0
    )
    result = _check(
        "segmentation", "Severe", count,
        f"Road segments crossing multiple {poly_key} boundaries without "
        "being split at the boundary",
        _nguid_samples(con, f"{rcl_alias} r", where_q, set(r_real)),
    )
    return result or {
        "check": "segmentation",
        "severity": "Severe",
        "count": 0,
        "message": "Every road segment sits within a single "
        f"{poly_key} boundary (or touches it only at an endpoint).",
        "samples": [],
    }


_STREET_COMPONENTS = (
    "St_PreMod", "St_PreDir", "St_PreTyp", "St_PreSep",
    "St_Name", "St_PosTyp", "St_PosDir", "St_PosMod",
)
_STRIP_WORDS = (
    "NORTH|SOUTH|EAST|WEST|NORTHEAST|NORTHWEST|SOUTHEAST|SOUTHWEST|"
    "NORD|SUD|EST|OUEST|NORD-EST|NORD-OUEST|SUD-EST|SUD-OUEST|"
    "STREET|ROAD|AVENUE|BOULEVARD|DRIVE|LANE|COURT|PLACE|WAY|TERRACE|"
    "CIRCLE|TRAIL|HIGHWAY|ROUTE|RUE|CHEMIN"
)
# Water-access (WAO) indicators from the Frontenac auditor: SSAPs matching
# these are skipped by cross-layer checks, never flagged (islands/lakes
# have no road-range home). Substring match on the joined name fields.
_WAO_INDICATORS = ("WAO", "ISLAND WATER ACCESS", "WATER ACCESS", "ISLAND", "LAKE ACCESS")


def _norm_name_sql(expr: str) -> str:
    """Uppercase, unify apostrophe/dash variants, collapse whitespace."""
    x = expr
    for src, dst in (
        ("\u2019", "'"), ("\u2018", "'"), ("\u201c", '"'), ("\u201d", '"'),
        ("\u2013", "-"), ("\u2014", "-"),
    ):
        x = f"replace({x}, {sql_lit(src)}, {sql_lit(dst)})"
    return f"trim(regexp_replace(upper({x}), '\\s+', ' ', 'g'))"


def _street_key_sqls(
    prefix: str, real: dict[str, str]
) -> tuple[str, str, str]:
    """(assembled, bare, stripped) normalized street-name keys for an alias."""
    def normed(field: str) -> str:
        if field.lower() not in real:
            return "''"
        return _norm_name_sql(f"CAST({prefix}{quote_ident(real[field.lower()])} AS VARCHAR)")

    parts = ", ".join(f"NULLIF({normed(f)}, '')" for f in _STREET_COMPONENTS)
    assembled = f"coalesce(concat_ws(' ', {parts}), '')"
    bare = normed("St_Name")
    stripped = (
        f"regexp_replace(regexp_replace({assembled}, "
        f"'^(({_STRIP_WORDS})\\s+)+', ''), "
        f"'\\s+(({_STRIP_WORDS})\\s*)+$', '')"
    )
    return assembled, bare, stripped


def _wao_sql(prefix: str, real: dict[str, str], fields: tuple[str, ...]) -> str:
    parts = [
        f"{prefix}{quote_ident(real[f.lower()])}"
        for f in fields
        if f.lower() in real
    ]
    if not parts:
        return "FALSE"
    casts = ", ".join(f"CAST({p} AS VARCHAR)" for p in parts)
    combined = f"upper(CAST(concat_ws(' ', {casts}) AS VARCHAR))"
    return "(" + " OR ".join(f"{combined} LIKE '%{ind}%'" for ind in _WAO_INDICATORS) + ")"


_DIR_WORDS_PY = {
    "NORTH", "SOUTH", "EAST", "WEST", "NORTHEAST", "NORTHWEST",
    "SOUTHEAST", "SOUTHWEST", "NORD", "SUD", "EST", "OUEST",
    "NORD-EST", "NORD-OUEST", "SUD-EST", "SUD-OUEST",
}
_TYPE_WORDS_PY = {
    "STREET", "ROAD", "AVENUE", "BOULEVARD", "DRIVE", "LANE", "COURT",
    "PLACE", "WAY", "TERRACE", "CIRCLE", "TRAIL", "HIGHWAY", "ROUTE",
    "RUE", "CHEMIN",
}


def _clean_py(value: Any) -> str:
    if value is None:
        return ""
    s = str(value)
    for src, dst in (
        ("’", "'"), ("‘", "'"), ("“", '"'), ("”", '"'),
        ("-", "-"), ("-", "-"),
    ):
        s = s.replace(src, dst)
    return " ".join(s.upper().split())


def _strip_py(name: str) -> str:
    words = name.split()
    while words and words[0] in _DIR_WORDS_PY:
        words.pop(0)
    while words and words[-1] in _DIR_WORDS_PY:
        words.pop()
    while words and words[0] in _TYPE_WORDS_PY:
        words.pop(0)
    while words and words[-1] in _TYPE_WORDS_PY:
        words.pop()
    return " ".join(words) if words else name


def _assembled_py(values: dict[str, Any]) -> str:
    parts = [_clean_py(values.get(f.lower())) for f in _STREET_COMPONENTS]
    return " ".join(p for p in parts if p)


def _is_wao_py(values: dict[str, Any], fields: tuple[str, ...]) -> bool:
    combined = " ".join(_clean_py(values.get(f.lower())) for f in fields)
    return any(ind in combined for ind in _WAO_INDICATORS)


def _point_side(parts: list[list[tuple[float, ...]]], px: float, py: float) -> tuple[float, bool]:
    """(distance to polyline, is_right) via the closest sub-segment."""
    best_d2 = math.inf
    is_right = False
    for part in parts:
        for (ax, ay), (bx, by) in zip(part, part[1:], strict=False):
            dx, dy = bx - ax, by - ay
            seg_len2 = dx * dx + dy * dy
            if seg_len2 == 0:
                t = 0.0
            else:
                t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg_len2))
            cx, cy = ax + t * dx, ay + t * dy
            d2 = (px - cx) ** 2 + (py - cy) ** 2
            if d2 < best_d2:
                best_d2 = d2
                # Cross product of segment direction with (point - a):
                # positive = point left of digitisation direction.
                is_right = (dx * (py - ay) - dy * (px - ax)) < 0
    return math.sqrt(best_d2) if best_d2 < math.inf else math.inf, is_right


def validate_point_side(con: Any, ssap_alias: str, rcl_alias: str) -> dict[str, Any]:
    """Point-side/parity check (NSGIC): an SSAP should sit on the side of its
    nearest same-street segment whose address range (and parity) matches its
    number. Water-access rows/segments are skipped, never flagged."""
    ssap_cols = [str(r[0]) for r in con.sql(f"DESCRIBE {ssap_alias}").fetchall()]
    rcl_cols = [str(r[0]) for r in con.sql(f"DESCRIBE {rcl_alias}").fetchall()]
    s_real = {c.lower(): c for c in ssap_cols}
    r_real = {c.lower(): c for c in rcl_cols}
    s_geom = _geom_column(ssap_cols)
    r_geom = _geom_column(rcl_cols)
    needed_s = ("add_number", "st_name")
    needed_r = ("fromaddr_l", "toaddr_l", "fromaddr_r", "toaddr_r", "st_name")
    if (
        s_geom is None or r_geom is None
        or not all(c in s_real for c in needed_s)
        or not all(c in r_real for c in needed_r)
    ):
        return {
            "check": "point-side",
            "severity": "Warning",
            "count": 0,
            "message": "Skipped: SSAP/RCL columns or geometries needed for "
            "the point-side check are missing.",
            "samples": [],
        }

    def _fetch(
        alias: str, real: dict[str, str], geom: str, extra: tuple[str, ...]
    ) -> list[tuple[str, dict[str, Any], str]]:
        wanted = [f for f in _STREET_COMPONENTS if f.lower() in real]
        wanted += [f for f in extra if f.lower() in real and f not in wanted]
        ng = quote_ident(real["nguid"]) if "nguid" in real else "''"
        cols = [ng] + [quote_ident(real[f.lower()]) for f in wanted]
        cols.append(f"ST_AsText({quote_ident(geom)})")
        rows = con.sql(f"SELECT {', '.join(cols)} FROM {alias}").fetchall()
        out = []
        for row in rows:
            values = {f.lower(): row[1 + i] for i, f in enumerate(wanted)}
            out.append((str(row[0]) if row[0] else "", values, str(row[-1] or "")))
        return out

    ssap_rows = _fetch(
        ssap_alias, s_real, s_geom, ("Add_Number", "AddNum_Suf")
    )
    rcl_rows = _fetch(
        rcl_alias, r_real, r_geom,
        ("FromAddr_L", "ToAddr_L", "FromAddr_R", "ToAddr_R", "Parity_L", "Parity_R"),
    )

    segments: list[dict[str, Any]] = []
    full_idx: dict[str, list[int]] = {}
    bare_idx: dict[str, list[int]] = {}
    strip_idx: dict[str, list[int]] = {}
    for nguid, values, wkt in rcl_rows:
        parts = _wkt_parts(wkt)
        full = _assembled_py(values)
        if not parts or not full:
            continue
        seg: dict[str, Any] = {
            "nguid": nguid,
            "parts": parts,
            "full": full,
            "bare": _clean_py(values.get("st_name")),
            "strip": _strip_py(full),
            "from_l": _as_int(values.get("fromaddr_l")),
            "to_l": _as_int(values.get("toaddr_l")),
            "from_r": _as_int(values.get("fromaddr_r")),
            "to_r": _as_int(values.get("toaddr_r")),
            "parity_l": _clean_py(values.get("parity_l")),
            "parity_r": _clean_py(values.get("parity_r")),
            "postyp": _clean_py(values.get("st_postyp")),
        }
        idx = len(segments)
        segments.append(seg)
        full_idx.setdefault(seg["full"], []).append(idx)
        if seg["bare"]:
            bare_idx.setdefault(seg["bare"], []).append(idx)
        if seg["strip"] and seg["strip"] != seg["full"]:
            strip_idx.setdefault(seg["strip"], []).append(idx)

    def _contains(a: int | None, b: int | None, n: int) -> bool:
        return a is not None and b is not None and min(a, b) <= n <= max(a, b)

    flagged: list[str] = []
    for nguid, values, wkt in ssap_rows:
        add_num = _as_int(values.get("add_number"))
        if add_num is None:
            continue
        pts = _wkt_parts(wkt)
        if not pts or not pts[0]:
            continue
        full = _assembled_py(values)
        bare = _clean_py(values.get("st_name"))
        if not full and not bare:
            continue
        if _is_wao_py(values, ("St_Name", "St_PosTyp", "St_PreTyp", "AddNum_Suf")):
            continue
        candidates = (
            full_idx.get(full)
            or bare_idx.get(bare)
            or strip_idx.get(_strip_py(full))
            or []
        )
        if not candidates:
            continue
        px, py = pts[0][0][0], pts[0][0][1]
        nearest = min(
            candidates,
            key=lambda i: _point_side(segments[i]["parts"], px, py)[0],
        )
        seg = segments[nearest]
        if any(ind in seg["postyp"] for ind in _WAO_INDICATORS):
            continue
        _, is_right = _point_side(seg["parts"], px, py)
        if is_right:
            expected = (seg["from_r"], seg["to_r"])
            other = (seg["from_l"], seg["to_l"])
            parity = seg["parity_r"]
        else:
            expected = (seg["from_l"], seg["to_l"])
            other = (seg["from_r"], seg["to_r"])
            parity = seg["parity_l"]
        if not _contains(expected[0], expected[1], add_num) and _contains(
            other[0], other[1], add_num
        ):
            flagged.append(nguid)
        elif parity in ("O", "E") and add_num % 2 != (1 if parity == "O" else 0):
            flagged.append(nguid)

    result = _check(
        "point-side", "Warning", len(flagged),
        "Diagnostic: address points on the wrong side of their road "
        "segment for their number, or parity disagreeing with that "
        "side's Parity_L/R (water-access skipped; access points across "
        "the road are common in source data)",
        flagged[:10],
    )
    return result or {
        "check": "point-side",
        "severity": "Warning",
        "count": 0,
        "message": "Every checked address point sits on the side whose "
        "range and parity match its number.",
        "samples": [],
    }


_ADMIN_LEVELS = {
    "A1Polygon": "A1",
    "A2Polygon": "A2",
    "A3Polygon": "A3",
    "A4Polygon": "A4",
    "A5Polygon": "A5",
}


def _skipped(check_name: str, message: str) -> dict[str, Any]:
    return {
        "check": check_name,
        "severity": "Warning",
        "count": 0,
        "message": message,
        "samples": [],
    }


def validate_admin(
    con: Any, feat_alias: str, layer: str, poly_alias: str, poly_layer: str
) -> list[dict[str, Any]]:
    """Admin attribute vs geometry (auditor): the polygon containing the
    feature (SSAP point, or RCL left/right offset sample points at 45%/55%
    along the segment, ~2 m tolerance) must carry the same A-level value
    as the feature's attribute. SSAP points in no polygon are reported
    separately as outside-coverage."""
    level = _ADMIN_LEVELS.get(poly_layer)
    if level is None:
        return [_skipped(
            "admin-match",
            f"Skipped: {poly_layer} is not an A1-A5 polygon layer.",
        )]
    feat_cols = [str(r[0]) for r in con.sql(f"DESCRIBE {feat_alias}").fetchall()]
    poly_cols = [str(r[0]) for r in con.sql(f"DESCRIBE {poly_alias}").fetchall()]
    f_real = {c.lower(): c for c in feat_cols}
    p_real = {c.lower(): c for c in poly_cols}
    f_geom = _geom_column(feat_cols)
    p_geom = _geom_column(poly_cols)
    if f_geom is None or p_geom is None or level.lower() not in p_real:
        return [_skipped(
            "admin-match",
            f"Skipped: need feature/polygon geometry and a {level} column "
            f"on {poly_layer}.",
        )]
    tol = 1.8e-5
    pkey = quote_ident(p_real[level.lower()])
    pg = quote_ident(p_geom)
    fg = quote_ident(f_geom)

    def containing(pt_sql: str) -> str:
        # Prefer a truly-containing polygon over a merely-near one (a point
        # offset from a boundary segment is within tol of BOTH sides).
        return (
            f"(SELECT CAST(p.{pkey} AS VARCHAR) FROM {poly_alias} p "
            f"WHERE ST_Covers(p.{pg}, {pt_sql}) "
            f"OR ST_Distance(p.{pg}, {pt_sql}) <= {tol} "
            f"ORDER BY ST_Covers(p.{pg}, {pt_sql}) DESC, "
            f"ST_Distance(p.{pg}, {pt_sql}) ASC LIMIT 1)"
        )

    if layer == "SiteStructureAddressPoint":
        if level.lower() not in f_real:
            return [_skipped("admin-match", f"Skipped: SSAP has no {level} column.")]
        attr = quote_ident(f_real[level.lower()])
        poly_val = containing("s." + fg)
        mismatch_where = (
            f"s.{fg} IS NOT NULL AND {attr} IS NOT NULL "
            f"AND trim(CAST({attr} AS VARCHAR)) <> '' AND {poly_val} IS NOT NULL "
            f"AND upper(trim(CAST({attr} AS VARCHAR))) <> upper(trim({poly_val}))"
        )
        outside_where = f"s.{fg} IS NOT NULL AND {poly_val} IS NULL"
        return [
            c for c in (
                _rcl_single(
                    con, f"{feat_alias} s", mismatch_where,
                    f"admin-match:{level}", "Severe",
                    f"{level} disagrees with the {level} polygon containing "
                    "the address point",
                    set(f_real),
                ),
                _rcl_single(
                    con, f"{feat_alias} s", outside_where,
                    f"admin-outside:{level}", "Warning",
                    f"Address points inside no supplied {level} polygon "
                    "(coverage may be partial - verify)",
                    set(f_real),
                ),
            ) if c is not None
        ]

    if layer != "RoadCenterLine":
        return [_skipped(
            "admin-match",
            f"Skipped: admin-match runs on SSAP/RCL layers, not {layer}.",
        )]

    results: list[dict[str, Any] | None] = []
    p1 = f"ST_LineInterpolatePoint(r.{fg}, 0.45)"
    p2 = f"ST_LineInterpolatePoint(r.{fg}, 0.55)"
    dx = f"(ST_X({p2}) - ST_X({p1}))"
    dy = f"(ST_Y({p2}) - ST_Y({p1}))"
    seg_len = f"sqrt(({dx}) * ({dx}) + ({dy}) * ({dy}))"
    ux = f"(({dx}) / NULLIF({seg_len}, 0))"
    uy = f"(({dy}) / NULLIF({seg_len}, 0))"
    left_pt = f"ST_Point(ST_X({p1}) - ({uy}) * {tol}, ST_Y({p1}) + ({ux}) * {tol})"
    right_pt = f"ST_Point(ST_X({p1}) + ({uy}) * {tol}, ST_Y({p1}) - ({ux}) * {tol})"
    for side_name, pt_sql in (("L", left_pt), ("R", right_pt)):
        attr_name = f"{level}_{side_name}"
        if attr_name.lower() not in f_real:
            continue
        attr = quote_ident(f_real[attr_name.lower()])
        poly_val = containing(pt_sql)
        where_q = (
            f"r.{fg} IS NOT NULL AND ST_Length(r.{fg}) > 1e-12 "
            f"AND {attr} IS NOT NULL "
            f"AND trim(CAST({attr} AS VARCHAR)) <> '' "
            f"AND {poly_val} IS NOT NULL "
            f"AND upper(trim(CAST({attr} AS VARCHAR))) <> upper(trim({poly_val}))"
        )
        results.append(_rcl_single(
            con, f"{feat_alias} r", where_q,
            f"admin-side:{attr_name}", "Severe",
            f"{attr_name} disagrees with the {level} polygon on the "
            f"{'left' if side_name == 'L' else 'right'} side of the segment",
            set(f_real),
        ))
    return [r for r in results if r is not None]


def validate_containment(
    con: Any, feat_alias: str, poly_alias: str
) -> dict[str, Any]:
    """Service-boundary containment: every feature must be covered by some
    supplied boundary polygon (points inside/coincident; lines covered by a
    single polygon)."""
    feat_cols = [str(r[0]) for r in con.sql(f"DESCRIBE {feat_alias}").fetchall()]
    poly_cols = [str(r[0]) for r in con.sql(f"DESCRIBE {poly_alias}").fetchall()]
    f_real = {c.lower(): c for c in feat_cols}
    f_geom = _geom_column(feat_cols)
    p_geom = _geom_column(poly_cols)
    if f_geom is None or p_geom is None:
        return _skipped(
            "containment",
            "Skipped: need feature and polygon geometries.",
        )
    fg = quote_ident(f_geom)
    pg = quote_ident(p_geom)
    outside_where = (
        f"f.{fg} IS NOT NULL AND NOT EXISTS "
        f"(SELECT 1 FROM {poly_alias} p WHERE ST_CoveredBy(f.{fg}, p.{pg}))"
    )
    result = _rcl_single(
        con, f"{feat_alias} f", outside_where,
        "containment", "Severe",
        "Features not covered by any supplied boundary polygon "
        "(would misroute or default-route calls)",
        set(f_real),
    )
    return result or {
        "check": "containment",
        "severity": "Severe",
        "count": 0,
        "message": "Every feature is covered by a supplied boundary polygon.",
        "samples": [],
    }


def validate_pair(con: Any, ssap_alias: str, rcl_alias: str) -> dict[str, Any]:
    """Fishbone v3 (Frontenac auditor tiers): SSAP numbers must fall inside a
    same-street RCL range. Matching cascades assembled -> bare -> stripped
    street keys (a tier is consulted only when the tier above has no
    candidates at all); apostrophe/dash variants normalize; water-access
    (WAO) points and segments are skipped, never flagged."""
    ssap_cols = [str(r[0]) for r in con.sql(f"DESCRIBE {ssap_alias}").fetchall()]
    rcl_cols = [str(r[0]) for r in con.sql(f"DESCRIBE {rcl_alias}").fetchall()]
    s_real = {c.lower(): c for c in ssap_cols}
    r_real = {c.lower(): c for c in rcl_cols}
    needed_s = ("add_number", "st_name")
    needed_r = ("fromaddr_l", "toaddr_l", "fromaddr_r", "toaddr_r", "st_name")
    if not all(c in s_real for c in needed_s) or not all(c in r_real for c in needed_r):
        return {
            "check": "fishbone",
            "severity": "Warning",
            "count": 0,
            "message": "Skipped: SSAP/RCL columns needed for the range join "
            "are missing.",
            "samples": [],
        }
    s_num = (
        f"TRY_CAST(NULLIF(trim(CAST(s.{quote_ident(s_real['add_number'])} "
        f"AS VARCHAR)), '') AS BIGINT)"
    )
    s_asm, s_bare, s_strip = _street_key_sqls("s.", s_real)
    r_asm, r_bare, r_strip = _street_key_sqls("r.", r_real)
    s_wao = _wao_sql("s.", s_real, ("St_Name", "St_PosTyp", "St_PreTyp", "AddNum_Suf"))
    r_wao = _wao_sql("r.", r_real, ("St_PosTyp",))

    def cast(col_sql: str) -> str:
        return f"TRY_CAST(NULLIF(trim(CAST({col_sql} AS VARCHAR)), '') AS BIGINT)"

    def span(a: str, b: str) -> str:
        return f"BETWEEN least({cast(a)}, {cast(b)}) AND greatest({cast(a)}, {cast(b)})"

    def _rcol(name: str) -> str:
        return "r." + quote_ident(r_real[name])

    in_range_q = (
        f"({s_num} {span(_rcol('fromaddr_l'), _rcol('toaddr_l'))}) "
        f"OR ({s_num} {span(_rcol('fromaddr_r'), _rcol('toaddr_r'))})"
    )

    def tier(s_key: str, r_key: str, with_range: bool) -> str:
        cond = f"{r_key} = {s_key} AND {s_key} <> ''"
        if with_range:
            cond += f" AND ({in_range_q})"
        return f"EXISTS (SELECT 1 FROM {rcl_alias} r WHERE {cond})"

    def tier_wao(s_key: str, r_key: str) -> str:
        cond = f"{r_key} = {s_key} AND {s_key} <> '' AND {r_wao}"
        return f"EXISTS (SELECT 1 FROM {rcl_alias} r WHERE {cond})"

    exact_any = tier(s_asm, r_asm, False)
    exact_in = tier(s_asm, r_asm, True)
    bare_any = tier(s_bare, r_bare, False)
    bare_in = tier(s_bare, r_bare, True)
    strip_any = tier(s_strip, r_strip, False)
    strip_in = tier(s_strip, r_strip, True)
    matched_q = (
        f"(({exact_any}) AND ({exact_in})) "
        f"OR ((NOT ({exact_any})) AND ({bare_any}) AND ({bare_in})) "
        f"OR ((NOT ({exact_any})) AND (NOT ({bare_any})) "
        f"AND ({strip_any}) AND ({strip_in}))"
    )
    # Auditor semantics: if any candidate in the applicable tier is a
    # water-access segment, the point is skipped entirely (never flagged).
    wao_skip_q = (
        f"(({exact_any}) AND ({tier_wao(s_asm, r_asm)})) "
        f"OR ((NOT ({exact_any})) AND ({bare_any}) AND ({tier_wao(s_bare, r_bare)})) "
        f"OR ((NOT ({exact_any})) AND (NOT ({bare_any})) "
        f"AND ({strip_any}) AND ({tier_wao(s_strip, r_strip)}))"
    )
    where_q = (
        f"{s_num} IS NOT NULL AND ({s_asm} <> '' OR {s_bare} <> '') "
        f"AND NOT {s_wao} AND NOT ({wao_skip_q}) AND NOT ({matched_q})"
    )
    count = int(
        _scalar(con, f"SELECT count(*) FROM {ssap_alias} s WHERE {where_q}") or 0
    )
    # Diagnostic, not a delivery gate: fishbone is source-data QA (the
    # Frontenac tools run upstream on raw data). Border roads maintained
    # by a neighbouring authority false-flag here by design - their
    # addresses live in our SSAP layer but the segments in theirs.
    result = _check(
        "fishbone-out-of-range", "Warning", count,
        "Diagnostic: civic numbers outside every same-street range in "
        "THIS layer (tiered match; water-access skipped). Border roads "
        "kept by neighbouring authorities false-flag - fix in source data.",
        _nguid_samples(con, f"{ssap_alias} s", where_q, set(s_real)),
    )
    return result or {
        "check": "fishbone",
        "severity": "Warning",
        "count": 0,
        "message": "All civic numbers fall within a same-street road range.",
        "samples": [],
    }
