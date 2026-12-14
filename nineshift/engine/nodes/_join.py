"""Shared plumbing for joins - two tables in, one table out.

A join is the first node shape in the catalog with *two* input ports instead of
one: a **left** table (the rows being enriched / kept) and a **right** table
(the reference being matched against). Everything the join types share lives
here so each concrete join is only its matching logic:

* ``infer_schema`` requires *both* ports, validates each, and asks the subclass
  for the match expression (so a bad config fails live in the UI).
* ``run`` registers both relations, builds the ``JOIN ... ON`` from the subclass
  expression, and wraps the result with the left table's connection and the
  join's own output schema.

The output keeps **every left column** (including the left geometry) and adds the
right table's *attribute* columns. The right geometry is dropped - a join
enriches the left rows; it does not swap the geometry they carry. A right
column whose name already exists on the left is prefixed ``right_`` so nothing
collides and no data is silently lost.
"""

from __future__ import annotations

import logging
import uuid
from typing import ClassVar

from nineshift.engine.model import FeatureTable
from nineshift.engine.node import Node, PortSpec
from nineshift.engine.nodes._sql import quote_ident
from nineshift.engine.schema import FieldDef, Schema, SchemaError

__all__ = ["JoinNode"]

logger = logging.getLogger(__name__)

# Prefixed onto a right-hand column name that would otherwise collide with the
# left table's columns.
RIGHT_PREFIX = "right_"


class JoinNode(Node):
    """Base class for two-input joins (left + right -> out)."""

    input_ports: ClassVar[dict[str, PortSpec]] = {
        "left": PortSpec("left", "Left", geometry=True),
        "right": PortSpec("right", "Right", geometry=True),
    }
    output_ports: ClassVar[dict[str, PortSpec]] = {
        "out": PortSpec("out", "Joined", geometry=True)
    }

    # -- helpers shared by subclasses ------------------------------------
    def _input_schemas(self, input_schemas: dict[str, Schema]) -> tuple[Schema, Schema]:
        """Both input schemas, or a hinted error naming the missing port."""
        for port in ("left", "right"):
            if port not in input_schemas:
                raise SchemaError(
                    f"{self.display_name} needs two inputs, but the {port!r} "
                    "port is not connected",
                    hint=f"Connect a table to this node's {port} input port.",
                )
        return input_schemas["left"], input_schemas["right"]

    def _on(self, left: Schema, right: Schema) -> str:
        """The DuckDB boolean SQL that pairs a left row ``l`` with a right row ``r``."""
        raise NotImplementedError

    def _join_keyword(self) -> str:
        """The SQL join keyword: ``JOIN`` (inner) by default, ``LEFT JOIN`` override."""
        return "JOIN"

    def _right_output_name(self, name: str, left: Schema) -> str:
        """The output column name for a right column, prefixed on collision."""
        return RIGHT_PREFIX + name if left.has_field(name) else name

    def _kept_right_fields(self, right: Schema, left: Schema) -> list[FieldDef]:
        """The right table's attribute columns (geometry dropped), renamed safe."""
        kept: list[FieldDef] = []
        for f in right.fields:
            if f.name == right.geometry_field:
                continue
            kept.append(
                FieldDef(
                    name=self._right_output_name(f.name, left),
                    type=f.type,
                    nullable=True,
                    crs=f.crs,
                )
            )
        return kept

    def _select_list(self, left: Schema, right: Schema) -> str:
        """The SELECT list: all left columns, then aliased right attribute columns."""
        parts = ["l.*"]
        for f in right.fields:
            if f.name == right.geometry_field:
                continue
            out_name = self._right_output_name(f.name, left)
            parts.append(f"r.{quote_ident(f.name)} AS {quote_ident(out_name)}")
        return ", ".join(parts)

    def _join_schema(self, left: Schema, right: Schema) -> Schema:
        """The joined output schema: left columns (and geometry) + right attributes."""
        fields = tuple(left.fields) + tuple(self._kept_right_fields(right, left))
        return Schema(
            fields=fields,
            geometry_field=left.geometry_field,
            crs=left.crs,
            row_count=None,
            provenance={**left.provenance, "source": self.type_id},
        )

    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        left, right = self._input_schemas(input_schemas)
        # Validate the match expression now so a bad config fails live in the UI.
        self._on(left, right)
        return {"out": self._join_schema(left, right)}

    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        left = inputs["left"]
        right = inputs["right"]
        out_schema = self.infer_schema({"left": left.schema, "right": right.schema})["out"]
        on = self._on(left.schema, right.schema)
        select_list = self._select_list(left.schema, right.schema)

        # Both relations must live on the connection the SQL runs on (the left's).
        # Readers each open their own connection, so the two inputs of a join can
        # arrive on different ones - a situation no single-input node ever hits.
        # When they differ, register an Arrow snapshot of the right side on the
        # left's connection; the right (the lookup) is the side worth materializing.
        #
        # Neither view is dropped: the output relation is lazy and refers to both
        # by name, so dropping either would leave it dangling downstream. They
        # live until the shared connection closes at the end of the run, exactly
        # like :func:`nineshift.engine.model.registered`.
        left_alias = f"_nineshift_join_l_{uuid.uuid4().hex[:8]}"
        right_alias = f"_nineshift_join_r_{uuid.uuid4().hex[:8]}"
        left.connection.register(left_alias, left.relation)
        if right.connection is left.connection:
            right.connection.register(right_alias, right.relation)
        else:
            # to_arrow_table() (not arrow()) materializes a reusable snapshot -
            # arrow() hands back a single-use RecordBatchReader that a second
            # scan of the output would find already consumed.
            left.connection.register(right_alias, right.relation.to_arrow_table())
        rel = left.sql(
            f"SELECT {select_list} FROM {left_alias} AS l "
            f"{self._join_keyword()} {right_alias} AS r ON {on}"
        )
        return {
            "out": FeatureTable(
                relation=rel,
                schema=out_schema,
                connection=left.connection,
                crs=out_schema.crs,
                geometry_field=out_schema.geometry_field,
                provenance={"source": self.type_id},
            )
        }

    # -- small helpers for subclasses ------------------------------------
    @staticmethod
    def _col(name: str) -> str:
        return quote_ident(name)
