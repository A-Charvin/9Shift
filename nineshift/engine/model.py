"""``FeatureTable`` - a lazy handle over a backend relation plus its contract.

A ``FeatureTable`` is *not* an engine and holds no materialized rows. It wraps:

* a backend-specific lazy relation handle (for DuckDB, a
  ``DuckDBPyRelation``; no data moves until persisted),
* the :class:`~nineshift.backends.base.Backend` that produced it (so a table
  carries its engine with it - DuckDB today, others via the same seam),
* a :class:`~nineshift.engine.schema.Schema` (the serializable contract),
* a :class:`~nineshift.engine.schema.CRS` and geometry column name,
* source provenance metadata.

Transforms return *new* ``FeatureTable`` instances (immutable style). All nodes
in one execution share a single backend session, carried on the table so a node
can register its input relation and query against it. Persistence is a one-line
``backend.copy_to`` call.

For backward compatibility a ``FeatureTable`` still exposes ``.connection`` and
``.relation`` (the DuckDB handles) and ``.sql()`` / ``.register()`` which
delegate to the backend - so node code written against the DuckDB engine keeps
working while the seam is adopted incrementally.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from nineshift.backends.base import Backend
from nineshift.backends.duckdb_backend import DuckDBBackend
from nineshift.engine.schema import CRS, Schema

__all__ = ["FeatureTable", "load_spatial", "registered"]

logger = logging.getLogger(__name__)


def load_spatial(con: Any) -> None:
    """Install/load spatial and pin XY axis order (back-compat shim).

    Delegates to :meth:`DuckDBBackend.ensure_spatial_on` so the DuckDB setup
    lives in exactly one place. Prefer obtaining a backend via
    ``DuckDBBackend.create()`` / ``get_default_backend()`` in new code.
    """
    DuckDBBackend.ensure_spatial_on(con)


@dataclass
class FeatureTable:
    """A lazy, immutable-style handle over a backend relation."""

    relation: Any
    schema: Schema
    connection: Any
    crs: CRS | None = None
    geometry_field: str | None = None
    provenance: dict[str, Any] = field(default_factory=dict)
    backend: Backend | None = None

    def __post_init__(self) -> None:
        if self.geometry_field is None and self.schema.geometry_field is not None:
            self.geometry_field = self.schema.geometry_field
        if self.crs is None and self.schema.crs is not None:
            self.crs = self.schema.crs
        # Default to a DuckDB backend wrapping this table's connection, and keep
        # ``connection`` populated when a backend was supplied instead.
        if self.backend is None:
            self.backend = DuckDBBackend(connection=self.connection)
        elif self.connection is None:
            self.connection = getattr(self.backend, "connection", None)

    # -- backend-agnostic query ------------------------------------------
    @property
    def engine(self) -> Backend:
        """The backend that produced this table (always set after __post_init__).

        Public accessor so callers can reach backend capabilities (dialect,
        drivers, engine name) without touching private state.
        """
        return self._be()

    def _be(self) -> Backend:
        """The backend that produced this table (always set after __post_init__)."""
        if self.backend is None:  # pragma: no cover - defensive
            raise RuntimeError("FeatureTable has no backend")
        return self.backend

    def sql(self, query: str) -> Any:
        """Run ``query`` through this table's backend and return a relation."""
        return self._be().sql(query)

    def register(self, alias: str) -> None:
        """Register this table's relation under ``alias`` on its backend."""
        self._be().register(alias, self.relation)

    def unregister(self, alias: str) -> None:
        self._be().unregister(alias)

    # -- introspection ----------------------------------------------------
    def count(self) -> int:
        """Row count (runs the lazy relation)."""
        rows = self.relation.aggregate("count(*)").fetchall()
        return int(rows[0][0]) if rows else 0

    def columns(self) -> list[str]:
        return list(self.relation.columns)

    def to_arrow(self) -> Any:
        """Materialize as a ``pyarrow.Table`` (via the backend).

        The backend normalises DuckDB 2.0's ``RecordBatchReader`` to a Table, so
        callers always get a Table (preview endpoint, headless ``rows``).
        """
        return self._be().to_arrow_table(self.relation)

    # -- persistence ------------------------------------------------------
    def persist(
        self,
        path: str,
        *,
        driver: str = "GPKG",
        srs: str | None = None,
    ) -> None:
        """Write the relation to ``path`` via the backend's file/export path.

        Vector format writing is delegated to the backend (DuckDB → GDAL
        ``COPY``); 9Shift writes no format code of its own.
        """
        srs_value = srs or (self.crs.authority_string() if self.crs else None)
        self._be().copy_to(self.relation, path, driver=driver, srs=srs_value)


@contextmanager
def registered(tables: dict[str, FeatureTable]) -> Iterator[dict[str, str]]:
    """Register each input ``FeatureTable`` relation as a uniquely-named view.

    Yields ``{port: alias}`` so a node's ``run`` can write SQL like
    ``SELECT * FROM {aliases['in']} WHERE ...`` against the shared session.

    The views are intentionally **not** dropped on exit: a relation built as
    ``SELECT ... FROM <alias>`` stays lazy and keeps referring to the view by
    name, so dropping the view here would leave the node's own output relation
    dangling for the next downstream node. Views live until the owning backend
    session is closed - and there is exactly one session per execution
    (created by the reader, propagated to every downstream node), so they are
    reclaimed when the run ends. ``FeatureTable.persist`` registers and drops
    its own short-lived view synchronously around the ``COPY``.
    """
    aliases: dict[str, str] = {}
    for port, ft in tables.items():
        alias = f"_nineshift_in_{port}_{uuid.uuid4().hex[:8]}"
        ft.register(alias)
        aliases[port] = alias
    yield aliases
