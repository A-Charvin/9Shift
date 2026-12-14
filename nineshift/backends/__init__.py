"""Pluggable execution backends.

A *backend* is the engine that actually runs a pipeline's work. DuckDB is the
default and first implementation, but the engine is deliberately **not**
DuckDB-centric: a backend owns the session/connection and the handful of
engine-specific operations every node needs (run SQL, register a relation,
convert to Arrow, write a file). Swapping or adding a backend must not require
touching node code - that is the whole point of the seam.

Nodes talk to a backend through :class:`~nineshift.engine.model.FeatureTable`,
which carries the backend that produced it. Nothing outside this package (and
the DuckDB backend module) should ``import duckdb`` directly.
"""

from __future__ import annotations

from nineshift.backends.base import Backend
from nineshift.backends.duckdb_backend import DuckDBBackend
from nineshift.backends.sqlite_backend import SQLiteBackend

__all__ = [
    "Backend",
    "DuckDBBackend",
    "SQLiteBackend",
    "get_default_backend",
    "register_backend",
]

# name -> Backend subclass. Third parties may register more.
_BACKENDS: dict[str, type[Backend]] = {}


def register_backend(cls: type[Backend]) -> type[Backend]:
    """Register a backend class under its ``name`` (usable as a decorator)."""
    _BACKENDS[cls.name] = cls
    return cls


def get_default_backend() -> Backend:
    """Return a fresh default backend session (DuckDB unless overridden)."""
    return DuckDBBackend.create()


def available_backends() -> list[str]:
    return sorted(_BACKENDS) or ["duckdb"]


register_backend(DuckDBBackend)
register_backend(SQLiteBackend)
