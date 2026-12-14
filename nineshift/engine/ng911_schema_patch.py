"""Exact NENA v3 schema metadata on written FGDB/GPKG layers.

DuckDB's GDAL ``COPY`` writes values only: every text field lands with width
0 and no coded domains, so a carrier schema check fails even when the values
are right. This module creates the destination dataset with the model's exact
schema (widths, coded domains, logical types, required-field nullability) and
then appends the written rows into it. Creating the schema once is far faster
than altering a finished table field by field - SQLite (GeoPackage) rebuilds
the whole table for every column change.

The GDAL Python bindings are a Windows-only dependency (``gdal`` wheel from
the geospatial-wheels index). Without them the caller keeps the plain write;
values are never truncated either way.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

from nineshift.engine.ng911_schema_data import DOMAINS, LAYER_GEOMETRY, ca_fields

__all__ = [
    "append_layer",
    "gdal_available",
    "is_nena_layer",
    "prepare_nena_target",
]

logger = logging.getLogger(__name__)

#: Fields whose NENA domain the Canadian profile leaves unassigned
#: (Place_Type is "Domain: None" in CLDXF-CA - the guide's own examples are
#: French CA values like "aéroport", so the US IANA list must not be attached).
_SKIP_DOMAIN: dict[str, str] = {"Place_Type": "PlaceType"}

#: NENA field type -> OGR field type name (the model's logical types).
_OGR_TYPES: dict[str, str] = {
    "TEXT": "OFTString",
    "INTEGER": "OFTInteger",
    "REAL": "OFTReal",
    "DATETIME": "OFTDateTime",
}

#: NENA geometry -> OGR geometry type name.
_GEOMETRY_WKB: dict[str, str] = {
    "POINT": "wkbPoint",
    "MULTIPOINT": "wkbMultiPoint",
    "LINESTRING": "wkbLineString",
    "MULTILINESTRING": "wkbMultiLineString",
    "POLYGON": "wkbPolygon",
    "MULTIPOLYGON": "wkbMultiPolygon",
    "GEOMETRYCOLLECTION": "wkbGeometryCollection",
}


def _nena_ogr_type(ogr: Any, field_type: str) -> int | None:
    """The OGR type the NENA model declares for ``field_type``."""
    name = _OGR_TYPES.get(field_type.upper())
    return getattr(ogr, name) if name else None


def _ogr() -> Any:
    """The osgeo.ogr module, or None when GDAL bindings are unavailable."""
    try:
        from osgeo import ogr
    except ImportError:  # pragma: no cover - Windows-only dependency
        return None
    return ogr


def _gdal() -> Any:
    """The osgeo.gdal module, or None when GDAL bindings are unavailable."""
    try:
        from osgeo import gdal
    except ImportError:  # pragma: no cover - Windows-only dependency
        return None
    return gdal


def is_nena_layer(layer: str, field_names: Iterable[str]) -> bool:
    """True when ``layer`` is a NENA layer and the table looks like NENA data."""
    if layer not in LAYER_GEOMETRY:
        return False
    lowered = {name.lower() for name in field_names}
    return "discrpagid" in lowered or "nguid" in lowered


def gdal_available() -> bool:
    """True when the GDAL Python bindings can write the exact schema."""
    return _gdal() is not None and _ogr() is not None


def _scalar(ds: Any, sql: str) -> Any:
    """First column of the first row of an OGR SQL query, or None."""
    result = ds.ExecuteSQL(sql)
    if result is None:  # pragma: no cover - OGR SQL edge
        return None
    try:
        feature = result.GetNextFeature()
        return feature.GetField(0) if feature is not None else None
    finally:
        ds.ReleaseResultSet(result)


def _distinct_values(ds: Any, layer: str, field: str) -> list[str]:
    """Distinct non-blank values of ``field`` (for locally assigned domains)."""
    sql = f'SELECT DISTINCT "{field}" FROM "{layer}" WHERE "{field}" IS NOT NULL'
    try:
        result = ds.ExecuteSQL(sql)
    except RuntimeError:  # pragma: no cover - OGR SQL edge
        return []
    if result is None:  # pragma: no cover - OGR SQL edge
        return []
    out: list[str] = []
    try:
        for feature in result:
            value = feature.GetField(0)
            if value is None:
                continue
            text = str(value).strip()
            if text:
                out.append(text)
    finally:
        ds.ReleaseResultSet(result)
    return out


def _make_domain(ogr: Any, name: str, values: tuple[str, ...], field_type: int) -> Any:
    """A coded or range field domain matching the NENA domain values."""
    if len(values) == 1 and values[0].startswith("RANGE:"):
        _, low, high = values[0].split(":")
        if field_type in (ogr.OFTInteger, ogr.OFTInteger64):
            return ogr.CreateRangeFieldDomain(
                name, name, ogr.OFTInteger, ogr.OFSTNone,
                int(low), True, int(high), True,
            )
        return ogr.CreateRangeFieldDomain(
            name, name, ogr.OFTReal, ogr.OFSTNone,
            float(low), True, float(high), True,
        )
    return ogr.CreateCodedFieldDomain(
        name, name, field_type, ogr.OFSTNone, {v: v for v in values}
    )


def _domain_plan(ds: Any, layer: str, ogr: Any) -> dict[str, tuple[tuple[str, ...], int]]:
    """domain name -> (values, OGR field type) for every domain this layer uses."""
    layer_defn = ds.GetLayerByName(layer).GetLayerDefn()
    plan: dict[str, tuple[tuple[str, ...], int]] = {}
    for name, ftype, _length, _required, domain, _rule in ca_fields(layer):
        if not domain or _SKIP_DOMAIN.get(name) == domain:
            continue
        index = layer_defn.GetFieldIndex(name)
        if index < 0:
            continue
        # The domain must match the field's NENA type (Integer range domains
        # on address numbers, not whatever DuckDB inferred as Integer64).
        wanted = _nena_ogr_type(ogr, ftype)
        field_type = wanted if wanted is not None else layer_defn.GetFieldDefn(index).GetType()
        values: tuple[str, ...] = DOMAINS.get(domain) or ()
        if not values:
            # Locally assigned at onboarding (AgencyID, ESN, A2/A3...):
            # the values actually present become the domain's enumeration.
            values = tuple(_distinct_values(ds, layer, name))
        if domain in plan:
            previous, first_type = plan[domain]
            values = tuple(dict.fromkeys((*previous, *values)))
            field_type = first_type
        # A domain with no values cannot be created (and an all-NULL locally
        # assigned field has nothing to enumerate): leave it off.
        if values:
            plan[domain] = (values, field_type)
    return plan


def prepare_nena_target(
    source_path: str,
    layer: str,
    dest_path: str,
    driver: str,
    geometry_type: str | None,
    epsg: int | None = None,
) -> None:
    """Create the destination dataset with the NENA model's exact schema.

    ``source_path`` is the DuckDB-written GeoPackage (values only); its data
    is read to enumerate locally assigned domains and to relax NOT NULL where
    NULLs already exist. The destination layer is created once with every
    field's width, type, domain and nullability.
    """
    ogr = _ogr()
    if ogr is None or _gdal() is None:  # pragma: no cover - Windows-only dependency
        raise RuntimeError("GDAL Python bindings are required to write NENA layers")
    source = ogr.Open(str(source_path))
    if source is None:
        raise RuntimeError(f"Could not open {source_path} to read its values")
    try:
        plan = _domain_plan(source, layer, ogr)
        present = {
            source.GetLayerByName(layer).GetLayerDefn().GetFieldDefn(i).GetName()
            for i in range(source.GetLayerByName(layer).GetLayerDefn().GetFieldCount())
        }
        # NOT NULL cannot hold existing NULLs (one unnamed road segment is
        # enough): keep those fields nullable and let Validate flag the rows.
        relaxed: set[str] = set()
        for name, _ftype, _length, required, _domain, _rule in ca_fields(layer):
            if name not in present:
                continue
            if required and int(_scalar(
                source, f'SELECT COUNT(*) FROM "{layer}" WHERE "{name}" IS NULL'
            ) or 0) > 0:
                relaxed.add(name)
                logger.warning(
                    "%s.%s keeps NULLs allowed (existing NULL values); "
                    "Validate flags them", layer, name,
                )
    finally:
        source = None

    dest = ogr.Open(str(dest_path), 1)
    if dest is not None:
        # Replacing one layer inside an existing delivery (GeoPackage).
        index = next(
            (
                i
                for i in range(dest.GetLayerCount())
                if dest.GetLayerByIndex(i).GetName() == layer
            ),
            -1,
        )
        if index >= 0:
            dest.DeleteLayer(index)
    else:
        driver_obj = ogr.GetDriverByName(driver)
        if driver_obj is None:  # pragma: no cover - both drivers are built in
            raise RuntimeError(f"GDAL has no {driver} driver")
        dest = driver_obj.CreateDataSource(str(dest_path))
    if dest is None:  # pragma: no cover - disk/permission failure
        raise RuntimeError(f"Could not create {dest_path}")
    try:
        # Domains must exist before fields reference them.
        for name, (values, field_type) in plan.items():
            if dest.GetFieldDomain(name) is not None:
                continue
            if not dest.AddFieldDomain(_make_domain(ogr, name, values, field_type)):
                logger.warning("Could not add the %s domain to %s", name, dest_path)
        srs = None
        if epsg:
            from osgeo import osr

            srs = osr.SpatialReference()
            srs.ImportFromEPSG(int(epsg))
        if geometry_type is None:
            geom_type = ogr.wkbNone
        else:
            geom_name = _GEOMETRY_WKB.get(geometry_type.upper())
            geom_type = getattr(ogr, geom_name) if geom_name else ogr.wkbUnknown
        target = dest.CreateLayer(layer, srs, geom_type)
        if target is None:  # pragma: no cover - disk/permission failure
            raise RuntimeError(f"Could not create layer {layer} in {dest_path}")
        for name, ftype, length, required, domain, _rule in ca_fields(layer):
            if name not in present:
                # The source does not carry this field (the wizard's builder
                # always does); never invent a column.
                continue
            nena_type = _nena_ogr_type(ogr, ftype)
            # OFTInteger is 0 - never use `or` on an OGR type.
            field = ogr.FieldDefn(
                name, nena_type if nena_type is not None else ogr.OFTString
            )
            if field.GetType() in (ogr.OFTString, ogr.OFTWideString) and length > 0:
                field.SetWidth(length)
            field.SetNullable(not (required and name not in relaxed))
            if domain in plan:
                field.SetDomainName(domain)
            if target.CreateField(field) != 0:
                logger.warning("Could not create %s.%s", layer, name)
    finally:
        dest = None


def append_layer(dest_path: str, source_path: str) -> None:
    """Copy every feature from ``source_path`` into the matching destination layer.

    Appending keeps the destination schema created by
    :func:`prepare_nena_target` - it only inserts rows.
    """
    gdal = _gdal()
    if gdal is None:  # pragma: no cover - callers check gdal_available first
        raise RuntimeError("GDAL Python bindings are required to write NENA layers")
    result = gdal.VectorTranslate(
        str(dest_path), str(source_path), accessMode="append"
    )
    if result is None:
        raise RuntimeError(f"GDAL could not append {source_path} into {dest_path}")
