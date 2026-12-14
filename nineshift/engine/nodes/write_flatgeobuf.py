"""``write.flatgeobuf`` - write a FlatGeobuf (``.fgb``).

FlatGeobuf stores the CRS in its own header, so no sidecar is needed.

One format constraint is worth knowing: FlatGeobuf's spatial index **cannot hold
a row with no geometry** - the driver raises ``ICreateFeature: NULL geometry not
supported with spatial index`` and the whole write fails. So rows with no
geometry are dropped, and the writer says how many in a warning rather than
failing a run the user has no way to fix from here.
"""

from __future__ import annotations

import logging
from typing import Any, ClassVar

from nineshift.engine.model import FeatureTable
from nineshift.engine.nodes._sql import quote_ident
from nineshift.engine.nodes._writer import VectorWriter
from nineshift.engine.schema import CRS, Schema, SchemaError

__all__ = ["WriteFlatgeobuf"]

logger = logging.getLogger(__name__)


class WriteFlatgeobuf(VectorWriter):
    type_id = "write.flatgeobuf"
    display_name = "Write FlatGeobuf"
    category = "output"
    description = "Write the table to FlatGeobuf, optionally reprojecting."
    default_driver = "FlatGeobuf"
    file_hint = "a .fgb path"
    output_extensions: ClassVar[tuple[str, ...]] = (".fgb",)
    output_default_extension: ClassVar[str] = ".fgb"

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": cls._output_properties(),
            "required": ["path"],
            "additionalProperties": False,
        }

    def _write(self, src: FeatureTable, relation_sql: str, out_crs: CRS | None) -> None:
        geom = src.geometry_field
        if geom is not None:
            # FlatGeobuf's spatial index requires a geometry on every row, so
            # rows without one are filtered out here rather than failing the
            # whole write. The schema warns about it.
            relation_sql = (
                f"SELECT * FROM ({relation_sql}) WHERE {quote_ident(geom)} IS NOT NULL"
            )
        opts = ["FORMAT GDAL", f"DRIVER '{self.default_driver}'"]
        if out_crs is not None:
            opts.append(f"SRS '{out_crs.authority_string()}'")
        try:
            self._copy(src, relation_sql, opts)
        except SchemaError:
            raise
        except Exception as exc:
            raise SchemaError(
                f"FlatGeobuf could not be written: {exc}",
                field="path",
                hint=(
                    "FlatGeobuf cannot store rows without geometry. Filter those "
                    "rows out upstream, or write GeoPackage instead."
                ),
            ) from exc

    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        out = super().infer_schema(input_schemas)
        in_schema = input_schemas["in"]
        # The row count is unknown until run; say plainly that geometry-less
        # rows cannot be carried, so the writer's output may be shorter.
        if in_schema.geometry_field is not None:
            warnings = list(out["out"].provenance.get("warnings", []))
            warnings.append(
                "FlatGeobuf cannot store rows without geometry; those rows are left out."
            )
            out["out"] = Schema(
                fields=out["out"].fields,
                geometry_field=out["out"].geometry_field,
                crs=out["out"].crs,
                row_count=None,
                provenance={**out["out"].provenance, "warnings": warnings},
            )
        return out
