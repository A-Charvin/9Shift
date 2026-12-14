"""The default backend: DuckDB + its spatial extension.

This module is the **only** place in the engine that imports ``duckdb`` and
configures it. Everything DuckDB-specific - the connection, the spatial
extension, the ``geometry_always_xy`` axis order, the ``COPY ... (FORMAT GDAL)``
export - lives here, behind the :class:`~nineshift.backends.base.Backend` seam.

DuckDB 2.0 notes (see ``docs/backend-guide.md``):

* ``relation.arrow()`` returns a ``pyarrow.RecordBatchReader`` (not a Table);
  :meth:`to_arrow_table` normalises it with ``read_all()`` so callers always get
  a Table.
* The spatial extension must be installed/loaded and ``geometry_always_xy`` set
  before any GDAL I/O with an SRS; :meth:`ensure_ready` does this once.
"""

from __future__ import annotations

import logging
import os
import uuid
from typing import Any

from nineshift.backends.base import Backend, Capabilities

__all__ = ["DuckDBBackend"]

logger = logging.getLogger(__name__)

#: What DuckDB's dialect gives a node. Everything here is a DuckDB *extra* over
#: plain relational SQL; a backend without one of these must say so, and a node
#: that needs it checks via ``Backend.require``.
_DUCKDB_CAPABILITIES = Capabilities(
    spatial=True,
    qualify=True,
    list_transform=True,
    regexp_replace_flags=True,
    unnest=True,
)


def _ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


class DuckDBBackend(Backend):
    """A DuckDB-backed session (one connection)."""

    name = "duckdb"

    def __init__(self, connection: Any | None = None) -> None:
        import duckdb

        self._duckdb = duckdb
        # Always a live connection in practice: ``create()`` opens one, and the
        # model wraps an existing connection. Typed ``Any`` so DuckDB handles
        # stay opaque behind the seam.
        self.connection: Any = connection

    # -- dialect ----------------------------------------------------------
    @property
    def capabilities(self) -> Capabilities:
        return _DUCKDB_CAPABILITIES

    # -- lifecycle --------------------------------------------------------
    @classmethod
    def create(cls) -> DuckDBBackend:
        """Open a new in-memory DuckDB session with spatial ready to use."""
        import duckdb

        backend = cls(connection=duckdb.connect())
        backend.ensure_ready()
        return backend

    def ensure_ready(self) -> None:
        self._configure_extension_dir(self.connection)
        self.ensure_spatial_on(self.connection)

    @staticmethod
    def _configure_extension_dir(connection: Any) -> None:
        """Point DuckDB at the extensions shipped inside a distribution.

        The launcher sets NINESHIFT_DUCKDB_EXTENSION_DIR; in development it is
        unset and DuckDB uses the user's extension folder (and may download).
        """
        ext_dir = os.environ.get("NINESHIFT_DUCKDB_EXTENSION_DIR")
        if not ext_dir:
            return
        escaped = str(ext_dir).replace("\\", "/").replace("'", "''")
        connection.execute(f"SET extension_directory = '{escaped}'")
        # A packaged app must never reach for the network to install.
        connection.execute("SET autoinstall_known_extensions = false")

    @staticmethod
    def ensure_spatial_on(connection: Any) -> None:
        """Install/load spatial and pin XY axis order on a connection.

        DuckDB 2.0 requires ``geometry_always_xy`` when doing GDAL I/O with an
        SRS; coordinates are stored [EASTING, NORTHING] internally.
        """
        connection.execute("INSTALL spatial")
        connection.execute("LOAD spatial")
        connection.execute("SET geometry_always_xy = true")

    # -- query ------------------------------------------------------------
    def sql(self, query: str) -> Any:
        return self.connection.sql(query)

    def register(self, alias: str, relation: Any) -> None:
        self.connection.register(alias, relation)

    def unregister(self, alias: str) -> None:
        self.connection.unregister(alias)

    # -- projection -------------------------------------------------------
    def select_replacing(
        self, alias: str, columns: list[str], assignments: dict[str, str]
    ) -> str:
        """``SELECT * REPLACE (...)`` - DuckDB's own shape for this."""
        if not assignments:
            return f"SELECT * FROM {alias}"
        parts = ", ".join(
            f"({expr}) AS {_ident(name)}" for name, expr in assignments.items()
        )
        return f"SELECT * REPLACE ({parts}) FROM {alias}"

    def select_excluding(self, alias: str, columns: list[str], drop: list[str]) -> str:
        """``SELECT * EXCLUDE (...)``."""
        if not drop:
            return f"SELECT * FROM {alias}"
        return f"SELECT * EXCLUDE ({', '.join(_ident(c) for c in drop)}) FROM {alias}"

    def select_renaming(
        self, alias: str, columns: list[str], pairs: dict[str, str]
    ) -> str:
        """``SELECT * RENAME (...)``; unlisted columns keep their names."""
        if not pairs:
            return f"SELECT * FROM {alias}"
        parts = ", ".join(f"{_ident(old)} AS {_ident(new)}" for old, new in pairs.items())
        return f"SELECT * RENAME ({parts}) FROM {alias}"

    def cast_to(self, expression: str, logical_type: str) -> str:
        """DuckDB's type names are the logical names, upper-cased.

        Two logical types have no exact DuckDB synonym: ``char`` is stored as
        ``VARCHAR`` (DuckDB's CHAR is an alias with padding semantics we do not
        want) and ``number`` is stored as ``DECIMAL``.
        """
        physical = {"char": "VARCHAR", "number": "DECIMAL"}.get(
            logical_type.lower(), logical_type.upper()
        )
        return f"CAST(({expression}) AS {physical})"

    # -- interchange ------------------------------------------------------
    def to_arrow_table(self, relation: Any) -> Any:
        """Materialize a relation as a ``pyarrow.Table``.

        DuckDB 2.0's ``relation.arrow()`` yields a ``RecordBatchReader``; drain
        it to a Table so preview/JSON callers have one stable type.
        """
        obj = relation.arrow() if hasattr(relation, "arrow") else relation
        return obj.read_all() if hasattr(obj, "read_all") else obj

    def copy_to(
        self,
        relation: Any,
        path: str,
        *,
        driver: str,
        srs: str | None = None,
    ) -> None:
        """Write ``relation`` to ``path`` via DuckDB's GDAL ``COPY``."""
        self.ensure_ready()
        parent = os.path.dirname(os.path.abspath(str(path)))
        if parent:
            os.makedirs(parent, exist_ok=True)

        alias = f"_nineshift_copy_{uuid.uuid4().hex[:8]}"
        self.connection.register(alias, relation)
        try:
            opts = ["FORMAT GDAL", f"DRIVER '{_sql_escape(driver)}'"]
            if srs:
                opts.append(f"SRS '{_sql_escape(srs)}'")
            target = str(path).replace("\\", "/")
            sql = (
                f"COPY {alias} TO '{_sql_escape(target)}' "
                f"WITH ({', '.join(opts)})"
            )
            logger.debug("copy_to: %s", sql)
            self.connection.execute(sql)
        finally:
            self.connection.unregister(alias)


def _sql_escape(text: str) -> str:
    return text.replace("'", "''")
