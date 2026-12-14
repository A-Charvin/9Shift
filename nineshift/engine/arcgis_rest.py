"""ArcGIS REST FeatureServer/MapServer layer access (read-only research + wizard).

DuckDB's GDAL layer cannot stream a remote FeatureServer in this build, so
URL sources are fetched through the REST query API here: metadata for schema
peeks, paginated GeoJSON for runs. Shared by the ``read.arcgis`` node and the
``/ng911/peek-url`` wizard endpoint so both see identical fields.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from typing import Any

from nineshift.engine.schema import CRS, FieldDef, FieldType, SchemaError

__all__ = ["fetch_features", "fetch_layer_count", "layer_metadata", "parse_layer_url"]

_PAGE = 1000
_metadata_cache: dict[str, dict[str, Any]] = {}

_ESRI_TYPES: dict[str, FieldType] = {
    "esriFieldTypeString": FieldType.VARCHAR,
    "esriFieldTypeInteger": FieldType.INTEGER,
    "esriFieldTypeSmallInteger": FieldType.INTEGER,
    "esriFieldTypeOID": FieldType.BIGINT,
    "esriFieldTypeDouble": FieldType.DOUBLE,
    "esriFieldTypeSingle": FieldType.DOUBLE,
    "esriFieldTypeDate": FieldType.DATE,
    "esriFieldTypeGlobalID": FieldType.VARCHAR,
}


def parse_layer_url(url: str) -> str:
    """Validate/normalise a layer URL; return it without a trailing slash."""
    text = str(url or "").strip()
    if not text:
        raise SchemaError(
            "A service URL is needed",
            field="url",
            hint="Paste the FeatureServer/MapServer layer URL (ending in /0).",
        )
    text = text.rstrip("/")
    parts = text.rstrip("/").split("/")
    if not parts[-1].isdigit() or not any(
        "FeatureServer" in p or "MapServer" in p for p in parts
    ):
        raise SchemaError(
            f"{text!r} does not look like a layer URL",
            field="url",
            hint="Copy the layer URL from the Hub item's View Data Source - it "
            "ends with the layer number, e.g. .../FeatureServer/0.",
        )
    return text


def _get_json(url: str, params: dict[str, str]) -> dict[str, Any]:
    full = url + "?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(full, timeout=60) as response:
            data: dict[str, Any] = json.loads(response.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001 - surface as user-facing hint
        raise SchemaError(
            f"Could not reach {url}: {exc}",
            field="url",
            hint="Check the URL is public/open and the service is up.",
        ) from exc
    if isinstance(data.get("error"), dict):
        detail = data["error"].get("message", "service error")
        raise SchemaError(
            f"The service said: {detail}",
            field="url",
            hint="Check the layer URL and the 'where' filter.",
        )
    return data


def layer_metadata(url: str) -> dict[str, Any]:
    """Fields + CRS for a layer URL (cached per process)."""
    layer_url = parse_layer_url(url)
    cached = _metadata_cache.get(layer_url)
    if cached is not None:
        return cached
    raw = _get_json(layer_url, {"f": "json"})
    fields: list[FieldDef] = []
    for f in raw.get("fields") or []:
        name = str(f.get("name") or "")
        if not name:
            continue
        # Classic MapServer metadata lists the geometry pseudo-field
        # ('Shape', esriFieldTypeGeometry): it is not data - GDAL's
        # EsriJSON read gives us 'geom' instead (see ReadArcGis).
        if str(f.get("type") or "") == "esriFieldTypeGeometry":
            continue
        logical = _ESRI_TYPES.get(str(f.get("type") or ""), FieldType.VARCHAR)
        fields.append(FieldDef(name, logical, nullable=bool(f.get("nullable", True))))
    srs_raw = raw.get("spatialReference") or {}
    wkid = srs_raw.get("latestWkid") or srs_raw.get("wkid")
    crs = CRS.from_epsg(int(wkid)) if isinstance(wkid, int) and wkid > 0 else None
    if wkid == 102100:  # Web Mercator alias
        crs = CRS.from_epsg(3857)
    # The service's own OID field (its "@id"): never assume it is literally
    # named OBJECTID - Hastings' service has none by that name and rejects
    # orderByFields=OBJECTID outright.
    oid_field = next(
        (
            str(f.get("name"))
            for f in raw.get("fields") or []
            if str(f.get("type") or "") == "esriFieldTypeOID"
        ),
        None,
    )
    result: dict[str, Any] = {
        "name": str(raw.get("name") or "layer"),
        "fields": fields,
        "crs": crs,
        "geometry_type": str(raw.get("geometryType") or ""),
        "url": layer_url,
        "oid_field": oid_field,
    }
    _metadata_cache[layer_url] = result
    return result


def fetch_layer_count(url: str, where: str = "1=1") -> int:
    data = _get_json(
        parse_layer_url(url) + "/query",
        {"where": where, "returnCountOnly": "true", "f": "json"},
    )
    return int(data.get("count") or 0)


def fetch_features(
    url: str, where: str = "1=1", max_features: int = 0, offset: int = 0
) -> dict[str, Any]:
    """Page through a layer's EsriJSON features (geometry included).

    ``f=json`` (EsriJSON), not ``f=geojson``: view layers (Frontenac's
    published services are views) reject geojson output with HTTP 400,
    while EsriJSON is accepted everywhere. DuckDB reads the local EsriJSON
    file back through GDAL, so no client-side geometry conversion is needed.
    """
    layer_url = parse_layer_url(url)
    features: list[dict[str, Any]] = []
    fields: list[Any] = []
    geometry_type = ""
    # Order by the service's actual OID field ("@id"), discovered from
    # metadata - never assume OBJECTID exists (Hastings rejects it). On
    # rejection, fall back through OBJECTID to unordered paging.
    oid_candidates: list[str] = []
    try:
        oid_field = layer_metadata(layer_url).get("oid_field")
        if oid_field:
            oid_candidates.append(str(oid_field))
    except SchemaError:
        pass
    if "OBJECTID" not in oid_candidates:
        oid_candidates.append("OBJECTID")
    order_idx = 0
    while True:
        page_size = _PAGE
        if max_features > 0:
            page_size = min(_PAGE, max_features - len(features))
            if page_size <= 0:
                break
        params = {
            "where": where,
            "outFields": "*",
            "returnGeometry": "true",
            "resultRecordCount": str(page_size),
            "resultOffset": str(offset),
            "f": "json",
        }
        if order_idx < len(oid_candidates):
            params["orderByFields"] = oid_candidates[order_idx]
        try:
            data = _get_json(layer_url + "/query", params)
        except SchemaError:
            if order_idx >= len(oid_candidates):
                raise
            order_idx += 1
            continue
        if not fields:
            fields = data.get("fields") or []
            geometry_type = str(data.get("geometryType") or "")
        batch = data.get("features") or []
        features.extend(batch)
        if len(batch) < page_size:
            break
        offset += len(batch)
    return {"fields": fields, "geometryType": geometry_type, "features": features}
