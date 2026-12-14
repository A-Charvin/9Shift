"""The schema contract that flows between nodes.

This module defines what data looks like on every port: field definitions,
logical types, coordinate reference systems, and the user-facing error type
(``SchemaError``) whose ``hint`` is the text the UI renders.

Nothing here performs I/O beyond lazy CRS lookups; ``Schema`` and ``FieldDef``
are plain serializable value objects.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

import pyproj

__all__ = ["CRS", "FieldDef", "FieldType", "NullSemantics", "Schema", "SchemaError"]


class SchemaError(Exception):
    """A user-facing schema/config problem.

    ``hint`` is the "did you mean" text the UI renders next to the field; it is
    the only exception text allowed to reach the user (see brief §8.7).
    """

    def __init__(
        self,
        message: str,
        *,
        field: str | None = None,
        hint: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.field = field
        self.hint = hint

    def to_json(self) -> dict[str, Any]:
        return {"message": self.message, "field": self.field, "hint": self.hint}


class FieldType(StrEnum):
    """Logical field types, mapped to/from DuckDB physical types.

    This starts from the eight storage types 9Shift shipped with and grows
    additively. ``char`` and ``number`` are the first wave of the reference's
    24-type table; the remaining types are added as the nodes that need them
    land (see ``docs/research/engine-spec.md`` §4).
    """

    INTEGER = "integer"  # 32-bit signed int
    BIGINT = "bigint"  # 64-bit signed int
    DOUBLE = "double"  # IEEE-754 float
    BOOLEAN = "boolean"
    VARCHAR = "varchar"
    CHAR = "char"  # fixed-length text (no padding)
    NUMBER = "number"  # fixed width/precision decimal
    DATE = "date"
    TIMESTAMP = "timestamp"
    GEOMETRY = "geometry"

    def to_duckdb(self) -> str:
        return _TO_DUCKDB[self]

    @classmethod
    def from_duckdb(cls, name: str) -> FieldType:
        """Best-effort map a DuckDB type name to a logical ``FieldType``.

        Unknown types collapse to ``VARCHAR`` so a pipeline never breaks on an
        exotic source type; the raw DuckDB name is preserved separately when a
        node needs it.
        """
        key = name.strip().upper()
        # Strip parameterization, e.g. "DECIMAL(18,3)" -> "DECIMAL".
        base = key.split("(", 1)[0].strip()
        return _FROM_DUCKDB.get(base, cls.VARCHAR)


_TO_DUCKDB: dict[FieldType, str] = {
    FieldType.INTEGER: "INTEGER",
    FieldType.BIGINT: "BIGINT",
    FieldType.DOUBLE: "DOUBLE",
    FieldType.BOOLEAN: "BOOLEAN",
    FieldType.VARCHAR: "VARCHAR",
    FieldType.CHAR: "VARCHAR",
    FieldType.NUMBER: "DECIMAL",
    FieldType.DATE: "DATE",
    FieldType.TIMESTAMP: "TIMESTAMP",
    FieldType.GEOMETRY: "GEOMETRY",
}

#: DuckDB type name for a logical type used by ``Backend.cast_to``. The two
#: spellings differ only where DuckDB has no exact synonym.
DUCKDB_TYPE_NAME: dict[FieldType, str] = {
    FieldType.CHAR: "VARCHAR",
    FieldType.NUMBER: "DECIMAL",
}

_FROM_DUCKDB: dict[str, FieldType] = {
    "TINYINT": FieldType.INTEGER,
    "SMALLINT": FieldType.INTEGER,
    "INTEGER": FieldType.INTEGER,
    "INT": FieldType.INTEGER,
    "INT4": FieldType.INTEGER,
    "BIGINT": FieldType.BIGINT,
    "INT8": FieldType.BIGINT,
    "HUGEINT": FieldType.BIGINT,
    "FLOAT": FieldType.DOUBLE,
    "REAL": FieldType.DOUBLE,
    "DOUBLE": FieldType.DOUBLE,
    "FLOAT8": FieldType.DOUBLE,
    "DECIMAL": FieldType.DOUBLE,
    "NUMERIC": FieldType.DOUBLE,
    "BOOLEAN": FieldType.BOOLEAN,
    "BOOL": FieldType.BOOLEAN,
    "VARCHAR": FieldType.VARCHAR,
    "TEXT": FieldType.VARCHAR,
    "STRING": FieldType.VARCHAR,
    "CHAR": FieldType.CHAR,
    "DATE": FieldType.DATE,
    "TIMESTAMP": FieldType.TIMESTAMP,
    "DATETIME": FieldType.TIMESTAMP,
    "GEOMETRY": FieldType.GEOMETRY,
}

# -- width / precision rules -------------------------------------------------
# The reference makes Width mandatory for ``char``/``varchar`` and Width +
# Precision mandatory for ``number``. 9Shift's inbound schemas (readers, cache
# reloads) legitimately carry none, so FieldDef treats them as *optional but
# validated*: a declared combination must be legal, and a node that asks the
# user for a type (the attribute node) enforces completeness at that boundary.
_WIDTH_ALLOWED: frozenset[FieldType] = frozenset(
    {FieldType.VARCHAR, FieldType.CHAR, FieldType.NUMBER}
)
_PRECISION_ALLOWED: frozenset[FieldType] = frozenset({FieldType.NUMBER})


@dataclass(frozen=True)
class NullSemantics:
    """How a reader mapped source nulls onto Arrow nulls (brief §2.3).

    Recorded on the ``FieldDef`` so downstream nodes can trust the declaration
    instead of re-interrogating the source.
    """

    null_str: tuple[str, ...] = ()  # literal strings treated as null
    empty_as_null: bool = False  # empty string -> null

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.null_str:
            out["null_str"] = list(self.null_str)
        if self.empty_as_null:
            out["empty_as_null"] = True
        return out

    @classmethod
    def from_json(cls, obj: dict[str, Any]) -> NullSemantics:
        return cls(
            null_str=tuple(obj.get("null_str", ())),
            empty_as_null=bool(obj.get("empty_as_null", False)),
        )


@dataclass(frozen=True)
class CRS:
    """A coordinate reference system: exactly one of EPSG code or WKT."""

    epsg: int | None = None
    wkt: str | None = None

    def __post_init__(self) -> None:
        if (self.epsg is None) == (self.wkt is None):
            raise ValueError("CRS requires exactly one of epsg or wkt")

    @classmethod
    def from_epsg(cls, code: int) -> CRS:
        return cls(epsg=int(code))

    @classmethod
    def from_wkt(cls, wkt: str) -> CRS:
        return cls(wkt=wkt)

    def to_epsg(self) -> int | None:
        """Resolve to an EPSG code, parsing WKT via pyproj if needed."""
        if self.epsg is not None:
            return self.epsg
        assert self.wkt is not None
        epsg = pyproj.CRS.from_wkt(self.wkt).to_epsg()
        if epsg is None:
            raise ValueError(f"Could not resolve an EPSG code from WKT: {self.wkt[:60]}...")
        return epsg

    def authority_string(self) -> str | None:
        """The ``AUTHORITY:CODE`` form (e.g. ``EPSG:4326``) or the WKT itself."""
        if self.epsg is not None:
            return f"EPSG:{self.epsg}"
        return self.wkt

    def is_equal(self, other: CRS | None) -> bool:
        """Compare two CRS by resolved EPSG code (robust to WKT vs EPSG form)."""
        if other is None:
            return False
        try:
            return self.to_epsg() == other.to_epsg()
        except ValueError:
            return self == other

    def to_json(self) -> dict[str, Any]:
        if self.epsg is not None:
            return {"epsg": self.epsg}
        return {"wkt": self.wkt}

    @classmethod
    def from_json(cls, obj: dict[str, Any]) -> CRS:
        if obj.get("epsg") is not None:
            return cls(epsg=int(obj["epsg"]))
        if obj.get("wkt") is not None:
            return cls(wkt=str(obj["wkt"]))
        raise ValueError(f"Invalid CRS JSON: {obj!r}")

    def __str__(self) -> str:  # pragma: no cover - trivial formatting
        return f"EPSG:{self.epsg}" if self.epsg is not None else "WKT"


@dataclass(frozen=True)
class FieldDef:
    """One field in a ``Schema`` - the atomic unit of the contract.

    ``width`` and ``precision`` are the reference's per-type constraints
    (``varchar(width)``, ``char(width)``, ``number(width, precision)``). They are
    optional on the schema *value* so reader-inferred fields remain valid, but a
    combination that is present must be legal for the type, and ``number``
    requires both together. The attribute node enforces completeness when the
    user declares a type.
    """

    name: str
    type: FieldType
    nullable: bool = True
    null_semantics: NullSemantics | None = None
    crs: CRS | None = None  # geometry fields only
    metadata: dict[str, Any] = field(default_factory=dict)
    width: int | None = None
    precision: int | None = None

    def __post_init__(self) -> None:
        if self.width is not None:
            if self.type not in _WIDTH_ALLOWED:
                raise ValueError(
                    f"{self.type.value} does not accept a width (field {self.name!r})"
                )
            if self.width <= 0:
                raise ValueError(f"width must be greater than 0 (field {self.name!r})")
        if self.precision is not None:
            if self.type not in _PRECISION_ALLOWED:
                raise ValueError(
                    f"{self.type.value} does not accept a precision (field {self.name!r})"
                )
            if self.precision < 0:
                raise ValueError(f"precision must be 0 or greater (field {self.name!r})")
            if self.width is None:
                raise ValueError(
                    f"precision requires a width (field {self.name!r})"
                )
        if (
            self.type is FieldType.NUMBER
            and (self.width is None) != (self.precision is None)
        ):
            raise ValueError(
                f"number requires both width and precision (field {self.name!r})"
            )

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name, "type": self.type.value}
        if not self.nullable:
            out["nullable"] = False
        if self.null_semantics is not None:
            out["null_semantics"] = self.null_semantics.to_json()
        if self.crs is not None:
            out["crs"] = self.crs.to_json()
        if self.width is not None:
            out["width"] = self.width
        if self.precision is not None:
            out["precision"] = self.precision
        if self.metadata:
            out["metadata"] = dict(self.metadata)
        return out

    @classmethod
    def from_json(cls, obj: dict[str, Any]) -> FieldDef:
        null_semantics = obj.get("null_semantics")
        crs = obj.get("crs")
        width = obj.get("width")
        precision = obj.get("precision")
        return cls(
            name=str(obj["name"]),
            type=FieldType(obj["type"]),
            nullable=bool(obj.get("nullable", True)),
            null_semantics=NullSemantics.from_json(null_semantics) if null_semantics else None,
            crs=CRS.from_json(crs) if crs else None,
            metadata=dict(obj.get("metadata", {})),
            width=int(width) if width is not None else None,
            precision=int(precision) if precision is not None else None,
        )


@dataclass(frozen=True)
class Schema:
    """The shape of data on a port: ordered fields plus spatial metadata.

    Immutable by convention - nodes return *new* ``Schema`` instances rather
    than mutating. Serialization round-trips through :meth:`to_json` /
    :meth:`from_json`.
    """

    fields: tuple[FieldDef, ...] = ()
    geometry_field: str | None = None
    crs: CRS | None = None
    row_count: int | None = None
    provenance: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.geometry_field is not None and not self.has_field(self.geometry_field):
            raise ValueError(
                f"geometry_field {self.geometry_field!r} is not among the schema fields"
            )

    # -- field access -----------------------------------------------------
    def field_names(self) -> list[str]:
        return [f.name for f in self.fields]

    def get_field(self, name: str) -> FieldDef | None:
        for f in self.fields:
            if f.name == name:
                return f
        # Case-insensitive fallback (DuckDB identifiers are case-insensitive).
        lowered = name.lower()
        for f in self.fields:
            if f.name.lower() == lowered:
                return f
        return None

    def has_field(self, name: str) -> bool:
        return self.get_field(name) is not None

    def with_fields(self, fields: tuple[FieldDef, ...]) -> Schema:
        return Schema(
            fields=fields,
            geometry_field=self.geometry_field,
            crs=self.crs,
            row_count=self.row_count,
            provenance=dict(self.provenance),
        )

    # -- serialization ----------------------------------------------------
    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"fields": [f.to_json() for f in self.fields]}
        if self.geometry_field is not None:
            out["geometry_field"] = self.geometry_field
        if self.crs is not None:
            out["crs"] = self.crs.to_json()
        if self.row_count is not None:
            out["row_count"] = self.row_count
        if self.provenance:
            out["provenance"] = dict(self.provenance)
        return out

    @classmethod
    def from_json(cls, obj: dict[str, Any]) -> Schema:
        crs = obj.get("crs")
        provenance = obj.get("provenance")
        return cls(
            fields=tuple(FieldDef.from_json(f) for f in obj.get("fields", ())),
            geometry_field=obj.get("geometry_field"),
            crs=CRS.from_json(crs) if crs else None,
            row_count=obj.get("row_count"),
            provenance=dict(provenance) if provenance else {},
        )
