"""``write.geoparquet`` - write a GeoParquet file.

DuckDB's Parquet writer emits GeoParquet 1.0 ``geo`` metadata with a ``bbox``,
but **omits the ``crs`` member**. On read, that absence is read as "WGS 84
longitude/latitude" (``OGC:CRS84``), so a UTM layer would come back labelled as
lon/lat while still holding metres - a silent mislabel, not a visible error.

So this writer does the ``COPY`` and then rewrites just the ``geo`` metadata to
add the CRS as PROJJSON (readable back as the right EPSG, and understood by
QGIS/ArcGIS). The rewrite is a single ``pyarrow`` metadata replacement - the
geometry stays WKB, untouched.

``target_crs`` is honoured: the reprojected table is what gets written.
"""

from __future__ import annotations

import json
import logging
from typing import Any, ClassVar

import pyarrow.parquet as pq
import pyproj

from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes._writer import VectorWriter
from nineshift.engine.schema import CRS

__all__ = ["WriteGeoparquet"]

logger = logging.getLogger(__name__)


class WriteGeoparquet(VectorWriter):
    type_id = "write.geoparquet"
    display_name = "Write GeoParquet"
    category = "output"
    description = "Write the table to GeoParquet, optionally reprojecting."
    file_hint = "a .parquet path"
    output_extensions: ClassVar[tuple[str, ...]] = (".parquet", ".geoparquet", ".pq")
    output_default_extension: ClassVar[str] = ".parquet"

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": cls._output_properties(),
            "required": ["path"],
            "additionalProperties": False,
        }

    def _write(self, src: FeatureTable, relation_sql: str, out_crs: CRS | None) -> None:
        """``COPY`` to Parquet, then inject the CRS into the ``geo`` metadata."""
        written = self._copy(src, relation_sql, ["FORMAT PARQUET"])
        if out_crs is None or src.geometry_field is None:
            return
        _inject_geoparquet_crs(written, src.geometry_field, out_crs)


def _inject_geoparquet_crs(path: str, geometry_column: str, crs: CRS) -> None:
    """Rewrite the ``geo`` key/value metadata so it carries a PROJJSON CRS.

    Reads the table with pyarrow (geometry is WKB by the time it reaches
    Parquet), replaces the schema metadata, and writes the file back. Nothing
    else about the file changes.
    """
    table = pq.read_table(path)
    metadata = _schema_metadata(table)
    geo = json.loads(metadata.get("geo", "{}")) if metadata else {}
    columns = geo.setdefault("columns", {})
    spec = columns.setdefault(geometry_column, {})
    spec["encoding"] = "WKB"
    geo.setdefault("version", "1.0.0")
    geo.setdefault("primary_column", geometry_column)

    epsg = crs.to_epsg()
    if epsg is not None:
        spec["crs"] = json.loads(pyproj.CRS.from_epsg(epsg).to_json())
    elif crs.wkt:
        spec["crs"] = pyproj.CRS.from_wkt(crs.wkt).to_json_dict()

    updated = {**(metadata or {})}
    updated["geo"] = json.dumps(geo).encode("utf-8")
    pq.write_table(table.replace_schema_metadata(updated), path)
    logger.debug("GeoParquet CRS injected into %s", path)


def _schema_metadata(table: Any) -> dict[str, bytes] | None:
    """``table.schema.metadata`` as a str->bytes dict (pyarrow returns bytes keys)."""
    raw = table.schema.metadata
    if not raw:
        return None
    return {k.decode() if isinstance(k, bytes) else str(k): v for k, v in raw.items()}
