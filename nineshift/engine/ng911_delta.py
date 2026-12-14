"""Snapshot/diff core for delta updates between package generations.

A snapshot maps each feature's NGUID to a hash of its delivery-relevant
attribute values (geometry included as WKT text; ``DateUpdate``/``Effective``/
``Expire`` excluded - they describe the package, not the feature). Diffs are
set operations on NGUIDs:

* added   - NGUIDs only in the new snapshot
* changed - NGUIDs in both whose hash differs
* removed - NGUIDs only in the old snapshot (retire via ``Expire``)

Source edit dates cannot drive this: Frontenac roads publish none, so
row-hash diffing is the only reliable change detector (civics carry
``EditDate`` and could shortcut, but hashes work uniformly). Carriers
expect delta packages after onboarding; full re-provisioning of RCL/SSAP
must be coordinated, while polygon layers may be re-sent whole.
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime

from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.ng911_schema_data import ca_fields
from nineshift.engine.nodes._sql import quote_ident, sql_lit

__all__ = ["delta_tables", "diff_snapshots", "snapshot_rows"]

_EXCLUDED = {"DateUpdate", "Effective", "Expire"}


def _hash_sql(table: FeatureTable, layer: str) -> str:
    parts: list[str] = []
    names = {f.name.lower(): f.name for f in table.schema.fields}
    for name, *_rest in ca_fields(layer):
        if name in _EXCLUDED or name.lower() not in names:
            continue
        col = quote_ident(names[name.lower()])
        parts.append(f"coalesce(CAST({col} AS VARCHAR), chr(0))")
    # Geometry is hashed separately in snapshot_rows (see _normalize_wkt).
    _ = table.schema.geometry_field
    joined = " || chr(31) || ".join(parts) if parts else "''"
    return f"md5({joined})"


_COORD_RE = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


def _normalize_wkt(wkt: str) -> str:
    """Round every coordinate token to 6 decimal places (~11 cm).

    FGDB (OpenFileGDB) stores coordinates slightly rounded, so raw WKT
    differs after a file round-trip (-76.693318912 vs -76.6933189118521)
    and every hash would churn. Normalizing keeps snapshots comparable
    across built tables and written files; ~10 cm moves are not
    meaningful change signal at NG911 accuracy. Coarser quantum =
    fewer boundary flips (verified: 300/300 churn raw, ~2% at 7dp).
    """
    return _COORD_RE.sub(
        lambda m: format(round(float(m.group()), 6), ".6f"), wkt
    )


def snapshot_rows(table: FeatureTable, layer: str) -> dict[str, str]:
    """NGUID -> content hash for every row of a built layer table."""
    nguid_name = next(
        (f.name for f in table.schema.fields if f.name.lower() == "nguid"), None
    )
    if nguid_name is None:
        raise ValueError("snapshot_rows needs an NGUID column")
    hash_sql = _hash_sql(table, layer)
    geom = table.schema.geometry_field
    with registered({"in": table}) as aliases:
        if geom is not None:
            rows = table.sql(
                f"SELECT {quote_ident(nguid_name)} AS ng, {hash_sql} AS h, "
                f"ST_AsText({quote_ident(geom)}) AS w "
                f"FROM {aliases['in']} WHERE {quote_ident(nguid_name)} IS NOT NULL"
            ).fetchall()
            return {
                str(r[0]): hashlib.md5(
                    f"{r[1]}|{_normalize_wkt(str(r[2]) if r[2] is not None else '')}".encode()
                ).hexdigest()
                for r in rows
            }
        rows = table.sql(
            f"SELECT {quote_ident(nguid_name)} AS ng, {hash_sql} AS h "
            f"FROM {aliases['in']} WHERE {quote_ident(nguid_name)} IS NOT NULL"
        ).fetchall()
    return {str(r[0]): str(r[1]) for r in rows}


def diff_snapshots(
    old: dict[str, str], new: dict[str, str]
) -> dict[str, list[str]]:
    """Added / changed / removed NGUID sets between two snapshots."""
    return {
        "added": sorted(k for k in new if k not in old),
        "changed": sorted(k for k in new if k in old and new[k] != old[k]),
        "removed": sorted(k for k in old if k not in new),
    }


def _filter_table(
    table: FeatureTable, nguids: list[str], *, expire_stamp: str | None
) -> FeatureTable:
    nguid_name = next(f.name for f in table.schema.fields if f.name.lower() == "nguid")
    in_list = ", ".join(sql_lit(g) for g in nguids) or "''"
    with registered({"in": table}) as aliases:
        if expire_stamp is None:
            rel = table.sql(
                f"SELECT * FROM {aliases['in']} "
                f"WHERE {quote_ident(nguid_name)} IN ({in_list})"
            )
        else:
            rel = table.sql(
                f"SELECT * REPLACE (CAST({sql_lit(expire_stamp)} AS TIMESTAMP) AS Expire) "
                f"FROM {aliases['in']} WHERE {quote_ident(nguid_name)} IN ({in_list})"
            )
    return FeatureTable(
        relation=rel,
        schema=table.schema,
        connection=table.connection,
        crs=table.crs,
        geometry_field=table.geometry_field,
        backend=table.backend,
        provenance=dict(table.provenance),
    )


def delta_tables(
    new_table: FeatureTable,
    old_table: FeatureTable,
    layer: str,
    *,
    now: str | None = None,
) -> tuple[FeatureTable, FeatureTable]:
    """(added+changed rows from new, retired rows from old with Expire set)."""
    old_snap = snapshot_rows(old_table, layer)
    new_snap = snapshot_rows(new_table, layer)
    diff = diff_snapshots(old_snap, new_snap)
    stamp = now or datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
    delta = _filter_table(new_table, diff["added"] + diff["changed"], expire_stamp=None)
    retired = _filter_table(old_table, diff["removed"], expire_stamp=stamp)
    return delta, retired
