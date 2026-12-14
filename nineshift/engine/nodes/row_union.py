"""``row.union`` - stack several same-shaped tables into one (bulk inputs).

Fan-in counterpart to the single-table transforms: every input must carry
the same fields (by name) with the same logical types and the same geometry
column, so the wizard can accept several files/URLs for one layer and union
them before mapping. Mismatches are refused with the differing field named -
silent column drops would corrupt a delivery.
"""

from __future__ import annotations

from typing import Any, ClassVar

from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.node import Node, PortSpec
from nineshift.engine.nodes._sql import quote_ident
from nineshift.engine.schema import Schema, SchemaError

__all__ = ["RowUnion"]


def _ordered_values(items: dict[str, Any]) -> list[Any]:
    """Values ordered by fan-in port index (rows_0, rows_1, …) when named."""

    def key(port: str) -> int:
        suffix = port.rsplit("_", 1)[-1]
        return int(suffix) if suffix.isdigit() else 0

    return [items[p] for p in sorted(items, key=key)]


class RowUnion(Node):
    type_id = "row.union"
    display_name = "Union Rows"
    category = "transform"
    description = (
        "Stack two or more tables with identical fields into one table "
        "(bulk inputs for one layer, up to four sources). All inputs must "
        "share fields, types, geometry column, and CRS."
    )
    # The executor keys one table per port name, so fan-in uses numbered
    # optional ports instead of a single multi-connection port.
    input_ports: ClassVar[dict[str, PortSpec]] = {
        f"rows_{i}": PortSpec(f"rows_{i}", f"Rows {i + 1}", optional=True)
        for i in range(4)
    }
    output_ports: ClassVar[dict[str, PortSpec]] = {
        "out": PortSpec("out", "Rows", geometry=True)
    }

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {"type": "object", "properties": {}, "additionalProperties": False}

    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        if not input_schemas:
            raise SchemaError(
                "Union Rows needs at least one input",
                hint="Connect one or more reader nodes to a Rows input.",
            )
        schemas = _ordered_values(input_schemas)
        first = schemas[0]
        first_names = first.field_names()
        for other in schemas[1:]:
            names = other.field_names()
            if names != first_names:
                only_first = [n for n in first_names if n not in names]
                only_other = [n for n in names if n not in first_names]
                detail = []
                if only_first:
                    detail.append("missing: " + ", ".join(only_first))
                if only_other:
                    detail.append("extra: " + ", ".join(only_other))
                if not detail:
                    detail.append("same fields but different order")
                raise SchemaError(
                    "Union inputs do not have identical fields (" + "; ".join(detail) + ")",
                    hint="Union only tables with the same columns in the same order.",
                )
            for a, b in zip(first.fields, other.fields, strict=True):
                if a.type is not b.type:
                    raise SchemaError(
                        f"Field {a.name!r} has type {a.type.value} in one input "
                        f"and {b.type.value} in another",
                        hint="Cast the columns to the same type before unioning.",
                    )
            if other.geometry_field != first.geometry_field:
                raise SchemaError(
                    "Union inputs disagree on the geometry column",
                    hint="Give every input the same geometry column name (or none).",
                )
            if (
                first.crs is not None
                and other.crs is not None
                and not first.crs.is_equal(other.crs)
            ):
                raise SchemaError(
                    "Union inputs have different CRS values",
                    hint="Reproject all inputs to one CRS before unioning.",
                )
        total = sum(s.row_count or 0 for s in schemas) or None
        out = Schema(
            fields=first.fields,
            geometry_field=first.geometry_field,
            crs=first.crs,
            row_count=total,
            provenance={**first.provenance, "source": self.type_id},
        )
        return {"out": out}

    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        if not inputs:
            raise SchemaError(
                "Union Rows needs at least one input",
                hint="Connect one or more reader nodes to the Rows input.",
            )
        tables = _ordered_values(inputs)
        out_schema = self.infer_schema({k: t.schema for k, t in inputs.items()})["out"]
        first = tables[0]
        engine = first.engine
        named = {f"in{i}": t for i, t in enumerate(tables)}
        with registered(named) as aliases:
            selects: list[str] = []
            for port, table in named.items():
                projections = []
                for field in first.schema.fields:
                    real = table.schema.get_field(field.name)
                    assert real is not None  # infer_schema checked
                    projections.append(
                        engine.cast_to(quote_ident(real.name), field.type.value)
                        + f" AS {quote_ident(field.name)}"
                    )
                selects.append(f"SELECT {', '.join(projections)} FROM {aliases[port]}")
            rel = first.sql(" UNION ALL ".join(selects))
        return {
            "out": FeatureTable(
                relation=rel,
                schema=out_schema,
                connection=first.connection,
                crs=out_schema.crs,
                geometry_field=out_schema.geometry_field,
                backend=first.backend,
            )
        }
