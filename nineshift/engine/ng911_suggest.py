"""Heuristic field-mapping suggestions for the NG911 wizard.

Combines three evidence sources, strongest first: exact normalised-name
matches against NENA targets, a synonym table built from sampled Ontario
open-data field names, and value-shape evidence (distinct sample values
that look like directionals/suffixes/dates). Suggestions are proposals for
the user to confirm in the wizard - never applied silently. Required
targets with no suggestion are reported so the wizard can block on them.
"""

from __future__ import annotations

import re
from typing import Any

from nineshift.engine.ng911_schema_data import DOMAINS, LAYER_FIELDS, ca_fields
from nineshift.engine.nodes.ng911_parse_address import _DIRECTIONALS, _SUFFIXES

__all__ = ["suggest_mappings"]

_NORMALIZE = re.compile(r"[^A-Z0-9]+")
_TOKEN_SPLIT = re.compile(r"[^A-Za-z0-9]+")

#: Word tokens expanded to the concept they mean in NENA field names, so
#: "St_PreMod" (street name pre modifier) matches "PRE_MODIFIER".
_CONCEPT_TOKENS: dict[str, str] = {
    "ST": "street", "STR": "street", "STREET": "street",
    "ADDR": "address", "ADDRESS": "address",
    "NUM": "number", "NUMBER": "number", "NO": "number",
    "PRE": "pre", "PREFIX": "pre", "BEFORE": "pre",
    "POS": "pos", "POST": "pos", "SUF": "pos", "SUFF": "pos",
    "SUFFIX": "pos", "AFTER": "pos",
    "DIR": "dir", "DIRECTION": "dir",
    "TYP": "type", "TYPE": "type",
    "MOD": "mod", "MODIFIER": "mod",
    "NAME": "name", "BODY": "name",
    "UNIT": "unit", "SUITE": "unit",
    "MUN": "muni", "MUNICIPALITY": "muni", "PLACE": "muni",
    "CITY": "muni", "TOWN": "muni",
    "POSTAL": "postal", "ZIP": "postal", "PC": "postal",
    "CODE": "code",
}
#: Concepts too generic to count as a match on their own.
_GENERIC_CONCEPTS = frozenset({"name", "code", "street"})


def _norm(name: str) -> str:
    return _NORMALIZE.sub("", name.upper())


def _concepts(name: str) -> set[str]:
    """Field name -> the set of concepts its words stand for."""
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)
    out: set[str] = set()
    for token in _TOKEN_SPLIT.split(spaced):
        if token:
            out.add(_CONCEPT_TOKENS.get(token.upper(), token.lower()))
    return out


# Normalised source field -> NENA target (sampled Ontario field names).
_SYNONYMS: dict[str, str] = {
    "STREETBODYNAME": "St_Name",
    "STREETNAMEBODY": "St_Name",
    "STREETNAME": "St_Name",
    "ROADNAME": "St_Name",
    "RDNAME": "St_Name",
    "STREET": "St_Name",
    "SSTRNAME": "St_Name",
    "STREETNAM": "St_Name",
    "BODYNAME": "St_Name",
    "STREETTYPESUFFIX": "St_PosTyp",
    "STREETTYPE": "St_PosTyp",
    "SSTRSUFF": "St_PosTyp",
    "SUFFIX": "St_PosTyp",
    "RDSUF": "St_PosTyp",
    "DIRECTIONSUFFIX": "St_PosDir",
    "RDDIR": "St_PosDir",
    "STREETDIRECTIONSUFFIX": "St_PosDir",
    "SSTRDIR": "St_PosDir",
    "DIRECTIONPREFIX": "St_PreDir",
    "STREETDIRECTIONPREFIX": "St_PreDir",
    "PREFIXDIR": "St_PreDir",
    "STREETTYPEPREFIX": "St_PreTyp",
    "PREFIX": "St_PreTyp",
    "ADDRESSNUMBER": "Add_Number",
    "ADDRNUMBER": "Add_Number",
    "ADDRNUM": "Add_Number",
    "STREETNUMBER": "Add_Number",
    "NUMBER": "Add_Number",
    "HOUSENO": "Add_Number",
    "CIVICNUM": "Add_Number",
    "ADDRESSNUMBERSUFFIX": "AddNum_Suf",
    "ALPHASUFFIX": "AddNum_Suf",
    "QUALIFIER": "AddNum_Suf",
    "UNITNUMBER": "Unit",
    "UNITNUM": "Unit",
    "UNIT": "Unit",
    "POSTALCODE": "Post_Code",
    "MUNICIPALITY": "A3",
    "MUNICIPALI": "A3",
    "MUN": "A3",
    "PLACE": "A3",
    "PLACENAME": "A3",
    "FADDRL911": "FromAddr_L",
    "FADDRL": "FromAddr_L",
    "LEFTFROM": "FromAddr_L",
    "LFROMADDR": "FromAddr_L",
    "TADDRL911": "ToAddr_L",
    "TADDRL": "ToAddr_L",
    "LEFTTO": "ToAddr_L",
    "LTOADDR": "ToAddr_L",
    "FADDRR911": "FromAddr_R",
    "FADDRR": "FromAddr_R",
    "RIGHTFROM": "FromAddr_R",
    "RFROMADDR": "FromAddr_R",
    "TADDRR911": "ToAddr_R",
    "TADDRR": "ToAddr_R",
    "RIGHTTO": "ToAddr_R",
    "RTOADDR": "ToAddr_R",
    # Muskoka range spelling (low/high address per side).
    "LLADD": "FromAddr_L",
    "LHADD": "ToAddr_L",
    "RLADD": "FromAddr_R",
    "RHADD": "ToAddr_R",
    # Kawartha Lakes range spelling (first/last number per side).
    "LNUMFIRST": "FromAddr_L",
    "LNUMLAST": "ToAddr_L",
    "RNUMFIRST": "FromAddr_R",
    "RNUMLAST": "ToAddr_R",
    "PARITY": "Parity_R",
    "RIGHTSIDEPARITY": "Parity_R",
    "SPEEDLIMIT": "SpeedLimit",
    "DATEUPDATE": "DateUpdate",
    "EDITDATE": "DateUpdate",
    "LASTUPDATE": "DateUpdate",
}

_LOCAL_ID_HINTS = (
    "ADDRESSPOINTID",
    "ADDRESSID",
    "MUNICIPALADDRESSID",
    "PARCELID",
    "GLOBALID",
    "SEGMENTID",
    "STREETSEGMENTID",
    "ASSETID",
    "OBJECTID",
)

_DIRECTION_VALUES = {
    "N", "S", "E", "W", "NE", "NW", "SE", "SW",
    "NORTH", "SOUTH", "EAST", "WEST",
    "NORTHEAST", "NORTHWEST", "SOUTHEAST", "SOUTHWEST",
    "N.", "S.", "E.", "W.",
    "NORD", "SUD", "EST", "OUEST",
    "O", "O.", "NO", "SO", "NO.", "SO.", "O./W", "O./W.",
}
_SUFFIX_VALUES = {
    "ST", "AVE", "BLVD", "RD", "DR", "LN", "CT", "PL", "CIR", "CRES", "CR",
    "PKWY", "HWY", "TRL", "SQ", "ALY", "TER", "CV",
    "STREET", "AVENUE", "BOULEVARD", "ROAD", "DRIVE", "LANE", "COURT",
    "PLACE", "CIRCLE", "CRESCENT", "PARKWAY", "HIGHWAY", "TRAIL", "WAY",
    "SQUARE", "ALLEY", "LOOP", "TERRACE", "COVE", "ROW", "RUN", "PATH", "LINE",
}


# Source parity fields spell codes as words (Frontenac PARITY: EVEN/ODD/NONE).
# NONE is a no-information sentinel - deliberately never proposed.
_PARITY_WORDS = {"EVEN": "E", "ODD": "O", "BOTH": "B", "MIXED": "B"}


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def _value_evidence(field: dict[str, Any]) -> str | None:
    """Classify a field by its sample values: directional/suffix/date/None."""
    samples = field.get("sample_values") or []
    values = [str(v).strip().upper() for v in samples if not _blank(v)]
    if len(values) < 3:
        return None
    if sum(1 for v in values if v in _DIRECTION_VALUES) >= 0.8 * len(values):
        return "directional"
    if sum(1 for v in values if v in _SUFFIX_VALUES) >= 0.8 * len(values):
        return "suffix"
    return None


def suggest_mappings(layer: str, fields: list[dict[str, Any]]) -> dict[str, Any]:
    """Propose source -> NENA target mappings for one layer."""
    if layer not in LAYER_FIELDS:
        return {"layer": layer, "error": f"Unknown layer {layer!r}", "suggestions": [],
                "local_id_candidates": [], "unmatched_required": []}
    targets = [f[0] for f in ca_fields(layer)]
    required = [f[0] for f in ca_fields(layer) if f[3]]
    target_by_norm = {_norm(t): t for t in targets}

    suggestions: list[dict[str, Any]] = []
    taken: set[str] = set()
    local_id_candidates: list[str] = []

    def propose(target: str, source: str, confidence: str, reason: str) -> None:
        if target in taken:
            return
        taken.add(target)
        suggestions.append(
            {"target": target, "source": source, "confidence": confidence, "reason": reason}
        )

    # Pass 1 - exact normalised-name matches (strongest).
    for field in fields:
        name = str(field.get("name") or "")
        match = target_by_norm.get(_norm(name))
        if match:
            propose(match, name, "high", "field name matches NENA field")
    # Pass 2 - synonyms (911 range sets preferred when both exist).
    ordered = sorted(
        fields,
        key=lambda f: (0 if "911" in str(f.get("name") or "").upper() else 1),
    )
    for field in ordered:
        name = str(field.get("name") or "")
        synonym = _SYNONYMS.get(_norm(name))
        if synonym and synonym in targets:
            propose(synonym, name, "high", "known Ontario field-name pattern")
        if any(hint in _norm(name) for hint in _LOCAL_ID_HINTS) or _norm(name) == "FID":
            local_id_candidates.append(name)
    # Persistent IDs first (GlobalID/ADDRESS_ID...), system OBJECTID/FID last:
    # OBJECTIDs can churn on republish, GUIDs are designed to persist.
    _id_priority = {
        "GLOBALID": 0, "ADDRESSPOINTID": 1, "MUNICIPALADDRESSID": 2,
        "ADDRESSID": 3, "PARCELID": 4, "ASSETID": 5, "STREETSEGMENTID": 6,
        "SEGMENTID": 7, "FID": 8,
    }

    def _id_rank(field_name: str) -> int:
        norm = _norm(field_name)
        if norm in _id_priority:
            return _id_priority[norm]
        if "OBJECTID" in norm:
            return 9
        return 10

    local_id_candidates.sort(key=_id_rank)
    # Pass 3 - value-shape evidence for still-unmatched street components.
    for field in fields:
        name = str(field.get("name") or "")
        evidence = _value_evidence(field)
        upper_name = name.upper()
        if evidence == "directional":
            if "PRE" in upper_name or "PREFIX" in upper_name:
                target = "St_PreDir"
            elif "SUF" in upper_name or "POST" in upper_name:
                target = "St_PosDir"
            else:
                target = "St_PreDir"
            if target in targets:
                propose(target, name, "medium", "sample values look like directionals")
        elif evidence == "suffix":
            if ("PRE" in upper_name or "PREFIX" in upper_name) and "St_PreTyp" in targets:
                propose("St_PreTyp", name, "medium", "sample values look like street types")
            elif "St_PosTyp" in targets:
                propose("St_PosTyp", name, "medium", "sample values look like street types")

    # Pass 4 - word-concept matching for still-unmapped optional targets.
    # NENA names are abbreviations ("St_PreMod" = street name pre modifier),
    # so expand both sides to concepts and match shared, meaningful words.
    required_set = set(required)
    used_sources = {str(s["source"]) for s in suggestions}
    for target in targets:
        if target in taken or target in required_set:
            continue
        t_concepts = _concepts(target)
        best: tuple[int, int, str] | None = None
        for field in fields:
            name = str(field.get("name") or "")
            if not name or name in used_sources:
                continue
            shared = t_concepts & _concepts(name)
            if len(shared) < 2 or not (shared - _GENERIC_CONCEPTS):
                continue
            score = sum(2 if c not in _GENERIC_CONCEPTS else 1 for c in shared)
            extra = len(_concepts(name) - t_concepts)
            candidate = (score, -extra, name)
            if best is None or candidate[:2] > best[:2]:
                best = candidate
        if best is not None:
            propose(target, best[2], "medium", "field-name words match the NENA field")
            used_sources.add(best[2])

    # Value conversions: for domain targets, propose abbrev/case conversions
    # from the source field's distinct sample values (ROAD -> Road, ST -> Street).
    field_by_name = {str(f.get("name") or ""): f for f in fields}
    domain_by_target = {f[0]: f[4] for f in ca_fields(layer)}
    for suggestion in suggestions:
        domain = domain_by_target.get(suggestion["target"], "")
        values = DOMAINS.get(domain) or ()
        if not values or (len(values) == 1 and values[0].startswith("RANGE:")):
            continue
        by_upper = {v.upper(): v for v in values}
        conversions: dict[str, str] = {}
        field = field_by_name.get(suggestion["source"]) or {}
        for raw in field.get("sample_values") or []:
            if raw is None:
                continue
            text = str(raw).strip()
            if not text or text in values:
                continue
            upper = text.upper()
            bare = upper.rstrip(".")
            if upper in by_upper:
                conversions[text] = by_upper[upper]
            elif bare in by_upper:
                conversions[text] = by_upper[bare]
            elif bare in _SUFFIXES and _SUFFIXES[bare] in values:
                conversions[text] = _SUFFIXES[bare]
            elif bare in _DIRECTIONALS and _DIRECTIONALS[bare] in values:
                conversions[text] = _DIRECTIONALS[bare]
            elif domain == "Parity" and bare in _PARITY_WORDS:
                conversions[text] = _PARITY_WORDS[bare]
        if conversions:
            suggestion["value_map"] = conversions

    suggestions.sort(key=lambda s: targets.index(s["target"]))
    return {
        "layer": layer,
        "suggestions": suggestions,
        "local_id_candidates": local_id_candidates,
        "parse_candidates": _parse_candidates(fields, suggestions, targets),
        "unmatched_required": [t for t in required if t not in taken],
    }


_FULL_NAME_HINTS = {
    "LOCATION",
    "ADDRESS",
    "FULLADDRESS",
    "FULLADDRESSEN",
    "FULLADDRESSFR",
    "FULLROADNAMEEN",
    "FULLROADNAMEFR",
    "NAMEFULL",
    "FULLNAME",
    "STREETCP",
    "ADDRESS911",
}


def _parse_candidates(
    fields: list[dict[str, Any]],
    suggestions: list[dict[str, Any]],
    targets: list[str],
) -> list[str]:
    """Full-text fields worth parsing - only when split fields can't do the job.

    Sources that already carry body/directional/type fields map directly
    (no parsing ambiguity, e.g. an ``S.`` inside the name stays put). A parse
    candidate is offered when no body-name mapping exists, or when the
    mapped name field's samples mostly *end* in a suffix word (the suffix
    belongs in St_PosTyp, so parsing the full-text field is cleaner).
    """
    if "St_Name" not in targets:
        return []
    by_target = {s["target"]: s for s in suggestions}
    name_suggestion = by_target.get("St_Name")
    candidates = [
        str(f.get("name") or "")
        for f in fields
        if _norm(str(f.get("name") or "")) in _FULL_NAME_HINTS
    ]
    if not candidates:
        return []
    if name_suggestion is None:
        return candidates
    # Name already mapped from a body field: parse only if that field looks
    # like full street text (samples ending in a suffix word).
    source_field = next(
        (f for f in fields if str(f.get("name") or "") == name_suggestion["source"]),
        {},
    )
    samples = [str(v).strip() for v in (source_field.get("sample_values") or []) if v]
    if not samples:
        return []
    with_suffix = sum(
        1
        for s in samples
        if any(tok.upper().rstrip(".,") in _SUFFIXES for tok in s.split())
    )
    if with_suffix >= 0.8 * len(samples):
        return candidates
    return []
