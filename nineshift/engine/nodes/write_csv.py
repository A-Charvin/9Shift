"""``write.csv`` - write a delimited text file.

Geometry is written as **WKT text** in the geometry column, because a delimited
file has no typed geometry. That is a deliberate, visible loss: the column is
readable by anything, and a downstream ``read.csv`` node can rebuild it with
``ST_GeomFromText`` if the pipeline needs geometry again.

A warning on the output schema says so plainly, so nobody is surprised when a
column of text arrives where they expected shapes.
"""

from __future__ import annotations

import logging
from typing import Any, ClassVar

from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes._sql import quote_ident
from nineshift.engine.nodes._writer import VectorWriter
from nineshift.engine.schema import CRS, Schema

__all__ = ["WriteCsv"]

logger = logging.getLogger(__name__)

#: The geometry is flattened to this column name in the output.
GEOMETRY_COLUMN = "geometry"


class WriteCsv(VectorWriter):
    type_id = "write.csv"
    display_name = "Write CSV"
    category = "output"
    description = "Write the table to a delimited text file (geometry becomes WKT text)."
    file_hint = "a .csv path"
    output_extensions: ClassVar[tuple[str, ...]] = (".csv", ".tsv", ".txt")
    output_default_extension: ClassVar[str] = ".csv"
    requires_geometry = False  # a delimited file can hold attributes only

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                **cls._output_properties(),
                "delimiter": {
                    "type": "string",
                    "default": ",",
                    "description": "Field delimiter (default: comma).",
                },
                "include_header": {
                    "type": "boolean",
                    "default": True,
                    "description": "Write a header row with the column names.",
                },
            },
            "required": ["path"],
            "additionalProperties": False,
        }

    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        out = super().infer_schema(input_schemas)
        in_schema = input_schemas["in"]
        if in_schema.geometry_field is None:
            return out
        # Geometry survives as text, so the writer's output is a plain table.
        fields = tuple(
            f for f in in_schema.fields if f.name != in_schema.geometry_field
        )
        warnings = list(out["out"].provenance.get("warnings", []))
        warnings.append(
            f"Geometry written as WKT text in the '{GEOMETRY_COLUMN}' column."
        )
        return {
            "out": Schema(
                fields=fields,
                geometry_field=None,
                crs=None,
                row_count=in_schema.row_count,
                provenance={**out["out"].provenance, "warnings": warnings},
            )
        }

    def _write(self, src: FeatureTable, relation_sql: str, out_crs: CRS | None) -> None:
        """Flatten geometry to WKT, then ``COPY`` as delimited text."""
        geom = src.geometry_field
        if geom is not None:
            # ``relation_sql`` may already reproject; the geometry column name is
            # unchanged by ST_Transform, so wrapping in another SELECT is safe.
            relation_sql = (
                f"SELECT * EXCLUDE ({quote_ident(geom)}), "
                f"ST_AsText({quote_ident(geom)}) AS {quote_ident(GEOMETRY_COLUMN)} "
                f"FROM ({relation_sql})"
            )
        delimiter = str(self.params.get("delimiter", ","))
        opts = ["FORMAT CSV", f"DELIMITER '{_sql_escape(delimiter)}'"]
        opts.append("HEADER TRUE" if self.params.get("include_header", True) else "HEADER FALSE")
        self._copy(src, relation_sql, opts)


def _sql_escape(text: str) -> str:
    return text.replace("'", "''")
