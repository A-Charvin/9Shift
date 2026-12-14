"""``/ng911/*`` - wizard support endpoints for NG911 conversion.

Layers/domains come straight from the generated v3 schema tables; preview
runs the real ``ng911.build_layer`` node on in-memory sample rows so the
wizard preview can never drift from execution; packaging zips the FGDB +
GPKG outputs with a snapshot manifest (profile + file hashes) - the
baseline future delta runs will diff against.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from nineshift.backends import DuckDBBackend
from nineshift.engine.arcgis_rest import fetch_features, fetch_layer_count, layer_metadata
from nineshift.engine.model import FeatureTable
from nineshift.engine.ng911_schema_data import DOMAINS, LAYER_GEOMETRY, ca_fields
from nineshift.engine.ng911_suggest import suggest_mappings
from nineshift.engine.ng911_validate import (
    validate_admin,
    validate_containment,
    validate_pair,
    validate_point_side,
    validate_relation,
    validate_segmentation,
)
from nineshift.engine.nodes.ng911_build_layer import BuildNg911Layer
from nineshift.engine.paths import outputs_root
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError

__all__ = ["router"]

router = APIRouter(tags=["ng911"])


class SuggestField(BaseModel):
    name: str
    type: str | None = None
    sample_values: list[Any] = []


class SuggestRequest(BaseModel):
    layer: str
    fields: list[SuggestField]


class PeekUrlRequest(BaseModel):
    url: str
    where: str | None = None


class PreviewRequest(BaseModel):
    layer: str
    mappings: list[dict[str, Any]]
    rows: list[dict[str, Any]]
    parse_field: str | None = None
    nguid: dict[str, Any] | None = None
    parity: dict[str, Any] | None = None


class ParsePreviewRequest(BaseModel):
    field: str
    values: list[str]


class EvalExpressionRequest(BaseModel):
    expression: str
    rows: list[dict[str, Any]]


class DeltaPackageRequest(BaseModel):
    layer: str
    previous_gdb: str | None = None
    previous_gpkg: str | None = None
    current_gdb: str | None = None
    current_gpkg: str | None = None


class PackageLayerInput(BaseModel):
    layer: str
    gdb_path: str | None = None
    gpkg_path: str | None = None
    #: Authority the layer belongs to; layers from different places merge
    #: into separate deliveries instead of overwriting same-named layers.
    place: str | None = None


class PackageRequest(BaseModel):
    gdb_path: str | None = None
    gpkg_path: str | None = None
    profile: dict[str, Any] = {}
    layers: list[PackageLayerInput] | None = None


class ValidateRequest(BaseModel):
    path: str
    layer: str


class ValidateAllRequest(BaseModel):
    path: str


class ValidateExportRequest(BaseModel):
    path: str
    layer: str
    output_path: str | None = None


class NenaLayersRequest(BaseModel):
    path: str


class ValidatePairRequest(BaseModel):
    ssap_path: str
    rcl_path: str


class ValidateSegmentationRequest(BaseModel):
    rcl_path: str
    polygon_path: str
    polygon_layer: str
    polygon_key: str


class ValidatePolygonRequest(BaseModel):
    path: str
    layer: str
    polygon_path: str
    polygon_layer: str


def _http_error(exc: SchemaError) -> HTTPException:
    detail = exc.message + (f" ({exc.hint})" if exc.hint else "")
    return HTTPException(status_code=422, detail=detail)


def _gdal_or_none() -> Any:
    """The osgeo.gdal module, or None when the bindings are unavailable."""
    try:
        from osgeo import gdal
    except ImportError:  # pragma: no cover - Windows-only dependency
        return None
    return gdal


def _remove_tree(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    elif path.exists():
        path.unlink()


@router.get("/ng911/layers")
def list_layers() -> dict[str, Any]:
    """Every NENA layer with its Canadian-profile field list."""
    layers: list[dict[str, Any]] = []
    for name in sorted(LAYER_GEOMETRY):
        layers.append(
            {
                "name": name,
                "geometry": LAYER_GEOMETRY[name],
                "fields": [
                    {
                        "name": f[0],
                        "type": f[1],
                        "length": f[2],
                        "required": f[3],
                        "domain": f[4],
                        "ca_rule": f[5],
                    }
                    for f in ca_fields(name)
                ],
            }
        )
    return {"layers": layers}


@router.get("/ng911/domains")
def list_domains() -> dict[str, Any]:
    """Coded domain value lists (range domains keep their marker tuple)."""
    from nineshift.engine.nodes.ng911_build_layer import auto_conversions

    return {
        "domains": {k: list(v) for k, v in DOMAINS.items()},
        # Spellings the builder converts automatically (EVEN -> E, Ontario ->
        # ON); the wizard treats them as fitting instead of flagging them.
        "conversions": {k: auto_conversions(k) for k in DOMAINS},
    }


@router.post("/ng911/suggest")
def suggest(request: SuggestRequest) -> dict[str, Any]:
    """Propose source -> NENA mappings from field names + sample values."""
    fields = [
        {"name": f.name, "type": f.type, "sample_values": f.sample_values}
        for f in request.fields
    ]
    return suggest_mappings(request.layer, fields)


def _slice_windows(total: int, want: int = 1000) -> list[tuple[int, int]]:
    """(offset, limit) windows spread across a dataset of `total` rows.

    OBJECTID order clusters geographically, so the first `want` rows alone
    miss whole townships' distinct values. Four windows (start, thirds, end)
    give the suggester honest coverage while staying one page total.
    """
    if total <= want:
        return [(0, want)]
    per = want // 4
    starts = [0, total // 3, (2 * total) // 3, max(0, total - per)]
    windows: list[tuple[int, int]] = []
    covered_until = -1
    for start in starts:
        if start >= covered_until:
            windows.append((start, per))
            covered_until = start + per
    return windows


@router.post("/ng911/peek-url")
def peek_url(request: PeekUrlRequest) -> dict[str, Any]:
    """Metadata + sample rows for an ArcGIS layer URL (wizard step 2)."""
    try:
        meta = layer_metadata(request.url)
        where = request.where or "1=1"
        try:
            count: int | None = fetch_layer_count(request.url, where)
        except SchemaError:
            count = None
        # 1000 rows spread across the layer (not just the first page):
        # OBJECTID order is geographic, and value-conversion proposals need
        # distinct-value coverage (rare suffixes hide in the tail).
        features: list[dict[str, Any]] = []
        for offset, limit in _slice_windows(count or 1000):
            part = fetch_features(
                request.url, where=where, max_features=limit, offset=offset
            )
            features.extend(part.get("features") or [])
        collection = {"features": features}
    except SchemaError as exc:
        raise _http_error(exc) from exc
    fields = [
        {"name": f.name, "type": f.type.value, "nullable": f.nullable}
        for f in meta["fields"]
    ]
    rows = [
        feat.get("attributes") or {} for feat in collection.get("features") or []
    ]
    crs = meta["crs"]
    return {
        "name": meta["name"],
        "fields": fields,
        "crs_epsg": crs.to_epsg() if crs is not None else None,
        "count": count,
        "rows": rows,
    }


class PeekFileRequest(BaseModel):
    path: str


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _slice_sql_rows(
    con: Any, base_sql: str, columns: list[str]
) -> tuple[int | None, list[dict[str, Any]]]:
    """Count + sliced sample rows (dicts) from a base SELECT."""
    try:
        total = int(
            con.sql(f"SELECT count(*) FROM ({base_sql}) AS _t").fetchall()[0][0]
        )
    except Exception:  # noqa: BLE001 - count is best-effort context
        total = None
    rows: list[dict[str, Any]] = []
    for offset, limit in _slice_windows(total or 1000):
        fetched = con.sql(
            f"SELECT * FROM ({base_sql}) AS _t LIMIT {limit} OFFSET {offset}"
        ).fetchall()
        rows.extend(
            {c: _jsonable(v) for c, v in zip(columns, row, strict=False)}
            for row in fetched
        )
    return total, rows


@router.post("/ng911/peek-file")
def peek_file(request: PeekFileRequest) -> dict[str, Any]:
    """Metadata + sample rows for a local file (wizard step 2, file sources).

    Mirrors peek-url so file-based flows get the same suggest/preview
    evidence (distinct values, ID stats) instead of field names only.
    """
    from nineshift.engine.peek_cache import peek_csv, peek_vector, peek_xlsx, xlsx_read_options

    path = Path(request.path)
    if not path.exists():
        raise HTTPException(status_code=400, detail=f"Missing file: {request.path}")
    suffix = path.suffix.lower().lstrip(".")
    posix = str(path).replace("\\", "/")
    escaped = posix.replace("'", "''")
    backend = DuckDBBackend.create()
    con = backend.connection
    try:
        if suffix in ("csv", "tsv", "txt"):
            peeked = peek_csv(str(path))
            delim = peeked.delimiter or ","
            base = (
                f"SELECT * FROM read_csv_auto('{escaped}', "
                f"delim=chr({ord(delim)}), header=true, strict_mode=false)"
            )
            fields = [
                {"name": f.name, "type": f.type.value, "nullable": f.nullable}
                for f in peeked.fields
            ]
            name = path.stem
            crs_epsg = None
        elif suffix in ("xlsx", "xls"):
            peeked_x = peek_xlsx(str(path))
            try:
                con.execute("INSTALL excel; LOAD excel;")
            except Exception:  # noqa: BLE001 - surfaced by the read below if absent
                pass
            base = f"SELECT * FROM read_xlsx('{escaped}', {xlsx_read_options(str(path))})"
            fields = [
                {"name": f.name, "type": f.type.value, "nullable": f.nullable}
                for f in peeked_x.fields
            ]
            name = path.stem
            crs_epsg = None
        elif suffix in ("geojson", "geojsonl", "gpkg", "shp", "fgb"):
            peeked_v = peek_vector(str(path))
            attr_cols = [
                f.name for f in peeked_v.fields if f.name != peeked_v.geometry_field
            ]
            cols_sql = ", ".join(f'"{c}"' for c in attr_cols)
            base = (
                f"SELECT {cols_sql} FROM ST_Read('{escaped}', "
                f"layer='{peeked_v.layer.replace(chr(39), chr(39) * 2)}')"
            )
            fields = [
                {
                    "name": f.name,
                    "type": f.type.value,
                    "nullable": f.nullable,
                }
                for f in peeked_v.fields
                if f.name != peeked_v.geometry_field
            ]
            name = peeked_v.layer
            crs_epsg = peeked_v.crs.to_epsg() if peeked_v.crs is not None else None
        else:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported file type '.{suffix}'. Use CSV, Excel, "
                "GeoJSON, GeoPackage, or Shapefile - or paste a service URL.",
            )
        count, rows = _slice_sql_rows(con, base, [str(f["name"]) for f in fields])
    except SchemaError as exc:
        raise _http_error(exc) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - surface read failures plainly
        raise HTTPException(status_code=422, detail=f"Could not read file: {exc}") from exc
    return {
        "name": name,
        "fields": fields,
        "crs_epsg": crs_epsg,
        "count": count,
        "rows": rows,
    }


@router.post("/ng911/preview")
def preview(request: PreviewRequest) -> dict[str, Any]:
    """Run the real build_layer node over sample rows; return first rows."""
    if not request.rows:
        return {"columns": [], "rows": [], "required_nulls": {}, "total_rows": 0}
    names = list(request.rows[0].keys())
    backend = DuckDBBackend.create()
    columns_sql = ", ".join('"' + n.replace('"', '""') + '"' for n in names)
    values_sql = ", ".join(
        "("
        + ", ".join(
            "CAST(NULL AS VARCHAR)"
            if row.get(n) is None
            else f"CAST({_sql_text(str(row.get(n)))} AS VARCHAR)"
            for n in names
        )
        + ")"
        for row in request.rows
    )
    rel = backend.sql(f"SELECT * FROM (VALUES {values_sql}) AS t({columns_sql})")
    src = FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema(tuple(FieldDef(n, FieldType.VARCHAR) for n in names)),
        backend=backend,
    )
    node = BuildNg911Layer({"layer": request.layer, "mappings": request.mappings})
    try:
        current = src
        if request.parse_field:
            from nineshift.engine.nodes.ng911_parse_address import Ng911ParseAddress

            current = Ng911ParseAddress({"field": request.parse_field}).run(
                {"in": current}
            )["out"]
        if request.parity:
            from nineshift.engine.nodes.ng911_derive_parity import DeriveParity

            current = DeriveParity(request.parity).run({"in": current})["out"]
        if request.nguid:
            from nineshift.engine.nodes.ng911_nguid import MintNguid

            current = MintNguid(request.nguid).run({"in": current})["out"]
        out = node.run({"in": current})["out"]
    except SchemaError as exc:
        raise _http_error(exc) from exc
    table = out.to_arrow()
    pylist: list[dict[str, Any]] = table.to_pylist()
    required = [f[0] for f in ca_fields(request.layer) if f[3]]
    required_nulls = {
        name: sum(1 for r in pylist if r.get(name) is None) for name in required
    }
    display_rows = [
        {k: (str(v) if v is not None else None) for k, v in row.items()}
        for row in pylist[:20]
    ]
    return {
        "columns": out.schema.field_names(),
        "rows": display_rows,
        "required_nulls": required_nulls,
        "total_rows": len(pylist),
    }


@router.post("/ng911/parse-preview")
def parse_preview(request: ParsePreviewRequest) -> dict[str, Any]:
    """Run the real address parser over up to 3 sample values (Mapping UI)."""
    values = [v for v in request.values if v and str(v).strip()][:3]
    if not values:
        return {"rows": []}
    from nineshift.engine.nodes.ng911_parse_address import Ng911ParseAddress

    backend = DuckDBBackend.create()
    column = '"' + request.field.replace('"', '""') + '"'
    values_sql = ", ".join(f"({_sql_text(str(v))})" for v in values)
    rel = backend.sql(f"SELECT * FROM (VALUES {values_sql}) AS t({column})")
    src = FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema((FieldDef(request.field, FieldType.VARCHAR),)),
        backend=backend,
    )
    try:
        out = Ng911ParseAddress({"field": request.field}).run({"in": src})["out"]
    except SchemaError as exc:
        raise _http_error(exc) from exc
    rows = out.to_arrow().to_pylist()
    return {
        "rows": [
            {k: (str(v) if v is not None else None) for k, v in row.items()} for row in rows
        ]
    }


@router.post("/ng911/eval-expression")
def eval_expression(request: EvalExpressionRequest) -> dict[str, Any]:
    """Evaluate one SQL expression against sample rows (Mapping UI helper).

    Field names are validated against the sample columns first, so a typo
    reads as an unknown-field hint instead of a database error.
    """
    if not request.rows:
        return {"values": []}
    names = list(request.rows[0].keys())
    backend = DuckDBBackend.create()
    columns_sql = ", ".join('"' + n.replace('"', '""') + '"' for n in names)
    values_sql = ", ".join(
        "("
        + ", ".join(
            "CAST(NULL AS VARCHAR)"
            if row.get(n) is None
            else f"CAST({_sql_text(str(row.get(n)))} AS VARCHAR)"
            for n in names
        )
        + ")"
        for row in request.rows
    )
    rel = backend.sql(f"SELECT * FROM (VALUES {values_sql}) AS t({columns_sql})")
    schema = Schema(tuple(FieldDef(n, FieldType.VARCHAR) for n in names))
    from nineshift.engine.expr import validate_expression

    try:
        validate_expression(request.expression, schema)
    except SchemaError as exc:
        raise _http_error(exc) from exc
    backend.register("_expr_rows", rel)
    try:
        rows = backend.connection.sql(
            f"SELECT CAST(({request.expression}) AS VARCHAR) FROM _expr_rows"
        ).fetchall()
    except Exception as exc:  # noqa: BLE001 - a bad expression is user input
        raise HTTPException(status_code=422, detail=f"Could not evaluate: {exc}") from exc
    return {"values": [r[0] for r in rows]}


@router.post("/ng911/validate-export")
def validate_export(request: ValidateExportRequest) -> dict[str, Any]:
    """Write the features flagged by validation into their own GeoPackage.

    Problem rows belong back at the source, so this exports exactly those
    rows - every check, not just the ten samples in the report - with a
    ``failed_check`` column naming each rule they broke.
    """
    try:
        backend, alias = _open_layer(request.path, request.layer, "_ng911_validate")
        report = validate_relation(
            backend.connection,
            alias,
            request.layer,
            schema_path=request.path,
            keep_predicates=True,
        )
    except SchemaError as exc:
        raise _http_error(exc) from exc
    except Exception as exc:  # noqa: BLE001 - surface read failures plainly
        raise HTTPException(status_code=422, detail=f"Could not read layer: {exc}") from exc
    flagged = [c for c in report["checks"] if c.get("where")]
    if not flagged:
        return {"path": None, "rows": 0, "checks": {}}
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    if request.output_path:
        out_path = Path(request.output_path)
        if out_path.suffix.lower() != ".gpkg":
            out_path = out_path.with_suffix(".gpkg")
        out_path.parent.mkdir(parents=True, exist_ok=True)
    else:
        out_dir = Path(outputs_root()) / "ng911-exports"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"{request.layer}-issues-{stamp}.gpkg"
    union = " UNION ALL ".join(
        f"SELECT *, {_sql_text(c['name'])} AS failed_check "
        f"FROM {alias} WHERE ({c['where']})"
        for c in flagged
    )
    per_check = {
        str(c["name"]): int(
            backend.connection.sql(
                f"SELECT count(*) FROM {alias} WHERE ({c['where']})"
            ).fetchall()[0][0]
        )
        for c in flagged
    }
    rows = sum(per_check.values())
    layer_name = f"{request.layer}_issues"
    backend.connection.execute(
        f"COPY (SELECT * FROM ({union}) AS _issues) TO "
        f"{_sql_text(str(out_path).replace(chr(92), '/'))} "
        f"WITH (FORMAT GDAL, DRIVER 'GPKG', LAYER_NAME {_sql_text(layer_name)})"
    )
    return {"path": str(out_path), "rows": rows, "checks": per_check}


def _sql_text(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _open_layer(path_text: str, layer: str, alias: str) -> tuple[Any, str]:
    """Open a .gdb/.gpkg/geojson file as a registered relation alias."""
    path = Path(path_text)
    if not path.exists():
        raise HTTPException(status_code=400, detail=f"Missing file: {path_text}")
    backend = DuckDBBackend.create()
    posix = str(path).replace("\\", "/")
    suffix = path.suffix.lower()
    if suffix in (".gdb", ".gpkg"):
        rel = backend.sql(
            f"SELECT * FROM ST_Read({_sql_text(posix)}, layer={_sql_text(layer)})"
        )
    else:
        rel = backend.sql(f"SELECT * FROM ST_Read({_sql_text(posix)})")
    backend.register(alias, rel)
    return backend, alias


@router.post("/ng911/validate")
def validate(request: ValidateRequest) -> dict[str, Any]:
    """Validate one finished layer file (post-transform QC)."""
    try:
        backend, alias = _open_layer(request.path, request.layer, "_ng911_validate")
        return validate_relation(
            backend.connection, alias, request.layer, schema_path=request.path
        )
    except SchemaError as exc:
        raise _http_error(exc) from exc
    except Exception as exc:  # noqa: BLE001 - surface read failures plainly
        raise HTTPException(status_code=422, detail=f"Could not read layer: {exc}") from exc


def _nena_layers_in_file(path: Path) -> list[str]:
    """NENA feature-class names inside one finished .gdb/.gpkg (GDAL)."""
    try:
        from osgeo import ogr
    except ImportError:
        raise HTTPException(
            status_code=422,
            detail="GDAL bindings are unavailable - cannot list the layers in this file.",
        ) from None
    ds = ogr.Open(str(path))
    if ds is None:
        raise HTTPException(
            status_code=422, detail=f"Could not open {path} as a dataset."
        )
    try:
        names = [ds.GetLayerByIndex(i).GetName() for i in range(ds.GetLayerCount())]
    finally:
        ds = None
    return [name for name in names if name in LAYER_GEOMETRY]


@router.post("/ng911/nena-layers")
def nena_layers(request: NenaLayersRequest) -> dict[str, Any]:
    """The NENA layers present in one file (drives per-layer validate progress)."""
    path = Path(request.path)
    if not path.exists():
        raise HTTPException(status_code=400, detail=f"Missing file: {request.path}")
    return {"layers": _nena_layers_in_file(path)}


@router.post("/ng911/validate-all")
def validate_all(request: ValidateAllRequest) -> dict[str, Any]:
    """Validate every NENA layer found in one finished .gdb/.gpkg.

    A delivery normally carries several feature classes; checking them one
    at a time hides cross-layer mistakes. Layers outside the NENA model are
    ignored (they are not part of a carrier delivery).
    """
    path = Path(request.path)
    if not path.exists():
        raise HTTPException(status_code=400, detail=f"Missing file: {request.path}")
    wanted = _nena_layers_in_file(path)
    if not wanted:
        raise HTTPException(
            status_code=400,
            detail="No NENA layers found in that file.",
        )
    try:
        backend = DuckDBBackend.create()
        posix = str(path).replace("\\", "/")
        results: list[dict[str, Any]] = []
        for index, name in enumerate(wanted):
            alias = f"_ng911_all_{index}"
            rel = backend.sql(
                f"SELECT * FROM ST_Read({_sql_text(posix)}, layer={_sql_text(name)})"
            )
            backend.register(alias, rel)
            report = validate_relation(
                backend.connection, alias, name, schema_path=request.path
            )
            results.append({"layer": name, "report": report})
        return {"layers": results}
    except SchemaError as exc:
        raise _http_error(exc) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - surface read failures plainly
        raise HTTPException(
            status_code=422, detail=f"Could not validate layers: {exc}"
        ) from exc


@router.post("/ng911/validate-pair")
def validate_pair_endpoint(request: ValidatePairRequest) -> dict[str, Any]:
    """Fishbone civic-in-range check across finished SSAP + RCL files."""
    try:
        b1, a1 = _open_layer(request.ssap_path, "SiteStructureAddressPoint", "_ng911_ssap")
        rcl_posix = str(Path(request.rcl_path)).replace("\\", "/")
        rel2 = b1.sql(
            f"SELECT * FROM ST_Read({_sql_text(rcl_posix)}, layer='RoadCenterLine')"
        )
        b1.register("_ng911_rcl", rel2)
        pair = validate_pair(b1.connection, a1, "_ng911_rcl")
        side = validate_point_side(b1.connection, a1, "_ng911_rcl")
        return {"pair": pair, "side": side}
    except SchemaError as exc:
        raise _http_error(exc) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"Could not read layers: {exc}") from exc


@router.post("/ng911/validate-segmentation")
def validate_segmentation_endpoint(request: ValidateSegmentationRequest) -> dict[str, Any]:
    """RCL segmentation at polygon boundaries (carrier Severe check)."""
    try:
        backend, rcl_alias = _open_layer(
            request.rcl_path, "RoadCenterLine", "_ng911_seg_rcl"
        )
        poly_posix = str(Path(request.polygon_path)).replace("\\", "/")
        layer_sql = _sql_text(request.polygon_layer)
        rel = backend.sql(
            f"SELECT * FROM ST_Read({_sql_text(poly_posix)}, layer={layer_sql})"
        )
        backend.register("_ng911_seg_poly", rel)
        seg = validate_segmentation(
            backend.connection, rcl_alias, "_ng911_seg_poly", request.polygon_key
        )
        return {"segmentation": seg}
    except SchemaError as exc:
        raise _http_error(exc) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"Could not read layers: {exc}") from exc


@router.post("/ng911/validate-admin")
def validate_admin_endpoint(request: ValidatePolygonRequest) -> dict[str, Any]:
    """Admin attribute vs containing-polygon checks (SSAP / RCL sides)."""
    try:
        backend, alias = _open_layer(request.path, request.layer, "_ng911_admin_feat")
        poly_posix = str(Path(request.polygon_path)).replace("\\", "/")
        rel = backend.sql(
            f"SELECT * FROM ST_Read({_sql_text(poly_posix)}, "
            f"layer={_sql_text(request.polygon_layer)})"
        )
        backend.register("_ng911_admin_poly", rel)
        checks = validate_admin(
            backend.connection, alias, request.layer,
            "_ng911_admin_poly", request.polygon_layer,
        )
        return {"admin": checks}
    except SchemaError as exc:
        raise _http_error(exc) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"Could not read layers: {exc}") from exc


@router.post("/ng911/validate-containment")
def validate_containment_endpoint(request: ValidatePolygonRequest) -> dict[str, Any]:
    """Features must be covered by the supplied boundary polygons."""
    try:
        backend, alias = _open_layer(request.path, request.layer, "_ng911_cont_feat")
        poly_posix = str(Path(request.polygon_path)).replace("\\", "/")
        rel = backend.sql(
            f"SELECT * FROM ST_Read({_sql_text(poly_posix)}, "
            f"layer={_sql_text(request.polygon_layer)})"
        )
        backend.register("_ng911_cont_poly", rel)
        check = validate_containment(backend.connection, alias, "_ng911_cont_poly")
        return {"containment": check}
    except SchemaError as exc:
        raise _http_error(exc) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"Could not read layers: {exc}") from exc


@router.post("/ng911/delta-package")
def delta_package(request: DeltaPackageRequest) -> dict[str, Any]:
    """Delta zip vs a previous package pair: added+changed rows from the
    current files plus retired rows (Expire-stamped) from the previous
    files, per format. Carriers expect deltas after onboarding; full
    re-provisioning must be coordinated with them."""
    from nineshift.engine.ng911_delta import (
        delta_tables,
        diff_snapshots,
        snapshot_rows,
    )
    from nineshift.engine.nodes.row_union import RowUnion
    from nineshift.engine.nodes.write_gdb import WriteFileGeodatabase
    from nineshift.engine.nodes.write_geopackage import WriteGeopackage

    layer = request.layer
    if layer not in LAYER_GEOMETRY:
        raise HTTPException(status_code=400, detail=f"Unknown layer {layer!r}")
    pairs = [
        (request.previous_gdb, request.current_gdb, WriteFileGeodatabase, ".gdb"),
        (request.previous_gpkg, request.current_gpkg, WriteGeopackage, ".gpkg"),
    ]
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_dir = Path(outputs_root()) / "ng911-deltas"
    out_dir.mkdir(parents=True, exist_ok=True)
    outputs: list[Path] = []
    counts: dict[str, Any] = {}
    try:
        for prev_raw, cur_raw, writer_cls, ext in pairs:
            if not prev_raw or not cur_raw:
                continue
            prev_path, cur_path = Path(prev_raw), Path(cur_raw)
            for p in (prev_path, cur_path):
                if not p.exists():
                    raise HTTPException(status_code=400, detail=f"Missing file: {p}")
            # One shared connection: delta_tables/RowUnion register both
            # relations together, which fails across connections.
            shared = DuckDBBackend.create()
            old_table = _open_feature_table(prev_path, layer, backend=shared)
            new_table = _open_feature_table(cur_path, layer, backend=shared)
            diff = diff_snapshots(
                snapshot_rows(old_table, layer), snapshot_rows(new_table, layer)
            )
            counts[ext] = {k: len(v) for k, v in diff.items()}
            if not (diff["added"] or diff["changed"] or diff["removed"]):
                continue
            delta_new, retired = delta_tables(new_table, old_table, layer)
            if retired.count() > 0 and delta_new.count() > 0:
                combined = RowUnion({}).run(
                    {"rows_0": delta_new, "rows_1": retired}
                )["out"]
            elif retired.count() > 0:
                combined = retired
            else:
                combined = delta_new
            out_path = out_dir / f"{layer}-delta-{stamp}{ext}"
            writer_cls(
                {"path": str(out_path), "layer_name": layer, "target_crs": 4326}
            ).run({"in": combined})
            outputs.append(out_path)
    except SchemaError as exc:
        raise _http_error(exc) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"Delta packaging failed: {exc}") from exc

    if not outputs:
        return {
            "path": None,
            "files": [],
            "counts": counts,
            "message": "No changes vs the previous snapshot - no delta package needed.",
        }
    zip_path = out_dir / f"{layer}-delta-{stamp}.zip"
    manifest: dict[str, Any] = {
        "created_utc": datetime.now(UTC).isoformat(),
        "delta": {"layer": layer, "counts": counts},
        "files": [
            {
                "name": p.name,
                "is_dir": p.is_dir(),
                "sha256": _file_or_dir_hash(p),
                "size_bytes": _tree_size(p),
            }
            for p in outputs
        ],
        "snapshots": {p.name: _snapshot_for_file(p, layer) for p in outputs},
    }
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in outputs:
            if path.is_dir():
                for child in sorted(path.rglob("*")):
                    if child.is_file():
                        zf.write(
                            child,
                            arcname=str(Path(path.name) / child.relative_to(path)),
                        )
            else:
                zf.write(path, arcname=path.name)
        zf.writestr("manifest.json", json.dumps(manifest, indent=2))
    return {
        "path": str(zip_path),
        "files": [p.name for p in outputs],
        "counts": counts,
    }


@router.post("/ng911/package")
def package(request: PackageRequest) -> dict[str, Any]:
    """Zip FGDB/GPKG outputs with a snapshot manifest for the carrier.

    Single-layer form (gdb_path/gpkg_path) or multi-layer submission form
    (layers=[{layer, gdb_path, gpkg_path}, ...]): one zip carrying every
    layer's files plus a combined manifest with per-layer snapshots.
    """
    layer_entries = request.layers or []
    sources: list[Path] = []
    seen: set[Path] = set()

    def _add(raw: str | None) -> None:
        if not raw:
            return
        path = Path(raw)
        if not path.exists():
            raise HTTPException(status_code=400, detail=f"Missing file: {raw}")
        if path not in seen:
            seen.add(path)
            sources.append(path)

    for entry in layer_entries:
        _add(entry.gdb_path)
        _add(entry.gpkg_path)
    _add(request.gdb_path)
    _add(request.gpkg_path)
    if not sources:
        raise HTTPException(
            status_code=400, detail="Package needs a gdb_path and/or gpkg_path."
        )
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    place = str(request.profile.get("place") or "ng911").strip() or "ng911"
    safe_place = "".join(c if c.isalnum() or c in "-_" else "-" for c in place).strip("-")
    out_dir = Path(outputs_root()) / "ng911-packages"
    out_dir.mkdir(parents=True, exist_ok=True)
    zip_path = out_dir / f"ng911-{safe_place.lower() or 'delivery'}-{stamp}.zip"

    # One feature class per layer arrives as one file per layer, but a carrier
    # delivery is ONE FileGDB (and one GeoPackage) holding every feature class.
    # Merge same-format files with GDAL before packing; without GDAL bindings
    # (or on a merge failure) the per-layer files ship as-is.
    with tempfile.TemporaryDirectory(prefix="ng911-package-") as tmp:
        merged_by_path: dict[Path, Path] = {}
        packaged: list[Path] = []
        default_place = safe_place or "delivery"
        place_by_path: dict[Path, str] = {}
        for entry in layer_entries:
            entry_place = "".join(
                c if c.isalnum() or c in "-_" else "-"
                for c in (entry.place or default_place).strip()
            ).strip("-") or default_place
            for raw in (entry.gdb_path, entry.gpkg_path):
                if raw:
                    place_by_path[Path(raw)] = entry_place
        groups: dict[tuple[str, str], list[Path]] = {}
        for source in sources:
            ext = source.suffix.lower()
            if ext in (".gdb", ".gpkg"):
                # One delivery per authority: same-named layers from two
                # places must never overwrite each other in one GDB.
                place = place_by_path.get(source, default_place)
                groups.setdefault((place, ext), []).append(source)
            else:
                packaged.append(source)
        gdal = _gdal_or_none()
        for (place, ext), group in groups.items():
            driver = "OpenFileGDB" if ext == ".gdb" else "GPKG"
            dest = Path(tmp) / f"NG911_{place}_{stamp}{ext}"
            if len(group) < 2 or gdal is None:
                packaged.extend(group)
                continue
            try:
                for index, source in enumerate(group):
                    result = gdal.VectorTranslate(
                        str(dest),
                        str(source),
                        format=driver,
                        **({} if index == 0 else {"accessMode": "update"}),
                    )
                    # Without UseExceptions() GDAL reports some failures by
                    # returning None instead of raising.
                    if result is None:
                        raise RuntimeError(f"GDAL could not merge {source}")
                    # Release the dataset handle or Windows keeps the merged
                    # GDB locked and the temp folder cannot be removed.
                    result = None
            except Exception:  # noqa: BLE001 - a merge failure must not lose the delivery
                _remove_tree(dest)
                packaged.extend(group)
                continue
            for source in group:
                merged_by_path[source] = dest
            packaged.append(dest)

        # Per-feature NGUID -> content-hash snapshot: the baseline future
        # delta runs diff against (file hashes alone cannot express it).
        snapshots: dict[str, Any] = {}
        layer_manifest: list[dict[str, Any]] = []
        if layer_entries:
            for entry in layer_entries:
                entry_files: list[Path] = []
                entry_snaps: dict[str, Any] = {}
                for raw in (entry.gdb_path, entry.gpkg_path):
                    if not raw:
                        continue
                    original = Path(raw)
                    if original not in seen:
                        continue
                    snap_file = merged_by_path.get(original, original)
                    snapshot = _snapshot_for_file(snap_file, entry.layer)
                    entry_snaps[snap_file.name] = snapshot
                    snapshots[f"{entry.layer}:{snap_file.name}"] = snapshot
                    if snap_file not in entry_files:
                        entry_files.append(snap_file)
                layer_manifest.append(
                    {
                        "layer": entry.layer,
                        "files": [p.name for p in entry_files],
                        "snapshots": entry_snaps,
                    }
                )
        else:
            snapshots = {
                p.name: _snapshot_for_file(p, str(request.profile.get("layer") or ""))
                for p in packaged
            }
        manifest: dict[str, Any] = {
            "created_utc": datetime.now(UTC).isoformat(),
            "profile": request.profile,
            "files": [
                {
                    "name": p.name,
                    "is_dir": p.is_dir(),
                    "sha256": _file_or_dir_hash(p),
                    "size_bytes": _tree_size(p),
                }
                for p in packaged
            ],
            "snapshots": snapshots,
        }
        if layer_manifest:
            manifest["layers"] = layer_manifest
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for path in packaged:
                if path.is_dir():
                    for child in sorted(path.rglob("*")):
                        if child.is_file():
                            zf.write(child, arcname=str(Path(path.name) / child.relative_to(path)))
                else:
                    zf.write(path, arcname=path.name)
            zf.writestr("manifest.json", json.dumps(manifest, indent=2))
    return {
        "path": str(zip_path),
        "files": [p.name for p in packaged],
        "layers": [entry.layer for entry in layer_entries],
    }


def _open_feature_table(
    path: Path, layer: str, backend: Any = None
) -> FeatureTable:
    """Read a layer file as a FeatureTable (VARCHAR attrs + geometry)."""
    if backend is None:
        backend = DuckDBBackend.create()
    posix = str(path).replace("\\", "/")
    described = backend.connection.sql(
        f"DESCRIBE SELECT * FROM ST_Read({_sql_text(posix)}, layer={_sql_text(layer)})"
    ).fetchall()
    # Drop driver system columns (OBJECTID/fid): typed as VARCHAR they break
    # the FGDB writer and are never model data.
    kept = [
        (str(r[0]), str(r[1]))
        for r in described
        if str(r[0]).lower() not in ("objectid", "fid", "ogc_fid")
    ]
    cols_sql = ", ".join('"' + n.replace('"', '""') + '"' for n, _t in kept)
    rel = backend.sql(
        f"SELECT {cols_sql} FROM ST_Read({_sql_text(posix)}, layer={_sql_text(layer)})"
    )
    fields: list[FieldDef] = []
    geom_name: str | None = None
    for col_name, col_type in kept:
        if "GEOMETRY" in col_type.upper() and geom_name is None:
            geom_name = col_name
            fields.append(FieldDef(col_name, FieldType.GEOMETRY))
        else:
            fields.append(FieldDef(col_name, FieldType.VARCHAR))
    return FeatureTable(
        relation=rel,
        connection=backend.connection,
        schema=Schema(tuple(fields), geometry_field=geom_name),
        backend=backend,
    )


def _snapshot_for_file(path: Path, layer: str) -> dict[str, Any]:
    """NGUID -> row-hash map for one packaged layer file (best-effort)."""
    if layer not in LAYER_GEOMETRY:
        return {"error": "profile layer unknown; snapshot skipped"}
    try:
        from nineshift.engine.ng911_delta import snapshot_rows

        table = _open_feature_table(path, layer)
        try:
            hashes = snapshot_rows(table, layer)
        finally:
            # Release the file handle so temp merged GDBs can be removed on
            # Windows.
            table.connection.close()
        return {"layer": layer, "rows": len(hashes), "nguid_hashes": hashes}
    except Exception as exc:  # noqa: BLE001 - manifest stays useful without it
        return {"error": f"snapshot skipped: {exc}"}


def _tree_size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def _file_or_dir_hash(path: Path) -> str:
    digest = hashlib.sha256()
    if path.is_file():
        digest.update(path.read_bytes())
        return digest.hexdigest()
    for child in sorted(p for p in path.rglob("*") if p.is_file()):
        digest.update(str(child.relative_to(path)).encode("utf-8"))
        digest.update(child.read_bytes())
    return digest.hexdigest()
