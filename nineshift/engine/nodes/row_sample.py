"""``row.sample`` - take a random sample of rows.

Sampling is how a big extract becomes something a person can look at, and the
one thing that makes a sample reproducible is the seed. Give the same seed and
the same input and the sample is identical, which is what makes a sample usable
in a test or a report that has to be reissued.

Ask for either a row count or a percentage, never both. The output schema keeps
the input's columns and CRS but declares no row count, because a sample's size
is only known once it has run.
"""

from __future__ import annotations

import logging
from typing import Any

from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.nodes._sql import quote_ident
from nineshift.engine.nodes._transform import TransformNode
from nineshift.engine.schema import Schema, SchemaError

__all__ = ["RowSample"]

logger = logging.getLogger(__name__)


class RowSample(TransformNode):
    type_id = "row.sample"
    display_name = "Sample Rows"
    category = "transform"
    description = "Take a reproducible random sample of rows."

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "count": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Take this many rows.",
                },
                "percent": {
                    "type": "number",
                    "minimum": 0,
                    "maximum": 100,
                    "description": "Take this percentage of the rows.",
                },
                "seed": {
                    "type": "integer",
                    "description": "Same seed, same sample.",
                },
            },
            "additionalProperties": False,
        }

    # -- schema -----------------------------------------------------------
    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)
        self._require_one_size()
        return {
            "out": Schema(
                fields=in_schema.fields,
                geometry_field=in_schema.geometry_field,
                crs=in_schema.crs,
                row_count=None,  # a sample's size is only known after the run
                provenance={**in_schema.provenance, "source": self.type_id},
            )
        }

    def _require_one_size(self) -> None:
        has_count = self.params.get("count") is not None
        has_percent = self.params.get("percent") is not None
        if has_count and has_percent:
            raise SchemaError(
                "Give either a row count or a percentage, not both",
                field="count",
                hint="Clear one of the two settings.",
            )
        if not has_count and not has_percent:
            raise SchemaError(
                "No sample size was given",
                field="count",
                hint="Set a row count or a percentage.",
            )

    # -- execution --------------------------------------------------------
    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        src = inputs["in"]
        schema = self.infer_schema({"in": src.schema})["out"]
        names = src.schema.field_names()
        seed = self.params.get("seed")

        with registered({"in": src}) as aliases:
            if seed is None:
                # No seed asked for: let the engine pick the rows.
                if self.params.get("count") is not None:
                    size = f"{int(self.params['count'])} ROWS"
                else:
                    size = f"{float(self.params['percent'])} PERCENT"
                rel = src.sql(
                    f"SELECT * FROM ({aliases['in']}) AS t USING SAMPLE {size}"
                )
            else:
                rel = self._seeded(src, aliases["in"], names, int(seed))
        return {"out": self._table(src, rel, schema=schema)}

    def _seeded(
        self, src: FeatureTable, alias: str, names: list[str], seed: int
    ) -> Any:
        """A reproducible sample: order by a hash of the row number and seed.

        DuckDB 2.0 has no SEED clause on the sample clause, so reproducibility
        is had by ranking the rows and taking the lowest hashes. The same input
        order and the same seed give the same rows.
        """
        rank = "_nineshift_rank"
        inner = f"SELECT *, row_number() OVER () AS {rank} FROM ({alias}) AS t"
        if self.params.get("count") is not None:
            limit = str(int(self.params["count"]))
        else:
            total = src.sql(f"SELECT count(*) FROM ({inner})").fetchall()[0][0]
            limit = str(int(int(total) * float(self.params["percent"]) / 100))
        projection = ", ".join(quote_ident(n) for n in names)
        return src.sql(
            f"SELECT {projection} FROM ({inner}) "
            f"ORDER BY hash({rank}, {seed!r}) LIMIT {limit}"
        )
