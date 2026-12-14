"""``read.geoparquet`` - read a GeoParquet file (``.parquet``).

GDAL in this DuckDB build has no Parquet driver, so ``ST_Read`` cannot open a
GeoParquet at all. DuckDB's native ``read_parquet`` reads it directly and, when
the ``geo`` metadata names a CRS, reports the column as
``GEOMETRY('EPSG:26915')`` - the real CRS, not a guess. Reading the ``geo``
metadata for the CRS keeps that explicit rather than relying on DuckDB's label.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any, ClassVar

from nineshift.engine.model import FeatureTable
from nineshift.engine.node import Node, PortSpec
from nineshift.engine.nodes._sql import sql_lit
from nineshift.engine.peek_cache import connect_with_spatial, crs_from_type
from nineshift.engine.schema import CRS, FieldDef, FieldType, Schema, SchemaError

__all__ = ["ReadGeoparquet"]

logger = logging.getLogger(__name__)

GEOMETRY_FIELD = "geometry"

# path -> (signature, (fields, geometry_field, crs))
_ReadEntry = tuple[tuple[FieldDef, ...], str | None, CRS | None]
_READ_CACHE: dict[str, tuple[tuple[float, int], _ReadEntry]] = {}


class ReadGeoparquet(Node):
    type_id = "read.geoparquet"
    display_name = "Read GeoParquet"
    category = "input"
    description = "Read a GeoParquet file (.parquet) with its CRS."
    input_ports: ClassVar[dict[str, PortSpec]] = {}
    output_ports: ClassVar[dict[str, PortSpec]] = {
        "out": PortSpec("out", "Features", geometry=True)
    }

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "Path to the .parquet file."}},
            "required": ["path"],
            "additionalProperties": False,
        }

    # -- helpers ----------------------------------------------------------
    def _shape(self) -> tuple[tuple[FieldDef, ...], str | None, CRS | None]:
        path = str(self.params["path"])
        if not os.path.exists(path):
            raise SchemaError(
                f"File not found: {path}",
                field="path",
                hint="Choose an existing .parquet file.",
            )
        stat = os.stat(path)
        signature = (stat.st_mtime, stat.st_size)
        cached = _READ_CACHE.get(path)
        if cached is not None and cached[0] == signature:
            return cached[1]

        con = connect_with_spatial()
        try:
            describe = con.execute(
                f"DESCRIBE SELECT * FROM read_parquet({sql_lit(_win(path))})"
            )
            rows = describe.fetchall()
        finally:
            con.close()

        geometry_field: str | None = None
        crs: CRS | None = None
        fields: list[FieldDef] = []
        for row in rows:
            name, type_name = str(row[0]), str(row[1])
            upper = type_name.upper()
            is_geom = "GEOMETRY" in upper or (name == GEOMETRY_FIELD and "BLOB" in upper)
            if is_geom:
                geometry_field = name
                crs = crs_from_type(type_name)
                if crs is None:
                    crs = _crs_from_geo_metadata(path, name)
                fields.append(FieldDef(name=name, type=FieldType.GEOMETRY, crs=crs))
            else:
                fields.append(FieldDef(name=name, type=FieldType.from_duckdb(type_name)))

        if not fields:
            raise SchemaError(
                f"No columns found in {path}",
                field="path",
                hint="Choose a .parquet file with at least one column.",
            )
        shape = (tuple(fields), geometry_field, crs)
        _READ_CACHE[path] = (signature, shape)
        return shape

    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        fields, geometry_field, crs = self._shape()
        return {
            "out": Schema(
                fields=fields,
                geometry_field=geometry_field,
                crs=crs,
                provenance={"source": "read.geoparquet", "path": str(self.params["path"])},
            )
        }

    # -- execution --------------------------------------------------------
    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        schema = self.infer_schema({})["out"]
        path = _win(str(self.params["path"]))
        con = connect_with_spatial()
        relation = con.sql(f"SELECT * FROM read_parquet({sql_lit(path)})")
        table = FeatureTable(
            relation=relation,
            schema=schema,
            connection=con,
            crs=schema.crs,
            geometry_field=schema.geometry_field,
        )
        logger.info("Read %d rows from %s", table.count(), path)
        return {"out": table}


def _crs_from_geo_metadata(path: str, column: str) -> CRS | None:
    """Read the ``geo`` metadata's ``crs`` member, if it carries one.

    DuckDB's own writer omits it (leaving the reader to assume WGS 84), so this
    is the honest source of a GeoParquet's CRS.
    """
    con = connect_with_spatial()
    try:
        rows = con.execute(
            "SELECT key, value FROM parquet_kv_metadata(?)", [_win(path)]
        ).fetchall()
    except Exception as exc:  # noqa: BLE001 - metadata is best-effort
        logger.debug("could not read parquet metadata for %s: %s", path, exc)
        return None
    finally:
        con.close()

    for key, value in rows:
        if key != b"geo":
            continue
        try:
            geo = json.loads(value)
            spec = geo.get("columns", {}).get(column, {})
            crs_json = spec.get("crs")
        except (ValueError, TypeError):
            return None
        if not crs_json:
            return None
        if isinstance(crs_json, str):  # a PROJJSON string
            try:
                crs_json = json.loads(crs_json)
            except ValueError:
                return None
        epsg = (crs_json.get("id") or {}).get("code") if isinstance(crs_json, dict) else None
        if epsg is not None:
            return CRS.from_epsg(int(epsg))
        return None
    return None


def _win(path: str) -> str:
    return str(path).replace("\\", "/")
