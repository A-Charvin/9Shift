"""Tests for ``read.arcgis`` (REST fetch monkeypatched - no live network)."""

from __future__ import annotations

from typing import Any

import pytest

import nineshift.engine.nodes.read_arcgis as mod
from nineshift.engine.nodes.read_arcgis import ReadArcGis
from nineshift.engine.schema import CRS, FieldDef, FieldType


def _fake_metadata(url: str) -> dict[str, Any]:
    return {
        "name": "Civic",
        "fields": [
            FieldDef("OBJECTID", FieldType.BIGINT),
            FieldDef("ADDRESS_ID", FieldType.BIGINT),
            FieldDef("FULLADDR", FieldType.VARCHAR),
        ],
        "crs": CRS.from_epsg(26918),
        "geometry_type": "esriGeometryPoint",
        "url": url,
    }


def _fake_features(url: str, where: str = "1=1", max_features: int = 0) -> dict[str, Any]:
    return {
        "fields": [
            {"name": "OBJECTID", "type": "esriFieldTypeOID"},
            {"name": "ADDRESS_ID", "type": "esriFieldTypeInteger"},
            {"name": "FULLADDR", "type": "esriFieldTypeString"},
        ],
        "geometryType": "esriGeometryPoint",
        "features": [
            {
                "attributes": {"OBJECTID": 1, "ADDRESS_ID": 42, "FULLADDR": "1 Main St"},
                "geometry": {"x": -76.5, "y": 44.4},
            }
        ],
    }


@pytest.fixture(autouse=True)
def _patch_fetch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mod, "layer_metadata", _fake_metadata)
    monkeypatch.setattr(mod, "fetch_features", _fake_features)


def test_read_arcgis_schema_and_rows() -> None:
    node = ReadArcGis({"url": "https://example.invalid/FeatureServer/0"})
    schema = node.infer_schema({})["out"]
    assert schema.geometry_field == "geom"
    assert schema.crs is not None and schema.crs.to_epsg() == 26918
    out = node.run({})["out"]
    assert out.schema.field_names() == ["OBJECTID", "ADDRESS_ID", "FULLADDR", "geom"]
    rows: list[dict[str, object]] = out.to_arrow().to_pylist()
    assert len(rows) == 1
    assert rows[0]["FULLADDR"] == "1 Main St"
