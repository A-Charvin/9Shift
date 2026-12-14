"""Shared plumbing for the spatial readers.

Every GDAL-backed reader has the same shape:

1. ``infer_schema`` peeks the file's layer (a cached metadata query), so
   building a graph is free and never reads rows.
2. ``run`` asks GDAL for the layer through ``ST_Read``, then renames GDAL's
   ``geom`` column to the contract's ``geometry`` name and projects the columns
   the peek promised.

Two GDAL behaviours drive the design here:

* **``ST_Read`` always names the geometry column ``geom``**, whatever the
  source called it (and whatever we called it when we wrote it). Downstream
  nodes address geometry as ``geometry``, so the rename happens in exactly one
  place rather than in every node.
* **A second ``COPY`` into an existing GeoPackage replaces the layer** rather
  than adding to it, so ``read.gpkg`` defaults to the first layer and lets the
  user name another.

Both are documented in ``DECISIONS.md``.
"""

from __future__ import annotations

import logging
import os
from typing import Any, ClassVar

from nineshift.backends.duckdb_backend import DuckDBBackend
from nineshift.engine.model import FeatureTable
from nineshift.engine.node import Node, PortSpec
from nineshift.engine.peek_cache import list_layers, peek_vector
from nineshift.engine.schema import CRS, FieldDef, FieldType, Schema, SchemaError

__all__ = ["VectorReader", "geometry_column_name", "read_vector_relation"]

logger = logging.getLogger(__name__)

#: The geometry column name the contract uses on every port.
GEOMETRY_FIELD = "geometry"

#: GDAL's synthetic row-id column. The driver names it differently - ``fid``
#: for GeoPackage, ``OGC_FID`` for Shapefile and GeoJSON - so every spelling is
#: dropped on read. It is a file-level row id, not data, and re-writing it
#: collides with the target format's own FID.
FID_FIELDS = ("fid", "OGC_FID")


class VectorReader(Node):
    """Base class for GDAL-backed readers.

    Subclasses set ``type_id``/``display_name``/``description`` and
    ``file_hint`` (used in error messages); the two contract halves live here.
    """

    input_ports: ClassVar[dict[str, PortSpec]] = {}
    output_ports: ClassVar[dict[str, PortSpec]] = {
        "out": PortSpec("out", "Features", geometry=True)
    }

    #: Shown in "did you mean"-style hints, e.g. "a .gpkg file".
    file_hint: ClassVar[str] = "a spatial file"

    # -- schema -----------------------------------------------------------
    def _peek(self) -> Any:
        path = str(self.params["path"])
        layer = self.params.get("layer") or None
        if not os.path.exists(path):
            raise SchemaError(
                f"File not found: {path}",
                field="path",
                hint=f"Choose an existing {self.file_hint}.",
            )
        try:
            return peek_vector(path, layer=layer)
        except ValueError as exc:
            raise SchemaError(
                f"Could not read {path}: {exc}",
                field="layer",
                hint=self._layer_hint(path),
            ) from exc

    def _layer_hint(self, path: str) -> str:
        """Explain how to fix a layer problem, listing the layers that exist."""
        try:
            names = list_layers(path)
        except Exception:  # noqa: BLE001 - a hint must never itself raise
            return f"Check that {path} is a readable spatial file."
        if not names:
            return f"No layers found in {path}."
        return "Available layers: " + ", ".join(names)

    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        peek = self._peek()
        fields = tuple(
            _with_contract_geometry(f, peek.geometry_field, peek.crs) for f in peek.fields
        )
        schema = Schema(
            fields=fields,
            geometry_field=GEOMETRY_FIELD if peek.geometry_field else None,
            crs=peek.crs,
            provenance={
                "source": self.type_id,
                "path": str(self.params["path"]),
                "layer": peek.layer,
            },
        )
        return {"out": schema}

    # -- execution --------------------------------------------------------
    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        schema = self.infer_schema({})["out"]
        backend = DuckDBBackend.create()
        con = backend.connection
        relation = read_vector_relation(
            con, str(self.params["path"]), layer=self.params.get("layer") or None
        )
        table = FeatureTable(
            relation=relation,
            schema=schema,
            connection=con,
            crs=schema.crs,
            geometry_field=schema.geometry_field,
            provenance=dict(schema.provenance),
            backend=backend,
        )
        logger.info("Read %d rows from %s", table.count(), schema.provenance.get("path"))
        return {"out": table}


def _with_contract_geometry(field: FieldDef, geometry_field: str, crs: CRS | None) -> FieldDef:
    """Rename GDAL's ``geom`` to the contract's ``geometry`` and attach the CRS."""
    if field.name != geometry_field:
        return field
    return FieldDef(
        name=GEOMETRY_FIELD,
        type=FieldType.GEOMETRY,
        nullable=field.nullable,
        crs=crs if crs is not None else field.crs,
    )


def geometry_column_name(relation: Any) -> str:
    """The name of the GEOMETRY-typed column in ``relation``."""
    for name, type_name in zip(relation.columns, relation.types, strict=True):
        if "GEOMETRY" in str(type_name).upper():
            return str(name)
    raise SchemaError(
        "That file has no geometry column",
        hint="Choose a layer that contains features with geometry.",
    )


def read_vector_relation(
    con: Any,
    path: str,
    *,
    layer: str | None = None,
) -> Any:
    """``ST_Read`` ``path`` and project it to contract column names.

    Returns a lazy relation whose geometry column is ``geometry``, so every
    downstream node can rely on one name. GDAL's synthetic ``fid`` column is
    dropped: it is a file-level row id, not data, and re-writing it collides
    with the target format's own FID.
    """
    path = str(path).replace("\\", "/")
    clause = f"ST_Read('{_escape(path)}'"
    if layer:
        clause += f", layer='{_escape(str(layer))}'"
    clause += ")"
    source = con.sql(f"SELECT * FROM {clause}")
    columns = [str(c) for c in source.columns]
    # A layer may legitimately hold no geometry at all (an attribute-only
    # GeoPackage/GeoJSON written by a GDAL writer, say). infer_schema already
    # reports geometry_field=None for those; reading must honour the same
    # contract instead of failing - only the rename is skipped.
    try:
        geom_actual: str | None = geometry_column_name(source)
    except SchemaError:
        geom_actual = None
    fid_columns = [name for name in FID_FIELDS if name in columns]

    # RENAME, not REPLACE: REPLACE substitutes an expression for a column, so
    # its target must already exist. RENAME is the one that relabels "geom".
    # EXCLUDE has to come first - DuckDB rejects it after RENAME.
    exclude = f" EXCLUDE ({', '.join(fid_columns)})" if fid_columns else ""
    rename = (
        f' RENAME ("{_escape_ident(geom_actual)}" AS "{GEOMETRY_FIELD}")'
        if geom_actual is not None and geom_actual != GEOMETRY_FIELD
        else ""
    )
    if not rename and not exclude:
        return source
    return con.sql(f"SELECT *{exclude}{rename} FROM {clause}")


def _escape(text: str) -> str:
    return text.replace("'", "''")


def _escape_ident(name: str) -> str:
    return name.replace('"', '""')
