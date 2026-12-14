"""The ``Backend`` abstraction: the single seam that keeps the engine swappable.

A backend owns one *session* (for DuckDB, one connection) and exposes the
engine-agnostic operations a node needs. Everything engine-specific - which
SQL dialect, how a relation is registered, how Arrow is produced, how a file is
written - lives behind these methods.

The contract is intentionally small and coarse-grained (not a query builder):
a backend is "a place to run SQL over relations and move data in and out". A new
engine (an OGR/GDAL driver, a pandas engine, a DuckDB variant) implements this
interface and can sit in the same graph as any other.

Two things make nodes portable rather than merely routed through this seam:

* **Projection helpers** (:meth:`select_replacing`, :meth:`select_excluding`,
  :meth:`select_renaming`) render the one SELECT-list shape that every engine
  spells differently. DuckDB has ``* RENAME`` / ``* EXCLUDE`` / ``* REPLACE``;
  SQLite has none of them and must list the columns out. A node that needs to
  add, drop, or rename a column asks the backend for the projection instead of
  writing either dialect.
* **Capabilities** (:class:`Capabilities`, :meth:`require`) name the constructs
  that have no portable equivalent - spatial SQL, ``QUALIFY``, higher-order list
  functions. A node that genuinely needs one declares it, so an engine without it
  fails loudly *at that node* with the backend's name in the message, instead of
  emitting SQL the engine will choke on later.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

__all__ = ["Backend", "Capabilities"]


@dataclass(frozen=True)
class Capabilities:
    """What a backend's SQL dialect can actually do.

    These are *dialect* facts, not performance hints: a node checks one before
    emitting the syntax that needs it. Anything not listed here is assumed
    portable (plain relational SQL).
    """

    #: ``ST_*`` functions and spatial file drivers (GDAL).
    spatial: bool = False
    #: A ``QUALIFY`` clause (filter on a window function in the same SELECT).
    qualify: bool = False
    #: Higher-order list functions such as ``list_transform`` with a lambda.
    list_transform: bool = False
    #: ``regexp_replace`` accepting ``'g'`` / ``'i'`` flags.
    regexp_replace_flags: bool = False
    #: ``UNNEST`` in the FROM clause, including on a NULL (which yields no rows).
    unnest: bool = False

    def require(self, backend: str, capability: str) -> None:
        """Raise if ``capability`` is not in this set, naming the backend."""
        if not getattr(self, capability, False):
            supported = [
                f.name for f in _CAPABILITY_FIELDS if getattr(self, f.name)
            ]
            raise NotImplementedError(
                f"The {backend} backend does not support {capability}, which this "
                f"node needs. Supported by {backend}: "
                f"{', '.join(supported) if supported else 'plain relational SQL only'}."
            )


_CAPABILITY_FIELDS = tuple(Capabilities.__dataclass_fields__.values())


class Backend(ABC):
    """A pluggable execution engine behind the node graph."""

    #: Short identifier, e.g. ``"duckdb"`` (used by the registry and graphs).
    name: str = "base"

    # -- dialect ----------------------------------------------------------
    @property
    @abstractmethod
    def capabilities(self) -> Capabilities:
        """What this backend's SQL dialect supports (see :class:`Capabilities`)."""

    def require(self, capability: str) -> None:
        """Raise :class:`NotImplementedError` if ``capability`` is unsupported.

        Nodes call this before emitting dialect-specific SQL, so an unsupported
        construct fails at the node that needs it rather than mid-query.
        """
        self.capabilities.require(self.name, capability)

    # -- lifecycle --------------------------------------------------------
    @abstractmethod
    def ensure_ready(self) -> None:
        """Prepare the session (load extensions, set options). Idempotent."""

    # -- query ------------------------------------------------------------
    @abstractmethod
    def sql(self, query: str) -> Any:
        """Run ``query`` and return a lazy relation/result handle.

        The handle is backend-specific; nodes pass it back to ``register`` /
        ``to_arrow_table`` / ``copy_to`` rather than inspecting it directly.
        """

    @abstractmethod
    def register(self, alias: str, relation: Any) -> None:
        """Expose ``relation`` under the SQL name ``alias`` for this session."""

    @abstractmethod
    def unregister(self, alias: str) -> None:
        """Drop a previously registered ``alias``."""

    # -- projection -------------------------------------------------------
    # The three shapes below are one SELECT list each. They exist because
    # "keep every column but change this one" is the single most common thing a
    # node does, and it is spelled three different ways across engines.
    @abstractmethod
    def select_replacing(
        self, alias: str, columns: list[str], assignments: dict[str, str]
    ) -> str:
        """SELECT keeping every column, substituting ``assignments``.

        ``assignments`` maps an existing column name to the SQL expression that
        replaces its values. The column keeps its position and name.
        """

    @abstractmethod
    def select_excluding(self, alias: str, columns: list[str], drop: list[str]) -> str:
        """SELECT every column except ``drop``."""

    @abstractmethod
    def select_renaming(
        self, alias: str, columns: list[str], pairs: dict[str, str]
    ) -> str:
        """SELECT every column, renaming according to ``pairs``.

        ``pairs`` maps each existing name to its new name. Every column must be
        accounted for: a name absent from ``pairs`` keeps its own name.
        """

    @abstractmethod
    def cast_to(self, expression: str, logical_type: str) -> str:
        """Render ``expression`` cast to ``logical_type`` in this dialect.

        ``logical_type`` is a :class:`~nineshift.engine.schema.FieldType` value
        (``"varchar"``, ``"bigint"``, ``"geometry"`` …). Engines disagree on the
        physical spelling - and on whether the type exists at all - so the
        mapping lives here rather than in the node.
        """

    # -- interchange ------------------------------------------------------
    @abstractmethod
    def to_arrow_table(self, relation: Any) -> Any:
        """Materialize ``relation`` as a ``pyarrow.Table`` (for preview/JSON)."""

    @abstractmethod
    def copy_to(
        self,
        relation: Any,
        path: str,
        *,
        driver: str,
        srs: str | None = None,
    ) -> None:
        """Write ``relation`` to ``path`` using the backend's file/export path.

        For the DuckDB backend this is a GDAL ``COPY``; another backend might
        use OGR directly. The CRS (``srs``) is an ``AUTHORITY:CODE`` string or
        WKT, or ``None`` to write without an SRS.
        """
