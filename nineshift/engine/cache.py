"""Cache-key strategies and the on-disk node-output cache.

Cache key = ``sha256(node_type + resolved_params + input_cache_keys +
engine_version)``. Phase 2 uses a simple deterministic strategy; Phase 5 upgrades
to a content-hash strategy behind the same ``CacheKeyStrategy`` protocol.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from nineshift.backends.duckdb_backend import DuckDBBackend
from nineshift.engine.model import FeatureTable, load_spatial
from nineshift.engine.schema import CRS, FieldType, Schema

__all__ = [
    "CacheKeyStrategy",
    "ContentHashCacheKey",
    "NodeCache",
    "SimpleCacheKey",
]

logger = logging.getLogger(__name__)

ENGINE_VERSION = "1"


class CacheKeyStrategy(Protocol):
    """Turns a node + its resolved inputs into a stable cache key."""

    def key(
        self,
        node_type: str,
        params: dict[str, Any],
        input_keys: list[str],
    ) -> str:
        ...


def _canonical(params: dict[str, Any]) -> str:
    return json.dumps(params, sort_keys=True, separators=(",", ":"), default=str)


class SimpleCacheKey:
    """Deterministic key from node type, params, and input keys."""

    def key(self, node_type: str, params: dict[str, Any], input_keys: list[str]) -> str:
        payload = "|".join(
            [ENGINE_VERSION, node_type, _canonical(params), *_sorted(input_keys)]
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class ContentHashCacheKey:
    """Placeholder for Phase 5: hash upstream data content, not just structure."""

    def key(self, node_type: str, params: dict[str, Any], input_keys: list[str]) -> str:
        # For now identical to SimpleCacheKey; Phase 5 adds data-content hashing.
        return SimpleCacheKey().key(node_type, params, input_keys)


def _sorted(keys: list[str]) -> list[str]:
    return sorted(keys)


@dataclass
class _CacheRecord:
    schema: Schema
    crs: CRS | None
    geometry_field: str | None


class NodeCache:
    """Stores each node's output table on disk and reloads it on a hit.

    Geometry-bearing tables are written as GeoParquet via GDAL and reloaded with
    ``ST_Read`` (which restores the typed geometry column and its CRS); plain
    tables use DuckDB's Parquet writer. A small JSON sidecar records the schema
    so the reloaded ``FeatureTable`` carries the exact contract.
    """

    def __init__(self, root: str | Path, strategy: CacheKeyStrategy | None = None) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.strategy: CacheKeyStrategy = strategy or SimpleCacheKey()

    def compute_key(
        self, node_type: str, params: dict[str, Any], input_keys: list[str]
    ) -> str:
        return self.strategy.key(node_type, params, input_keys)

    def _meta_path(self, key: str) -> Path:
        return self.root / f"{key}.json"

    def _data_path(self, key: str, record: dict[str, Any]) -> Path:
        ext = "gpkg" if record.get("format") == "gpkg" else "parquet"
        return self.root / f"{key}.{ext}"

    def has(self, key: str) -> bool:
        meta_path = self._meta_path(key)
        if not meta_path.exists():
            return False
        try:
            record = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return self._data_path(key, record).exists()

    def store(self, key: str, table: FeatureTable) -> None:
        is_geo = table.geometry_field is not None
        ext = "gpkg" if is_geo else "parquet"
        data_path = self.root / f"{key}.{ext}"
        meta_path = self._meta_path(key)

        con = table.connection
        tmp_data = data_path.with_suffix(f".{ext}.tmp")
        tmp_meta = meta_path.with_suffix(".json.tmp")

        alias = f"_nineshift_cache_{key[:12]}"
        con.register(alias, table.relation)
        try:
            if is_geo:
                load_spatial(con)
                srs = table.crs.authority_string() if table.crs else None
                opts = ["FORMAT GDAL", "DRIVER 'GPKG'"]
                if srs:
                    opts.append(f"SRS '{srs}'")
                con.execute(
                    f"COPY {alias} TO '{_win(tmp_data)}' WITH ({', '.join(opts)})"
                )
            else:
                con.execute(f"COPY {alias} TO '{_win(tmp_data)}' (FORMAT PARQUET)")
        finally:
            con.unregister(alias)

        record = {
            "format": ext,
            "schema": table.schema.to_json(),
            "crs": table.crs.to_json() if table.crs else None,
            "geometry_field": table.geometry_field,
        }
        tmp_meta.write_text(json.dumps(record), encoding="utf-8")
        tmp_data.replace(data_path)
        tmp_meta.replace(meta_path)

    def load(self, key: str) -> FeatureTable:
        meta_path = self._meta_path(key)
        record = json.loads(meta_path.read_text(encoding="utf-8"))
        data_path = self._data_path(key, record)
        schema = Schema.from_json(record["schema"])
        crs = CRS.from_json(record["crs"]) if record.get("crs") else None
        geometry_field = record.get("geometry_field")

        backend = DuckDBBackend.create()
        con = backend.connection
        target = _win(data_path)

        if record.get("format") == "gpkg":
            source = con.sql(f"SELECT * FROM ST_Read('{target}')")
            # ST_Read (via GDAL) renames the geometry column (usually to "geom"),
            # so find the actual geometry column and project into the exact schema
            # shape (names + order) the contract promises.
            geom_actual = _geometry_column_name(source)
            rel = _project_to_schema(con, source, schema, geometry_field, geom_actual)
        else:
            rel = con.sql(f"SELECT * FROM read_parquet('{target}')")
            rel = _project_to_schema(con, rel, schema, geometry_field, None)

        return FeatureTable(
            relation=rel,
            schema=schema,
            connection=con,
            crs=crs,
            geometry_field=geometry_field,
            provenance={"source": "cache", "key": key},
            backend=backend,
        )


def _win(path: Path) -> str:
    return str(path).replace("\\", "/")


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _geometry_column_name(relation: Any) -> str:
    """Find the name of the GEOMETRY-typed column in a relation."""
    columns = [str(c) for c in relation.columns]
    types = [str(t).upper() for t in relation.types]
    for name, type_name in zip(columns, types, strict=True):
        if "GEOMETRY" in type_name:
            return str(name)
    # Some GDAL paths surface geometry as BLOB named "geom"/"geometry"/"wkb_geometry".
    for name in columns:
        if name.lower() in ("geom", "geometry", "wkb_geometry"):
            return str(name)
    raise ValueError(
        f"No GEOMETRY column found in cached relation (cols={columns}, types={types})"
    )


def _project_to_schema(
    con: Any,
    source: Any,
    schema: Schema,
    geometry_field: str | None,
    geom_actual: str | None,
) -> Any:
    """Re-project a relation into the exact schema field order and names.

    ``geom_actual`` is the source's geometry column name (may differ from the
    schema's); pass ``None`` when the source already uses the schema names.
    """
    alias = f"_nineshift_reload_{uuid.uuid4().hex[:8]}"
    con.register(alias, source)
    selects: list[str] = []
    for f in schema.fields:
        if f.type is FieldType.GEOMETRY and geometry_field == f.name and geom_actual:
            selects.append(f"{_q(geom_actual)} AS {_q(f.name)}")
        else:
            selects.append(_q(f.name))
    if not selects:
        return con.sql(f"SELECT * FROM {alias}")
    # Keep the view alive: the returned relation references it lazily.
    return con.sql(f"SELECT {', '.join(selects)} FROM {alias}")
