"""``read.csv`` - read a delimited text file into a ``FeatureTable``.

Delegates dialect detection to CleverCSV and all reading/typing to DuckDB's
``read_csv_auto`` (brief §2.1). Optionally promotes two coordinate columns into
a ``geometry`` column via ``ST_Point``.
"""

from __future__ import annotations

import logging
import os
from typing import Any, ClassVar

from nineshift.backends.duckdb_backend import DuckDBBackend
from nineshift.engine.model import FeatureTable
from nineshift.engine.node import Node, PortSpec
from nineshift.engine.nodes._sql import quote_ident, sql_lit
from nineshift.engine.peek_cache import peek_csv
from nineshift.engine.schema import CRS, FieldDef, FieldType, NullSemantics, Schema, SchemaError

__all__ = ["ReadCsv"]

logger = logging.getLogger(__name__)

GEOMETRY_FIELD = "geometry"


class ReadCsv(Node):
    type_id = "read.csv"
    display_name = "Read CSV"
    category = "input"
    description = "Read a delimited text file (CSV/TSV) into a table."
    input_ports: ClassVar[dict[str, PortSpec]] = {}
    output_ports: ClassVar[dict[str, PortSpec]] = {
        "out": PortSpec("out", "Table", geometry=True)
    }

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path to the delimited file."},
                "delimiter": {
                    "type": "string",
                    "description": "Field delimiter; auto-detected if omitted.",
                },
                "x_field": {"type": "string", "description": "Longitude/X column to promote."},
                "y_field": {"type": "string", "description": "Latitude/Y column to promote."},
                "source_crs": {
                    "type": "integer",
                    "description": "EPSG code of the X/Y coordinates (e.g. 4326).",
                },
                "nullstr": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Additional strings to treat as NULL.",
                },
                "emptyasnull": {
                    "type": "boolean",
                    "default": True,
                    "description": "Treat empty strings as NULL.",
                },
            },
            "required": ["path"],
            "additionalProperties": False,
        }

    # -- schema -----------------------------------------------------------
    def _base_fields(self) -> tuple[tuple[FieldDef, ...], str]:
        """Peek the file and return ``(fields_with_null_semantics, delimiter)``."""
        path = str(self.params["path"])
        if not os.path.exists(path):
            raise SchemaError(
                f"File not found: {path}",
                field="path",
                hint="Choose an existing CSV file.",
            )
        peek = peek_csv(path, delimiter=self.params.get("delimiter"))
        null_semantics = NullSemantics(
            null_str=tuple(self.params.get("nullstr") or ()),
            empty_as_null=bool(self.params.get("emptyasnull", True)),
        )
        fields = tuple(
            FieldDef(name=f.name, type=f.type, nullable=True, null_semantics=null_semantics)
            for f in peek.fields
        )
        return fields, peek.delimiter

    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        base_fields, _ = self._base_fields()
        fields = list(base_fields)
        names = [f.name for f in fields]

        x_field = self.params.get("x_field")
        y_field = self.params.get("y_field")
        source_crs = self.params.get("source_crs")

        geometry_field: str | None = None
        crs: CRS | None = None

        if x_field or y_field:
            if not (x_field and y_field):
                missing = "y_field" if x_field else "x_field"
                raise SchemaError(
                    "Both x_field and y_field are required to build geometry",
                    field=missing,
                    hint="Set both an X (longitude) and a Y (latitude) field, or leave both empty.",
                )
            lowered = {n.lower(): n for n in names}
            for coord in (x_field, y_field):
                if coord.lower() not in lowered:
                    raise SchemaError(
                        f"Coordinate field {coord!r} is not present in the file",
                        field=coord,
                        hint=_did_you_mean(coord, names),
                    )
            geometry_field = GEOMETRY_FIELD
            if source_crs is not None:
                crs = CRS.from_epsg(int(source_crs))
            fields.append(FieldDef(name=GEOMETRY_FIELD, type=FieldType.GEOMETRY, crs=crs))

        schema = Schema(
            fields=tuple(fields),
            geometry_field=geometry_field,
            crs=crs,
            provenance={"source": "read.csv", "path": str(self.params["path"])},
        )
        return {"out": schema}

    # -- execution --------------------------------------------------------
    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        schema = self.infer_schema({})["out"]
        _fields, delimiter = self._base_fields()
        path = str(self.params["path"])

        backend = DuckDBBackend.create()
        con = backend.connection
        # Same options the peek used (strict_mode=false included) so infer and
        # run never disagree on a file one of them cannot sniff.
        read_clause = (
            f"read_csv_auto({sql_lit(path)}, delim=chr({ord(delimiter)}), "
            f"header=true, strict_mode=false)"
        )

        x_field = self.params.get("x_field")
        y_field = self.params.get("y_field")
        try:
            if schema.geometry_field is not None and x_field and y_field:
                rel = con.sql(
                    f"SELECT *, ST_Point("
                    f"CAST({quote_ident(x_field)} AS DOUBLE), "
                    f"CAST({quote_ident(y_field)} AS DOUBLE)"
                    f") AS {quote_ident(GEOMETRY_FIELD)} FROM {read_clause}"
                )
            else:
                rel = con.sql(f"SELECT * FROM {read_clause}")
        except SchemaError:
            raise
        except Exception as exc:
            raise SchemaError(
                f"Could not read {path}: {exc}",
                field="path",
                hint="Check the delimiter, quoting and encoding, or set the "
                "delimiter explicitly below.",
            ) from exc

        return {
            "out": FeatureTable(
                relation=rel,
                schema=schema,
                connection=con,
                crs=schema.crs,
                geometry_field=schema.geometry_field,
                backend=backend,
            )
        }


def _did_you_mean(bad: str, candidates: list[str]) -> str | None:
    from nineshift.engine.expr import suggest_field

    suggestion = suggest_field(bad, candidates)
    return f"Did you mean {suggestion.upper()}?" if suggestion else None
