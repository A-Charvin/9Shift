"""``read.excel`` - read a spreadsheet (``.xlsx``) into a table.

Excel holds no geometry of its own, so this reader is an *attribute* reader: it
produces a plain table. Two optional params turn text columns into geometry:

* ``geometry_wkt_field`` - a column of WKT strings, promoted with
  ``ST_GeomFromText``.
* ``x_field`` / ``y_field`` - a pair of numeric columns, promoted with
  ``ST_Point``.

Both are off by default, which is the common case: a spreadsheet of addresses
with separate house-number and street columns has no coordinates yet.
"""

from __future__ import annotations

import logging
from typing import Any, ClassVar

from nineshift.backends.duckdb_backend import DuckDBBackend
from nineshift.engine.model import FeatureTable
from nineshift.engine.node import Node, PortSpec
from nineshift.engine.nodes._sql import quote_ident, sql_lit
from nineshift.engine.peek_cache import peek_xlsx, xlsx_read_options
from nineshift.engine.schema import CRS, FieldDef, FieldType, Schema, SchemaError

__all__ = ["ReadExcel"]

logger = logging.getLogger(__name__)

GEOMETRY_FIELD = "geometry"


class ReadExcel(Node):
    type_id = "read.excel"
    display_name = "Read Excel"
    category = "input"
    description = "Read a spreadsheet (.xlsx). Can build geometry from WKT or X/Y columns."
    input_ports: ClassVar[dict[str, PortSpec]] = {}
    output_ports: ClassVar[dict[str, PortSpec]] = {
        "out": PortSpec("out", "Table", geometry=True)
    }

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path to the .xlsx workbook."},
                "geometry_wkt_field": {
                    "type": "string",
                    "description": "Column holding WKT geometry to promote.",
                },
                "x_field": {"type": "string", "description": "Longitude/X column to promote."},
                "y_field": {"type": "string", "description": "Latitude/Y column to promote."},
                "source_crs": {
                    "type": "integer",
                    "description": "EPSG code of the X/Y or WKT coordinates.",
                },
            },
            "required": ["path"],
            "additionalProperties": False,
        }

    # -- helpers ----------------------------------------------------------
    def _fields(self) -> tuple[FieldDef, ...]:
        path = str(self.params["path"])
        try:
            peek = peek_xlsx(path)
        except Exception as exc:
            raise SchemaError(
                f"Could not read {path}: {exc}",
                field="path",
                hint="Choose a readable .xlsx workbook.",
            ) from exc

        wkt_field = self.params.get("geometry_wkt_field")
        x_field = self.params.get("x_field")
        y_field = self.params.get("y_field")
        crs = (
            CRS.from_epsg(int(self.params["source_crs"]))
            if self.params.get("source_crs") is not None
            else None
        )

        if (x_field or y_field) and not (x_field and y_field):
            missing = "y_field" if x_field else "x_field"
            raise SchemaError(
                "Both x_field and y_field are required to build geometry",
                field=missing,
                hint="Set both an X (longitude) and a Y (latitude) column, or leave both empty.",
            )
        if wkt_field and (x_field or y_field):
            raise SchemaError(
                "Choose either a WKT geometry column or an X/Y pair, not both",
                field="geometry_wkt_field",
                hint="Clear one of the two before continuing.",
            )

        names = [f.name for f in peek.fields]
        lowered = {n.lower(): n for n in names}
        for label, value in (
            ("geometry_wkt_field", wkt_field),
            ("x_field", x_field),
            ("y_field", y_field),
        ):
            if value and str(value).lower() not in lowered:
                raise SchemaError(
                    f"Column {str(value)!r} is not in the sheet",
                    field=label,
                    hint="Sheet columns: " + ", ".join(names),
                )

        fields = list(peek.fields)
        if wkt_field or (x_field and y_field):
            fields.append(FieldDef(name=GEOMETRY_FIELD, type=FieldType.GEOMETRY, crs=crs))
        return tuple(fields)

    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        fields = self._fields()
        has_geometry = any(f.type is FieldType.GEOMETRY for f in fields)
        return {
            "out": Schema(
                fields=fields,
                geometry_field=GEOMETRY_FIELD if has_geometry else None,
                crs=CRS.from_epsg(int(self.params["source_crs"]))
                if has_geometry and self.params.get("source_crs") is not None
                else None,
                provenance={
                    "source": "read.excel",
                    "path": str(self.params["path"]),
                },
            )
        }

    # -- execution --------------------------------------------------------
    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        schema = self.infer_schema({})["out"]
        path = str(self.params["path"]).replace("\\", "/")

        backend = DuckDBBackend.create()
        con = backend.connection
        con.execute("INSTALL excel")
        con.execute("LOAD excel")

        wkt_field = self.params.get("geometry_wkt_field")
        x_field = self.params.get("x_field")
        y_field = self.params.get("y_field")

        # Same header decision the peek made, so infer_schema and run agree.
        source = f"read_xlsx({sql_lit(path)}, {xlsx_read_options(path)})"
        if wkt_field:
            con.execute("INSTALL spatial")
            con.execute("LOAD spatial")
            sql = (
                f"SELECT *, ST_GeomFromText(CAST({quote_ident(str(wkt_field))} AS VARCHAR)) "
                f"AS {quote_ident(GEOMETRY_FIELD)} FROM {source}"
            )
        elif x_field and y_field:
            con.execute("INSTALL spatial")
            con.execute("LOAD spatial")
            sql = (
                f"SELECT *, ST_Point("
                f"CAST({quote_ident(str(x_field))} AS DOUBLE), "
                f"CAST({quote_ident(str(y_field))} AS DOUBLE)"
                f") AS {quote_ident(GEOMETRY_FIELD)} FROM {source}"
            )
        else:
            sql = f"SELECT * FROM {source}"

        try:
            relation = con.sql(sql)
        except Exception as exc:
            raise SchemaError(
                f"Could not read {path}: {exc}",
                field="path",
                hint="Check the workbook's columns and values: every cell in a "
                "column must hold the same kind of data, or cast the column in "
                "attribute.manage before writing it out.",
            ) from exc
        table = FeatureTable(
            relation=relation,
            schema=schema,
            connection=con,
            crs=schema.crs,
            geometry_field=schema.geometry_field,
            backend=backend,
        )
        logger.info("Read %d rows from %s", table.count(), path)
        return {"out": table}
