"""Tests for the wizard mapping-suggestion heuristics."""

from __future__ import annotations

from typing import Any

from nineshift.engine.ng911_suggest import suggest_mappings


def _by_target(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {s["target"]: s for s in result["suggestions"]}


def test_frontenac_road_fields_suggest_ranges() -> None:
    fields: list[dict[str, Any]] = [
        {"name": "NAME_FULL"},
        {"name": "STREET_BODY_NAME"},
        {"name": "STREET_TYPE_SUFFIX", "sample_values": ["ROAD", "LANE", "STREET"]},
        {"name": "DIRECTION_PREFIX"},
        {"name": "F_ADDR_L_911"},
        {"name": "T_ADDR_L_911"},
        {"name": "F_ADDR_R_911"},
        {"name": "T_ADDR_R_911"},
        {"name": "PARITY"},
        {"name": "GlobalID"},
    ]
    result = suggest_mappings("RoadCenterLine", fields)
    by_target = _by_target(result)
    assert by_target["St_Name"]["source"] == "STREET_BODY_NAME"
    assert by_target["FromAddr_L"]["source"] == "F_ADDR_L_911"
    assert by_target["ToAddr_R"]["source"] == "T_ADDR_R_911" or "FromAddr_R" in by_target
    assert "GlobalID" in result["local_id_candidates"]


def test_kingston_dual_ranges_prefer_911_set() -> None:
    fields: list[dict[str, Any]] = [
        {"name": "F_ADDR_L"},
        {"name": "F_ADDR_L_911"},
        {"name": "STREET_BODY_NAME"},
    ]
    result = suggest_mappings("RoadCenterLine", fields)
    assert _by_target(result)["FromAddr_L"]["source"] == "F_ADDR_L_911"


def test_value_evidence_suggests_directional() -> None:
    fields: list[dict[str, Any]] = [
        {"name": "HEADING", "sample_values": ["N", "S", "E", "W", "N"]},
    ]
    result = suggest_mappings("SiteStructureAddressPoint", fields)
    by_target = _by_target(result)
    assert by_target["St_PreDir"]["source"] == "HEADING"
    assert by_target["St_PreDir"]["confidence"] == "medium"


def test_word_concepts_suggest_optional_components() -> None:
    fields: list[dict[str, Any]] = [
        {"name": "PRE_MODIFIER"},
        {"name": "POST_DIRECTION"},
    ]
    result = suggest_mappings("SiteStructureAddressPoint", fields)
    by_target = _by_target(result)
    # "St_PreMod" = street name pre modifier; "POST_DIRECTION" = pos dir.
    assert by_target["St_PreMod"]["source"] == "PRE_MODIFIER"
    assert by_target["St_PreMod"]["confidence"] == "medium"
    assert by_target["St_PosDir"]["source"] == "POST_DIRECTION"


def test_value_map_conversions_proposed() -> None:
    fields: list[dict[str, Any]] = [
        {
            "name": "STREET_TYPE_SUFFIX",
            "sample_values": ["ROAD", "ST", "Ave", "Boulevard"],
        },
        {"name": "DIRECTION_PREFIX", "sample_values": ["NORTH", "S.", "West"]},
    ]
    result = suggest_mappings("RoadCenterLine", fields)
    by_target = _by_target(result)
    assert by_target["St_PosTyp"]["value_map"] == {
        "ROAD": "Road",
        "ST": "Street",
        "Ave": "Avenue",
    }
    assert by_target["St_PreDir"]["value_map"] == {"NORTH": "North", "S.": "South"}


def test_parse_candidate_for_full_text_civics() -> None:
    fields: list[dict[str, Any]] = [
        {
            "name": "Location",
            "sample_values": ["2774 HOWE ISLAND DRIVE", "12 COUNTY ROAD 38"],
        },
        {"name": "StreetNumber", "sample_values": ["2774", "12"]},
        {
            "name": "StreetName",
            "sample_values": ["HOWE ISLAND DRIVE", "COUNTY ROAD 38"],
        },
    ]
    result = suggest_mappings("SiteStructureAddressPoint", fields)
    assert result["parse_candidates"] == ["Location"]


def test_no_parse_candidate_when_split_fields_exist() -> None:
    fields: list[dict[str, Any]] = [
        {"name": "STREET_BODY_NAME", "sample_values": ["Main", "King"]},
        {"name": "STREET_TYPE_SUFFIX", "sample_values": ["ST", "AVE"]},
        {"name": "DIRECTION_SUFFIX", "sample_values": ["N", "S"]},
        {"name": "FULL_ADDRESS", "sample_values": ["1 Main St"]},
    ]
    result = suggest_mappings("SiteStructureAddressPoint", fields)
    assert result["parse_candidates"] == []


def test_kawartha_range_and_direction_synonyms() -> None:
    fields: list[dict[str, Any]] = [
        {"name": "StreetNameBody"},
        {"name": "StreetDirectionPrefix"},
        {"name": "StreetDirectionSuffix"},
        {"name": "LNumFirst"},
        {"name": "LNumLast"},
        {"name": "RNumFirst"},
        {"name": "RNumLast"},
    ]
    result = suggest_mappings("RoadCenterLine", fields)
    by_target = _by_target(result)
    assert by_target["St_PreDir"]["source"] == "StreetDirectionPrefix"
    assert by_target["St_PosDir"]["source"] == "StreetDirectionSuffix"
    assert by_target["FromAddr_L"]["source"] == "LNumFirst"
    assert by_target["ToAddr_L"]["source"] == "LNumLast"
    assert by_target["FromAddr_R"]["source"] == "RNumFirst"
    assert by_target["ToAddr_R"]["source"] == "RNumLast"


def test_dotted_abbrev_conversion_proposed() -> None:
    fields: list[dict[str, Any]] = [
        {
            "name": "STREET_TYPE_SUFFIX",
            "sample_values": ["RD.", "AVE.", "St."],
        },
    ]
    result = suggest_mappings("RoadCenterLine", fields)
    assert _by_target(result)["St_PosTyp"]["value_map"] == {
        "RD.": "Road",
        "AVE.": "Avenue",
        "St.": "Street",
    }


def test_parity_word_conversions_proposed() -> None:
    fields: list[dict[str, Any]] = [
        {"name": "PARITY", "sample_values": ["ODD", "EVEN", "NONE"]},
    ]
    result = suggest_mappings("RoadCenterLine", fields)
    # Deterministic words proposed; NONE (no-information sentinel) is not.
    assert _by_target(result)["Parity_R"]["value_map"] == {"ODD": "O", "EVEN": "E"}


def test_unmatched_required_reported() -> None:
    result = suggest_mappings("SiteStructureAddressPoint", [{"name": "STREETNAME"}])
    assert "Country" in result["unmatched_required"]
    assert "St_Name" not in result["unmatched_required"]
