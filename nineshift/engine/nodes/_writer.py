"""Shared plumbing for the writers.

Every writer is a thin wrapper over DuckDB's GDAL ``COPY``:

* **GeoJSON / FlatGeobuf / Shapefile / GeoJSONL** go through
  ``COPY ... WITH (FORMAT GDAL, DRIVER ...)``, which also writes the CRS into
  the file (a ``crs`` member, a ``.prj``, an FGB header) so the CRS survives a
  round trip.
* **CSV** is written as a plain table with geometry as WKT text, because a
  delimited file cannot carry a typed geometry column. A downstream reader can
  rebuild geometry from that column with ``ST_GeomFromText``.

Reprojection, when asked for, is one ``ST_Transform`` in SQL over a registered
alias of the input relation - the same pattern ``write.geopackage`` uses, lifted
here so all five writers share it.
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
import uuid
from typing import Any, ClassVar

from nineshift.engine.model import FeatureTable, load_spatial
from nineshift.engine.ng911_schema_data import ca_fields
from nineshift.engine.ng911_schema_patch import append_layer, prepare_nena_target
from nineshift.engine.node import Node, PortSpec
from nineshift.engine.nodes._sql import quote_ident
from nineshift.engine.paths import is_under_outputs_root, outputs_root
from nineshift.engine.schema import CRS, FieldType, Schema, SchemaError

__all__ = ["VectorWriter"]

logger = logging.getLogger(__name__)


class VectorWriter(Node):
    """Base class for GDAL-backed writers.

    Subclasses set ``type_id``/``display_name``/``description``,
    ``default_driver`` (the GDAL driver name) and ``file_hint``.
    """

    input_ports: ClassVar[dict[str, PortSpec]] = {
        "in": PortSpec("in", "Rows", geometry=True)
    }
    output_ports: ClassVar[dict[str, PortSpec]] = {
        "out": PortSpec("out", "Rows", geometry=True)
    }

    default_driver: ClassVar[str] = ""
    file_hint: ClassVar[str] = "a file path"
    #: File endings the format uses (lowercase, with dot). The first is
    #: the default appended when the user types none. Empty means no
    #: opinion (checks skipped), for hypothetical future writers.
    output_extensions: ClassVar[tuple[str, ...]] = ()
    output_default_extension: ClassVar[str] = ""
    #: A writer that can emit a plain attribute table (no geometry) sets this, so
    #: the base class does not reject a geometry-less input. CSV is the case: a
    #: delimited file has no typed geometry, so an attribute-only table is valid.
    requires_geometry: ClassVar[bool] = True

    # -- params -----------------------------------------------------------
    @classmethod
    def _output_properties(cls) -> dict[str, Any]:
        path_prop: dict[str, Any] = {
            "type": "string",
            "description": "Output file path.",
            # Declared (not shimmed): the inspector must know this is a SAVE
            # destination with known endings, not a file to open.
            "x-widget": "output-path",
        }
        if cls.output_extensions:
            path_prop["x-extensions"] = list(cls.output_extensions)
        return {
            "path": path_prop,
            "target_crs": {
                "type": "integer",
                "description": "EPSG code to reproject to before writing.",
            },
        }

    # -- helpers ----------------------------------------------------------
    def _resolve_output_path(self, raw: str) -> str:
        """The absolute file ``raw`` will be written to.

        An absolute path is used as given. A relative one is saved under the
        app outputs folder (``~/9Shift/Outputs``), never the server working
        directory -- a bare ``out.geojson`` landing in the repo was a
        recurring surprise. A missing ending is completed with the default
        for this writer so name and content agree.
        """
        path = str(raw)
        if not os.path.isabs(path):
            path = os.path.join(outputs_root(), path)
        path = os.path.abspath(path)
        if self.output_default_extension and not os.path.splitext(path)[1]:
            path += self.output_default_extension
        return path

    def _path_problem(self) -> SchemaError | None:
        """Why the configured output path cannot be written, if known yet.

        Checked during inference so the inspector flags the node before a
        run, not during it. A missing ending is not a problem (completed at
        write time) and neither is a folder inside the outputs area (created
        at write time); anything else must already exist.
        """
        raw = self.params.get("path")
        if not isinstance(raw, str) or not raw.strip() or "${" in raw:
            return None
        ext = os.path.splitext(raw)[1].lower()
        if ext and self.output_extensions and ext not in self.output_extensions:
            return SchemaError(
                f"This writer saves {', '.join(self.output_extensions)} files, "
                f"but the path ends in '{ext}'.",
                field="path",
                hint="Use "
                + " or ".join(self.output_extensions)
                + " so the file opens in the right tool.",
            )
        parent = os.path.dirname(self._resolve_output_path(raw))
        if (
            parent
            and not os.path.isdir(parent)
            and not is_under_outputs_root(parent)
        ):
            return SchemaError(
                f"Output folder '{parent}' does not exist.",
                field="path",
                hint="Create it first: open Browse... and use New folder, "
                "or fix the folder part of the path.",
            )
        return None

    def _output_crs(self, in_schema: Schema) -> tuple[CRS | None, bool]:
        """Return ``(output_crs, needs_reproject)`` for this node."""
        target = self.params.get("target_crs")
        if target is None:
            return in_schema.crs, False
        target_crs = CRS.from_epsg(int(target))
        if in_schema.crs is None:
            return in_schema.crs, False
        if in_schema.crs.is_equal(target_crs):
            return in_schema.crs, False
        return target_crs, True

    def _prepare_output(
        self, src: FeatureTable, out_crs: CRS | None, reproject: bool
    ) -> tuple[str, str]:
        """Register the input and return ``(alias, relation_sql)`` to write.

        Reprojection is applied here so every driver inherits it. The caller
        must ``unregister`` the alias when the ``COPY`` is done.
        """
        con = src.connection
        load_spatial(con)
        alias = f"_nineshift_w_{uuid.uuid4().hex[:8]}"
        con.register(alias, src.relation)
        geom = src.geometry_field
        if reproject and geom and src.crs is not None and out_crs is not None:
            src_epsg = src.crs.to_epsg()
            tgt_epsg = out_crs.to_epsg()
            return alias, (
                f"SELECT * REPLACE ("
                f"ST_Transform({quote_ident(geom)}, 'EPSG:{src_epsg}', 'EPSG:{tgt_epsg}') "
                f"AS {quote_ident(geom)}) FROM {alias}"
            )
        return alias, f"SELECT * FROM {alias}"

    def _copy(
        self, src: FeatureTable, relation_sql: str, opts: list[str], path: str | None = None
    ) -> str:
        """``COPY (<relation_sql>) TO <path> WITH (<opts>)``."""
        if path is None:
            path = _win(self._resolve_output_path(str(self.params["path"])))
        else:
            path = _win(path)
        parent = os.path.dirname(path)
        if parent and not os.path.isdir(parent):
            if is_under_outputs_root(parent):
                # The app outputs area is managed by 9Shift itself, so
                # creating the per-flow folder here is by design, not a
                # silent surprise. User-chosen folders must exist already.
                os.makedirs(parent, exist_ok=True)
            else:
                raise SchemaError(
                    f"Output folder '{parent}' does not exist.",
                    field="path",
                    hint="Create it first: open Browse... and use New folder, "
                    "or fix the folder part of the path.",
                )
        sql = f"COPY ({relation_sql}) TO '{_sql_escape(path)}' WITH ({', '.join(opts)})"
        logger.debug("write: %s", sql)
        src.connection.execute(sql)
        return path

    def _write_nena(
        self,
        src: FeatureTable,
        relation_sql: str,
        out_crs: CRS | None,
        final_path: str,
        layer: str,
        driver: str,
        geometry_type: str | None,
    ) -> None:
        """Write a NENA layer with its exact v3 widths, domains and nullability.

        DuckDB's GDAL ``COPY`` writes values only (width 0, no domains), so the
        layer goes to a temporary GeoPackage first; the schema patch fixes the
        metadata there, and a GDAL translation - which recreates fields
        properly - moves it into the final FileGDB/GeoPackage.
        """
        parent = os.path.dirname(final_path) or "."
        if not os.path.isdir(parent):
            if not is_under_outputs_root(parent):
                raise SchemaError(
                    f"Output folder '{parent}' does not exist.",
                    field="path",
                    hint="Create it first: open Browse... and use New folder, "
                    "or fix the folder part of the path.",
                )
            os.makedirs(parent, exist_ok=True)
        tmp_dir = tempfile.mkdtemp(prefix=".nena-", dir=parent)
        try:
            tmp_gpkg = os.path.join(tmp_dir, "layer.gpkg")
            # The final schema uses the model's types; cast text sources to
            # them first (delta rows arrive all-VARCHAR) so the append can
            # write into numeric/date fields. Junk becomes NULL - the same
            # rule the builder applies.
            casts: list[str] = []
            for name, ftype, _length, _required, _domain, _rule in ca_fields(layer):
                found = src.schema.get_field(name)
                if found is None:
                    continue
                wanted = {
                    "INTEGER": "INTEGER",
                    "REAL": "DOUBLE",
                    "DATETIME": "TIMESTAMP",
                }.get(ftype.upper())
                if wanted is None or found.type in (
                    FieldType.INTEGER, FieldType.DOUBLE, FieldType.TIMESTAMP
                ):
                    continue
                casts.append(
                    f"TRY_CAST({quote_ident(found.name)} AS {wanted}) "
                    f"AS {quote_ident(found.name)}"
                )
            if casts:
                relation_sql = (
                    f"SELECT * REPLACE ({', '.join(casts)}) "
                    f"FROM ({relation_sql}) AS _typed"
                )
            opts = [
                "FORMAT GDAL",
                "DRIVER 'GPKG'",
                f"LAYER_NAME '{layer.replace(chr(39), chr(39) * 2)}'",
            ]
            if out_crs is not None:
                opts.append(f"SRS '{out_crs.authority_string()}'")
            self._copy(src, relation_sql, opts, path=tmp_gpkg)
            epsg = out_crs.to_epsg() if out_crs is not None else None
            prepare_nena_target(tmp_gpkg, layer, final_path, driver, geometry_type, epsg)
            append_layer(final_path, tmp_gpkg)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    # -- contract ---------------------------------------------------------
    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        if "in" not in input_schemas:
            raise SchemaError(
                "Write node has no input connected",
                hint="Connect an upstream node to this writer's input port.",
            )
        in_schema = input_schemas["in"]
        if in_schema.geometry_field is None and self.requires_geometry:
            # A GDAL driver with no geometry column to write invents one, and
            # every row comes out with a NULL geometry (or the write fails
            # outright, as FlatGeobuf's spatial index does). Refuse early with a
            # way forward instead.
            raise SchemaError(
                "This writer needs a geometry column, but the incoming table has none",
                field="path",
                hint=(
                    "Upstream, build geometry first - for a CSV or Excel input set "
                    "an X/Y column pair or a WKT geometry column on the reader."
                ),
            )
        problem = self._path_problem()
        if problem is not None:
            raise problem
        out_crs, reproject = self._output_crs(in_schema)
        warnings: list[str] = []
        if self.params.get("target_crs") is not None:
            if in_schema.crs is None:
                warnings.append(
                    "target_crs set but the input has no CRS; writing without reprojection."
                )
            elif reproject:
                warnings.append(f"Reprojecting from {in_schema.crs} to {out_crs} on write.")
        out_schema = Schema(
            fields=in_schema.fields,
            geometry_field=in_schema.geometry_field,
            crs=out_crs,
            row_count=in_schema.row_count,
            provenance={**in_schema.provenance, "warnings": warnings},
        )
        return {"out": out_schema}

    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        src = inputs["in"]
        out_schema = self.infer_schema({"in": src.schema})["out"]
        out_crs, reproject = self._output_crs(src.schema)

        alias, relation_sql = self._prepare_output(src, out_crs, reproject)
        try:
            self._write(src, relation_sql, out_crs)
        finally:
            src.connection.unregister(alias)

        resolved = self._resolve_output_path(str(self.params["path"]))
        logger.info("Wrote %d rows to %s", src.count(), resolved)
        return {
            "out": FeatureTable(
                relation=src.relation,
                schema=out_schema,
                connection=src.connection,
                crs=out_crs,
                geometry_field=src.geometry_field,
                provenance={"source": self.type_id, "path": resolved},
            )
        }

    def _write(self, src: FeatureTable, relation_sql: str, out_crs: CRS | None) -> None:
        """Driver-specific write. Subclasses implement."""
        raise NotImplementedError


def _win(path: str) -> str:
    return str(path).replace("\\", "/")


def _sql_escape(text: str) -> str:
    return text.replace("'", "''")
