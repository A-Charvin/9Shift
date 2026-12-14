"""``read.arcgis`` - read an ArcGIS FeatureServer/MapServer layer by URL.

Open-data Hubs (Ottawa, Kingston, Frontenac…) publish live REST services;
this reader pulls a layer directly with the REST query API (paginated
EsriJSON) instead of asking the user to download first. DuckDB's GDAL layer
cannot stream remote services in this build (verified), so rows land in a
temporary EsriJSON file that DuckDB then reads locally. Repository-scale
layers (hundreds of thousands of features) download in full unless
``max_features`` caps the pull for sampling runs.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from typing import Any, ClassVar

from nineshift.backends.duckdb_backend import DuckDBBackend
from nineshift.engine.arcgis_rest import fetch_features, layer_metadata, parse_layer_url
from nineshift.engine.model import FeatureTable
from nineshift.engine.node import Node, PortSpec
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError

__all__ = ["ReadArcGis"]

logger = logging.getLogger(__name__)

#: DuckDB's GDAL EsriJSON driver names the geometry column ``geom``.
GEOM_FIELD = "geom"


class ReadArcGis(Node):
    type_id = "read.arcgis"
    display_name = "Read ArcGIS Service (URL)"
    category = "input"
    description = (
        "Read a live ArcGIS FeatureServer/MapServer layer by URL (copy the "
        "layer URL from any Hub item's View Data Source). Optional WHERE "
        "filter; max_features caps the pull for sampling."
    )
    input_ports: ClassVar[dict[str, PortSpec]] = {}
    output_ports: ClassVar[dict[str, PortSpec]] = {
        "out": PortSpec("out", "Table", geometry=True)
    }

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "x-widget": "path",
                    "description": "Layer URL ending in the layer number, "
                    "e.g. https://…/FeatureServer/0.",
                },
                "where": {
                    "type": "string",
                    "default": "1=1",
                    "description": "Optional SQL WHERE clause for the service query.",
                },
                "max_features": {
                    "type": "integer",
                    "default": 0,
                    "description": "Cap rows pulled (0 = all). Use a small cap "
                    "for quick mapping previews.",
                },
            },
            "required": ["url"],
            "additionalProperties": False,
        }

    def _url(self) -> str:
        raw = self.params.get("url")
        if raw is None or not str(raw).strip():
            raise SchemaError(
                "Read ArcGIS Service needs a 'url'",
                field="url",
                hint="Paste the FeatureServer/MapServer layer URL (ending in /0).",
            )
        return parse_layer_url(str(raw))

    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        _ = input_schemas
        meta = layer_metadata(self._url())
        # Never schema a 'Shape' pseudo-field: the relation's geometry
        # column is GEOM_FIELD ('geom') from GDAL's EsriJSON driver.
        fields = [f for f in meta["fields"] if f.name.lower() != "shape"]
        if not any(f.name == GEOM_FIELD for f in fields):
            fields.append(FieldDef(GEOM_FIELD, FieldType.GEOMETRY, crs=meta["crs"]))
        schema = Schema(
            fields=tuple(fields),
            geometry_field=GEOM_FIELD,
            crs=meta["crs"],
            provenance={"source": self.type_id, "url": self._url()},
        )
        return {"out": schema}

    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        _ = inputs
        schema = self.infer_schema({})["out"]
        where = str(self.params.get("where") or "1=1")
        max_features = int(self.params.get("max_features") or 0)
        collection = fetch_features(self._url(), where=where, max_features=max_features)

        fd, tmp_path = tempfile.mkstemp(suffix=".json", prefix="nineshift_arcgis_")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(collection, handle)
        except BaseException:
            os.unlink(tmp_path)
            raise
        logger.info("read.arcgis: %d features via %s", len(collection["features"]), self._url())

        backend = DuckDBBackend.create()
        rel = backend.sql(f"SELECT * FROM ST_Read('{tmp_path.replace(chr(92), '/')}')")
        return {
            "out": FeatureTable(
                relation=rel,
                schema=schema,
                connection=backend.connection,
                crs=schema.crs,
                geometry_field=GEOM_FIELD,
                backend=backend,
            )
        }
