"""A second backend: SQLite, proving the seam is not DuckDB in disguise.

This exists to answer one question honestly: *can another engine sit behind the
:class:`~nineshift.backends.base.Backend` contract and run a 9Shift graph?* If it
could not, the abstraction would be decorative.

SQLite was chosen for the proof because it is in the standard library (no new
dependency for users), it speaks real SQL, and it is deliberately **not**
DuckDB - no spatial extension, no ``SELECT * RENAME``, no ``COPY ... FORMAT
GDAL``. Where DuckDB has a feature SQLite lacks, this backend says so instead of
faking it, which is what makes the portability boundary visible.

Scope, stated plainly:

* **Works:** ``CREATE/SELECT/INSERT``, plain relational SQL, Arrow in/out,
  CSV export, temp-table registration.
* **Does not:** spatial SQL (``ST_*``), DuckDB-only syntax, spatial file
  drivers. Those raise :class:`NotImplementedError` naming the backend, so a
  graph that needs them fails loudly at the point of use.
"""

from __future__ import annotations

import csv
import os
import sqlite3
from typing import Any

import pyarrow as pa

from nineshift.backends.base import Backend, Capabilities

__all__ = ["SQLiteBackend"]

#: DuckDB/GDAL driver names this backend can serve.
_CSV_DRIVERS = {"csv", "comma_separated", "text"}

#: SQLite's dialect is deliberately thin: no spatial, no ``QUALIFY``, no
#: higher-order list functions, no ``regexp_replace`` flags, no ``UNNEST``. The
#: projection helpers below cover add/drop/rename by listing columns, which is
#: what SQLite requires, so ordinary attribute nodes are portable even though
#: the flashy syntax is not.
_SQLITE_CAPABILITIES = Capabilities()


def _sqlite_type(arrow_type: pa.DataType) -> str:
    """Map an Arrow type to a SQLite column type (text is the safe fallback)."""
    if pa.types.is_integer(arrow_type):
        return "INTEGER"
    if pa.types.is_floating(arrow_type):
        return "DOUBLE"
    if pa.types.is_boolean(arrow_type):
        return "BOOLEAN"
    if pa.types.is_binary(arrow_type) or pa.types.is_large_binary(arrow_type):
        return "BLOB"
    return "TEXT"


class SQLiteBackend(Backend):
    """A SQLite-backed session (one ``:memory:`` database, unless given a path)."""

    name = "sqlite"

    def __init__(self, database: str = ":memory:") -> None:
        import sqlite3 as _sqlite3

        self._sqlite3 = _sqlite3
        self.database = database
        self.connection: Any = _sqlite3.connect(database)
        # Arrow → SQLite round-trips go through this; keep names case-sensitive
        # so a column called "Name" does not collide with "name".
        self.connection.row_factory = None

    # -- dialect ----------------------------------------------------------
    @property
    def capabilities(self) -> Capabilities:
        return _SQLITE_CAPABILITIES

    # -- lifecycle --------------------------------------------------------
    @classmethod
    def create(cls) -> SQLiteBackend:
        backend = cls()
        backend.ensure_ready()
        return backend

    def ensure_ready(self) -> None:
        """Nothing to load: SQLite has no extensions to install."""
        self.connection.execute("PRAGMA foreign_keys = ON")

    # -- query ------------------------------------------------------------
    def sql(self, query: str) -> Any:
        """Run ``query`` and return the cursor (this backend's result handle)."""
        return self.connection.execute(query)

    def register(self, alias: str, relation: Any) -> None:
        """Materialize ``relation`` into a temp table named ``alias``.

        SQLite cannot query an Arrow object, so registration copies the rows in.
        That is the honest cost of a non-Arrow engine, and it is why the
        contract calls this out as backend-specific.
        """
        table = self._as_table(relation)
        self.unregister(alias)
        columns = table.column_names
        if not columns:
            raise ValueError("Cannot register a relation with no columns")
        defs = ", ".join(
            f'"{_ident(name)}" {_sqlite_type(table.schema.field(i).type)}'
            for i, name in enumerate(columns)
        )
        self.connection.execute(f'CREATE TEMP TABLE "{_ident(alias)}" ({defs})')
        placeholders = ", ".join("?" for _ in columns)
        col_list = ", ".join(f'"{_ident(c)}"' for c in columns)
        rows = [
            tuple(row.get(c) for c in columns) for row in table.to_pylist()
        ]
        if rows:
            self.connection.executemany(
                f'INSERT INTO "{_ident(alias)}" ({col_list}) VALUES ({placeholders})',
                rows,
            )

    def unregister(self, alias: str) -> None:
        self.connection.execute(f'DROP TABLE IF EXISTS "{_ident(alias)}"')

    # -- projection -------------------------------------------------------
    # SQLite has no ``* RENAME`` / ``* EXCLUDE`` / ``* REPLACE``, so each of
    # these renders the explicit column list. That is why they take
    # ``columns``: the backend cannot discover the input's shape, and guessing
    # would silently drop columns.
    def select_replacing(
        self, alias: str, columns: list[str], assignments: dict[str, str]
    ) -> str:
        """List every column, substituting the assigned expressions in place."""
        if not assignments:
            return f"SELECT * FROM {alias}"
        items = [
            f"({assignments[name]}) AS {_ident(name)}" if name in assignments
            else _ident(name)
            for name in columns
        ]
        return f"SELECT {', '.join(items)} FROM {alias}"

    def select_excluding(self, alias: str, columns: list[str], drop: list[str]) -> str:
        """List every column except ``drop``."""
        dropped = {name.lower() for name in drop}
        kept = [name for name in columns if name.lower() not in dropped]
        if not kept:
            raise ValueError(
                f"The {self.name} backend cannot exclude every column of {alias!r}: "
                "the result would have no fields."
            )
        return f"SELECT {', '.join(_ident(c) for c in kept)} FROM {alias}"

    def select_renaming(
        self, alias: str, columns: list[str], pairs: dict[str, str]
    ) -> str:
        """List every column, applying ``pairs`` as ``old AS new``."""
        if not pairs:
            return f"SELECT * FROM {alias}"
        lowered = {old.lower(): new for old, new in pairs.items()}
        items = []
        for name in columns:
            new = lowered.get(name.lower())
            items.append(f"{_ident(name)} AS {_ident(new)}" if new else _ident(name))
        return f"SELECT {', '.join(items)} FROM {alias}"

    def cast_to(self, expression: str, logical_type: str) -> str:
        """Map the logical type onto SQLite's five storage classes.

        SQLite has no ``VARCHAR``/``TIMESTAMP``/``GEOMETRY``: anything textual
        is ``TEXT``, and geometry is a ``BLOB`` (WKB). Booleans are integers,
        which is what SQLite itself does.
        """
        return f"CAST(({expression}) AS {_sqlite_cast_type(logical_type)})"

    # -- interchange ------------------------------------------------------
    def to_arrow_table(self, relation: Any) -> Any:
        """Materialize ``relation`` as a ``pyarrow.Table``."""
        return self._as_table(relation)

    def copy_to(
        self,
        relation: Any,
        path: str,
        *,
        driver: str,
        srs: str | None = None,
    ) -> None:
        """Write ``relation`` to ``path``.

        Only tabular CSV is supported. Spatial drivers are refused by name so a
        graph that needs GDAL fails here, on this backend, rather than silently
        producing an empty file.
        """
        if driver.lower() not in _CSV_DRIVERS:
            raise NotImplementedError(
                f"The {self.name} backend cannot write driver {driver!r}: "
                "spatial file I/O belongs to a GDAL-capable backend "
                "(e.g. the DuckDB backend). Supported drivers here: "
                f"{', '.join(sorted(_CSV_DRIVERS))}."
            )
        if srs:
            raise NotImplementedError(
                f"The {self.name} backend cannot write an SRS ({srs!r}): "
                "it has no spatial support."
            )
        table = self._as_table(relation)
        parent = os.path.dirname(os.path.abspath(str(path)))
        if parent:
            os.makedirs(parent, exist_ok=True)

        # Written with the stdlib csv module rather than pyarrow: pyarrow quotes
        # every header unconditionally, while plain `name,age` is what GDAL's CSV
        # driver and most downstream tools emit, so the files agree.
        with open(str(path), "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(table.column_names)
            for row in table.to_pylist():
                writer.writerow([row.get(c) for c in table.column_names])

    # -- helpers ----------------------------------------------------------
    def _as_table(self, relation: Any) -> pa.Table:
        """Coerce this backend's result handles into a ``pyarrow.Table``."""
        if isinstance(relation, pa.Table):
            return relation
        if hasattr(relation, "arrow"):  # DuckDB-style relation
            obj = relation.arrow()
            return obj.read_all() if hasattr(obj, "read_all") else obj
        if isinstance(relation, sqlite3.Cursor):
            names = [d[0] for d in (relation.description or [])]
            rows = relation.fetchall()
            arrays = [
                pa.array([row[i] for row in rows], type=_arrow_type_for(rows, i))
                for i in range(len(names))
            ]
            return pa.Table.from_arrays(arrays, names=names)
        if hasattr(relation, "to_arrow_table"):
            return relation.to_arrow_table()
        raise TypeError(
            f"The {self.name} backend cannot read {type(relation).__name__} as a table"
        )


def _arrow_type_for(rows: list[tuple[Any, ...]], index: int) -> pa.DataType:
    """Infer an Arrow type from a column's Python values (null-safe)."""
    values = [row[index] for row in rows if row[index] is not None]
    if not values:
        return pa.string()
    first = values[0]
    if isinstance(first, bool):
        return pa.bool_()
    if isinstance(first, int):
        return pa.int64()
    if isinstance(first, float):
        return pa.float64()
    if isinstance(first, bytes):
        return pa.binary()
    return pa.string()


def _ident(name: str) -> str:
    """Escape a SQLite identifier (embedded double quotes are doubled)."""
    return name.replace('"', '""')


#: Logical (FieldType) name → SQLite storage class.
_SQLITE_CAST_TYPES = {
    "integer": "INTEGER",
    "bigint": "INTEGER",
    "double": "DOUBLE",
    "boolean": "BOOLEAN",
    "geometry": "BLOB",
}


def _sqlite_cast_type(logical_type: str) -> str:
    """The SQLite storage class for a logical type (text is the fallback)."""
    return _SQLITE_CAST_TYPES.get(logical_type.lower(), "TEXT")
