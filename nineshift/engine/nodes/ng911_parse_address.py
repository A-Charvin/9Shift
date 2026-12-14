"""``ng911.parse_address`` - split a free-text address into NENA components.

Input is one column holding a whole address ("123 N Main St Apt 4B"); output
appends the NG911 street components as VARCHAR columns, in this order:
``AddNum_Pre, Add_Number, AddNum_Suf, St_PreMod, St_PreDir, St_PreTyp,
St_PreSep, St_Name, St_PosTyp, St_PosDir, St_PosMod, Unit``.
``AddNum_Pre`` is filled only for hyphenated civic numbers ("75-6214");
``St_PreSep`` only when a domain separator phrase follows a pre-type
("Avenue of the Stars"). Both stay NULL otherwise.
``Unit`` is the Canadian combined form ("Apartment 4B"), matching the CA
profile field (US split ``UnitPreTyp``/``UnitValue`` do not exist in CA).
``Add_Number`` stays VARCHAR here (fractions like "123 1/2" cannot cast to
the model's INTEGER); cast/flag at delivery-mapping time.

The parser is deliberately deterministic: whitespace tokens, Canadian
full-word canonical directionals/suffixes (NENA v3 domains: ``North``,
``Street``, ``Nord``, ``Chemin``…), a trailing unit, house-number fractions
("123 1/2") and letter suffixes ("221B"). Abbreviated or full-word inputs
both canonicalise to domain values. It is not a geocoder and makes no fuzzy
guesses - anything it cannot place lands in ``St_Name`` / ``St_PosMod``
untouched rather than being silently dropped.

Implementation note (honest cost): the source column is *materialized* in
Python, parsed row by row, and joined back by row number - the same
materialisation precedent as the windowed adjacency processing. Memory grows
with the source column plus components; every other column (geometry
included) stays a lazy SQL relation and is carried through untouched.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

import pyarrow as pa

from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.nodes._sql import quote_ident
from nineshift.engine.nodes._transform import TransformNode
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError

__all__ = ["Ng911ParseAddress"]

#: Output components, in schema order. All VARCHAR, all nullable.
_COMPONENTS = (
    "AddNum_Pre",
    "Add_Number",
    "AddNum_Suf",
    "St_PreMod",
    "St_PreDir",
    "St_PreTyp",
    "St_PreSep",
    "St_Name",
    "St_PosTyp",
    "St_PosDir",
    "St_PosMod",
    "Unit",
)

#: Directional spellings -> NENA v3 domain full word (EN default; FR inputs
#: stay French). Bare letters default to English.
_DIRECTIONALS = {
    "NORTH": "North",
    "N": "North",
    "NORD": "Nord",
    "SOUTH": "South",
    "S": "South",
    "SUD": "Sud",
    "EAST": "East",
    "E": "East",
    "EST": "Est",
    "WEST": "West",
    "W": "West",
    "OUEST": "Ouest",
    "NORTHEAST": "Northeast",
    "NE": "Northeast",
    "NORD-EST": "Nord-Est",
    "NORTHWEST": "Northwest",
    "NW": "Northwest",
    "NORD-OUEST": "Nord-Ouest",
    "SOUTHEAST": "Southeast",
    "SE": "Southeast",
    "SUD-EST": "Sud-Est",
    "SOUTHWEST": "Southwest",
    "SW": "Southwest",
    "SUD-OUEST": "Sud-Ouest",
    "N.": "North",
    "S.": "South",
    "E.": "East",
    "W.": "West",
    "NE.": "Northeast",
    "NW.": "Northwest",
    "SE.": "Southeast",
    "SW.": "Southwest",
    "NORTHBOUND": "North",
    "SOUTHBOUND": "South",
    "EASTBOUND": "East",
    "WESTBOUND": "West",
    # French abbreviations (legacy-domain spellings) + Ottawa's combined
    # bilingual "O./W." value seen live in its DIRECTION field.
    "O": "Ouest",
    "O.": "Ouest",
    "NO": "Nord-Ouest",
    "NO.": "Nord-Ouest",
    "SO": "Sud-Ouest",
    "SO.": "Sud-Ouest",
    "O./W": "West",
    "O./W.": "West",
}

#: Street suffix spellings (long and short) -> NENA v3 domain full word.
_SUFFIXES = {
    "STREET": "Street",
    "ST": "Street",
    "STR": "Street",
    "AVENUE": "Avenue",
    "AVE": "Avenue",
    "AV": "Avenue",
    "BOULEVARD": "Boulevard",
    "BLVD": "Boulevard",
    "ROAD": "Road",
    "RD": "Road",
    "DRIVE": "Drive",
    "DR": "Drive",
    "LANE": "Lane",
    "LN": "Lane",
    "COURT": "Court",
    "CT": "Court",
    "PLACE": "Place",
    "PL": "Place",
    "CIRCLE": "Circle",
    "CIR": "Circle",
    "CRESCENT": "Crescent",
    "CRES": "Crescent",
    "CR": "Crescent",
    "PARKWAY": "Parkway",
    "PKWY": "Parkway",
    "PKY": "Parkway",
    "PARK": "Park",
    "PARKS": "Parks",
    "BAY": "Bay",
    "HILL": "Hill",
    "HILLS": "Hills",
    "LANDING": "Landing",
    "GATE": "Gate",
    "GATES": "Gates",
    "HEIGHTS": "Heights",
    "FIELD": "Field",
    "FIELDS": "Fields",
    "PROM": "Promenade",
    "LAKES": "Lakes",
    "MILLS": "Mills",
    "ISLANDS": "Islands",
    "HARBOR": "Harbor",
    "HARBORS": "Harbors",
    "HARBOUR": "Harbour",
    "GROVE": "Grove",
    "ESTATES": "Estates",
    "RIVER": "River",
    "CENTRE": "Centre",
    "CENTER": "Center",
    "GREEN": "Green",
    "CORNERS": "Corners",
    "UNION": "Union",
    "CRT": "Court",
    "HTS": "Heights",
    "TERR": "Terrace",
    "PRIV": "Private Road",
    "DRWY": "Driveway",
    "GDN": "Garden",
    "SIDE ROAD": "Sideroad",
    "CONCESSION ROAD": "Concession Road",
    "COUNTY ROAD": "County Road",
    "COUNTY HIGHWAY": "County Highway",
    "COUNTY ROUTE": "County Route",
    "STATE HIGHWAY": "State Highway",
    "STATE ROAD": "State Road",
    "STATE ROUTE": "State Route",
    "ACCESS ROAD": "Access Road",
    "PRIVATE ROAD": "Private Road",
    "ISLAND WATER ACCESS": "Island",
    "WATER ACCESS": "Shore",
    "FRONTAGE ROAD": "Frontage Road",
    "RIVER ROAD": "River Road",
    "TIMBER ROAD": "Timber Road",
    "OLD COUNTY ROAD": "Old County Road",
    "HIGHWAY": "Highway",
    "HWY": "Highway",
    "TRAIL": "Trail",
    "TRL": "Trail",
    "WAY": "Way",
    "SQUARE": "Square",
    "SQ": "Square",
    "ALLEY": "Alley",
    "ALY": "Alley",
    "LOOP": "Loop",
    "TERRACE": "Terrace",
    "TER": "Terrace",
    "COVE": "Cove",
    "CV": "Cove",
    "ROW": "Row",
    "RUN": "Run",
    "PATH": "Path",
    "LINE": "Line",
    "RIDGE": "Ridge",
    "POINT": "Point",
    "SHORE": "Shore",
    "SHORES": "Shores",
    "LAKE": "Lake",
    "ISLAND": "Island",
    "FERRY": "Ferry",
    "CHEMIN": "Chemin",
    "RUE": "Rue",
    "PROMENADE": "Promenade",
}

#: Words that may precede the directional/name as a street pre-modifier.
_PRE_MODIFIERS = frozenset({"OLD", "FORT", "NEW", "ALTERNATE"})

#: Street-name pre-type separators from the NENA domain (lowercase phrases,
#: longest first so "of the" wins over "of"). "du" is deliberately absent:
#: it is not in the generated domain, and emitting it would fail validation.
_SEPARATORS = (
    "of the",
    "in the",
    "on the",
    "to the",
    "de la",
    "de las",
    "del",
    "des",
    "of",
    "de",
    "to",
    "at",
)

#: Trailing unit designators -> canonical word for the combined CA Unit.
_UNIT_WORDS = {
    "APT": "Apartment",
    "APARTMENT": "Apartment",
    "STE": "Suite",
    "SUITE": "Suite",
    "UNIT": "Unit",
}

_HOUSE_NUMBER = re.compile(r"^(\d+)([A-Za-z]*)$")
_FRACTION = re.compile(r"^\d+/\d+$")

#: Row-number column used only to join parsed values back to their rows.
_RN = "_nineshift_rn"


def _directional(token: str) -> str | None:
    return _DIRECTIONALS.get(token.upper())


def _suffix(token: str) -> str | None:
    return _SUFFIXES.get(token.upper())


def _extract_unit(tokens: list[str], out: dict[str, str | None]) -> list[str]:
    """Peel a trailing unit ("... Apt 4B", "... #4B") into combined ``Unit``."""
    if len(tokens) >= 2:
        word = _UNIT_WORDS.get(tokens[-2].upper())
        if word is not None:
            out["Unit"] = f"{word} {tokens[-1]}"
            return tokens[:-2]
        if tokens[-2] == "#":
            out["Unit"] = f"#{tokens[-1]}"
            return tokens[:-2]
    if tokens and tokens[-1].startswith("#") and len(tokens[-1]) > 1:
        out["Unit"] = tokens[-1]
        return tokens[:-1]
    return tokens


def _parse_address(value: object) -> dict[str, str | None]:
    """Parse one free-text address into the component columns (all may be None)."""
    out: dict[str, str | None] = {name: None for name in _COMPONENTS}
    if value is None:
        return out
    tokens = [t.rstrip(".,") for t in str(value).split()]
    tokens = [t for t in tokens if t]
    if not tokens:
        return out

    tokens = _extract_unit(tokens, out)

    # Hyphenated civic number ("75-6214"): CLDXF-CA puts the first part in
    # Add_Number_Prefix including the hyphen, the rest in Add_Number.
    if tokens:
        hyphen = re.fullmatch(r"(\d+)-(\d+)([A-Za-z]*)", tokens[0])
        if hyphen is not None:
            out["AddNum_Pre"] = f"{hyphen.group(1)}-"
            out["Add_Number"] = hyphen.group(2)
            if hyphen.group(3):
                out["AddNum_Suf"] = hyphen.group(3)
            tokens = tokens[1:]

    # House number: digits plus an optional letter suffix in the same token,
    # then an optional following fraction token ("123 1/2").
    if tokens and out["Add_Number"] is None:
        match = _HOUSE_NUMBER.fullmatch(tokens[0])
        if match is not None:
            out["Add_Number"] = match.group(1)
            if match.group(2):
                out["AddNum_Suf"] = match.group(2)
            tokens = tokens[1:]
            if tokens and _FRACTION.fullmatch(tokens[0]):
                out["Add_Number"] = f"{out['Add_Number']} {tokens[0]}"
                tokens = tokens[1:]
    if not tokens:
        return out

    # Pre-modifier ("Old", "Fort", "New") before the directional/name.
    if len(tokens) > 1 and tokens[0].upper() in _PRE_MODIFIERS:
        out["St_PreMod"] = tokens[0].capitalize()
        tokens = tokens[1:]

    # Pre-directional, unless consuming it would leave no street name: then
    # the word itself is the name ("123 North Ave" names a street North).
    if tokens:
        canonical = _directional(tokens[0])
        if canonical is not None and len(tokens) > 1:
            rest = tokens[1:]
            leaves_name = not (
                len(rest) == 1 and _suffix(rest[0]) is not None
            )
            if leaves_name:
                out["St_PreDir"] = canonical
                tokens = rest

    # Pre-type street ("5 Avenue A"): a suffix word first, short name after,
    # and no later suffix to serve as the post-type. A domain separator
    # phrase between type and name ("Avenue of the Stars", "Rue de la
    # Canardière") goes to St_PreSep (longest match wins).
    if len(tokens) >= 2:
        pre_type = _suffix(tokens[0])
        if pre_type is not None and not any(
            _suffix(t) is not None for t in tokens[1:]
        ):
            out["St_PreTyp"] = pre_type
            rest_tokens = tokens[1:]
            lowered = [t.lower() for t in rest_tokens]
            for separator in _SEPARATORS:
                words = separator.split()
                if len(rest_tokens) > len(words) and lowered[: len(words)] == words:
                    out["St_PreSep"] = separator
                    rest_tokens = rest_tokens[len(words) :]
                    break
            out["St_Name"] = " ".join(rest_tokens)
            return out

    # Name, then the last suffix word as post-type, then post-directional and
    # any leftover as post-modifier. A lone suffix token is the name itself.
    last_suffix = -1
    for index, token in enumerate(tokens):
        if _suffix(token) is not None:
            last_suffix = index
    if last_suffix > 0:
        rest = tokens[last_suffix + 1 :]
        # Numbered road ("County Road 38", "Concession Road 4"): when the
        # words up to and including the suffix form a known multiword type
        # and a bare number follows, the number is the street name and the
        # phrase is the pre-type - not name + post-type + post-modifier.
        if len(rest) == 1 and re.fullmatch(r"\d+[A-Za-z]?", rest[0]):
            multi = _SUFFIXES.get(" ".join(tokens[: last_suffix + 1]).upper())
            if multi is not None:
                out["St_PreTyp"] = multi
                out["St_Name"] = rest[0]
                return out
        out["St_Name"] = " ".join(tokens[:last_suffix])
        out["St_PosTyp"] = _suffix(tokens[last_suffix])
    else:
        out["St_Name"] = " ".join(tokens)
        rest = []
    if rest:
        canonical = _directional(rest[0])
        if canonical is not None:
            out["St_PosDir"] = canonical
            rest = rest[1:]
        if rest:
            out["St_PosMod"] = " ".join(rest)
    return out


class Ng911ParseAddress(TransformNode):
    type_id = "ng911.parse_address"
    display_name = "Parse Address (NG911)"
    category = "ng911"
    description = (
        "Split a free-text address column into NG911 street components "
        "(house number, pre/post directionals, street name/type, unit). "
        "Directionals and suffixes are canonicalised to NENA full words "
        "(St -> Street, N -> North). A blank address leaves every component blank."
    )

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "field": {
                    "type": "string",
                    "x-widget": "field",
                    "description": "Column holding the full address text, "
                    "e.g. '123 N Main St'.",
                },
                "drop_source": {
                    "type": "boolean",
                    "default": True,
                    "description": "Drop the full-address column after parsing. "
                    "Off keeps it alongside the components.",
                },
            },
            "required": ["field"],
            "additionalProperties": False,
        }

    # -- param readers ----------------------------------------------------
    def _field_param(self) -> str:
        name = self.params.get("field")
        if name is None or not str(name).strip():
            raise SchemaError(
                f"{self.display_name} needs a 'field'",
                field="field",
                hint="Name the column holding the full address text.",
            )
        return str(name)

    def _drop_source(self) -> bool:
        return bool(self.params.get("drop_source", True))

    # -- schema -----------------------------------------------------------
    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)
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
                "Cannot parse the geometry column as an address",
                field="field",
                hint="Pick the text column holding the full address.",
            )

        drop = self._drop_source()
        kept = tuple(
            f for f in in_schema.fields if not (drop and f.name == source.name)
        )
        collisions = [
            name
            for name in _COMPONENTS
            if any(f.name.lower() == name.lower() for f in kept)
        ]
        if collisions:
            raise SchemaError(
                "These component columns already exist: " + ", ".join(collisions),
                field="field",
                hint="Rename or drop those columns first, or drop the source "
                "column here if it is one of them.",
            )

        new_fields = tuple(
            FieldDef(name, FieldType.VARCHAR, nullable=True) for name in _COMPONENTS
        )
        geom_kept = in_schema.geometry_field is not None and any(
            f.name == in_schema.geometry_field for f in kept
        )
        out_schema = Schema(
            fields=(*kept, *new_fields),
            geometry_field=in_schema.geometry_field if geom_kept else None,
            crs=in_schema.crs if geom_kept else None,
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
        source_name = found.name
        drop = self._drop_source()
        kept_names = [
            f.name
            for f in src.schema.fields
            if not (drop and f.name == source_name)
        ]

        with registered({"in": src}) as aliases:
            numbered = src.sql(
                f"SELECT *, row_number() OVER () AS {quote_ident(_RN)} "
                f"FROM {aliases['in']}"
            )
            src_alias = f"_nineshift_parse_src_{uuid.uuid4().hex[:8]}"
            src.engine.register(src_alias, numbered)
            fetched = src.sql(
                f"SELECT {quote_ident(_RN)}, "
                f"CAST({quote_ident(source_name)} AS VARCHAR) "
                f"FROM {src_alias} ORDER BY {quote_ident(_RN)}"
            ).fetchall()
            parsed = [_parse_address(value) for _rn, value in fetched]

            columns: dict[str, Any] = {
                _RN: pa.array(
                    [int(rn) for rn, _value in fetched], type=pa.int64()
                )
            }
            for component in _COMPONENTS:
                columns[component] = pa.array(
                    [row[component] for row in parsed], type=pa.string()
                )
            parsed_alias = f"_nineshift_parse_out_{uuid.uuid4().hex[:8]}"
            src.engine.register(parsed_alias, pa.table(columns))

            select_parts = [
                f"t.{quote_ident(name)} AS {quote_ident(name)}"
                for name in kept_names
            ]
            select_parts += [
                f"p.{quote_ident(name)} AS {quote_ident(name)}"
                for name in _COMPONENTS
            ]
            rel = src.sql(
                f"SELECT {', '.join(select_parts)} "
                f"FROM {src_alias} AS t "
                f"LEFT JOIN {parsed_alias} AS p "
                f"ON p.{quote_ident(_RN)} = t.{quote_ident(_RN)} "
                f"ORDER BY t.{quote_ident(_RN)}"
            )
        return {"out": self._table(src, rel, schema=out_schema)}
