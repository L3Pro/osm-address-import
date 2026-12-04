"""Read-only candidate-package checks against one pinned local OSM extract."""

from __future__ import annotations

import argparse
import json
import xml.etree.ElementTree as ET
from pathlib import Path

from shapely.errors import GEOSException
from shapely.geometry import Point
from shapely.ops import transform

from osm_address_import.address_normalization import (
    NORMALIZATION_VERSION,
    compare_tags,
    package_key,
)
from osm_address_import.building_conflation import local_xy, read_osm, run, sha256
from osm_address_import.validate_candidate_package import validate_file

RULE_VERSION = "existing-building-package-v1"
EXIT_COMPARISON_COMPLETED = 0
EXIT_INVALID_PACKAGE = 2
EXIT_MISSING_OR_STALE_OSM = 3
EXIT_LOCAL_COMPARISON_FAILED = 4
UNVERIFIED = {
    "source_record_integrity": "NOT_VERIFIED",
    "source_license_and_permission": "NOT_VERIFIED",
    "osm_extract_coverage": "NOT_VERIFIED",
    "osm_freshness": "NOT_VERIFIED",
    "source_position_accuracy": "NOT_VERIFIED",
    "human_approval": "NOT_VERIFIED",
    "community_approval": "NOT_VERIFIED",
    "sandbox_validation": "NOT_VERIFIED",
}


def _source_hashes(candidate: dict, snapshots: dict[str, dict]) -> list[dict]:
    refs = candidate.get("source_refs", [])
    ids = (
        {
            ref["snapshot_id"]
            for ref in refs
            if isinstance(ref, dict)
            and isinstance(ref.get("snapshot_id"), str)
            and ref["snapshot_id"] in snapshots
        }
        if isinstance(refs, list)
        else set()
    )
    return [
        {"snapshot_id": identifier, "sha256": snapshots[identifier].get("sha256")}
        for identifier in sorted(ids)
    ]


def _finding(candidate: dict, snapshots: dict[str, dict], structural: dict) -> dict:
    tags = candidate.get("proposed_tags", {})
    tags = tags if isinstance(tags, dict) else {}
    key = package_key(tags)
    return {
        "candidate_id": candidate.get("candidate_id"),
        "requested_operation": candidate.get("operation"),
        "target_osm": candidate.get("target_osm"),
        "source_hashes": _source_hashes(candidate, snapshots),
        "normalized_address_evidence": {
            "normalization_version": NORMALIZATION_VERSION,
            "original": {
                key: tags[key]
                for key in ("addr:housenumber", "addr:street", "addr:unit")
                if key in tags
            },
            "conservative_key": list(key) if key is not None else None,
        },
        "existing_address_evidence": [],
        "geometric_association": None,
        "structural_status": structural["status"],
        "local_osm_checks": "NOT_RUN",
        "validation_status": "REVIEW_REQUIRED",
        "reason_codes": sorted(structural["reason_codes"]),
        "checks_not_verified": dict(UNVERIFIED),
        "import_authorized": False,
    }


def _source_row(candidate: dict, snapshots: dict[str, dict]) -> dict:
    address_ref = next(
        ref for ref in candidate["source_refs"] if ref.get("evidence_role") == "ADDRESS"
    )
    source = snapshots[address_ref["snapshot_id"]]
    tags = candidate["proposed_tags"]
    lon, lat = candidate["source_address_point"]["coordinates"]
    return {
        "schema_version": "1.0",
        "candidate_id": candidate["candidate_id"],
        "source_dataset": source["dataset"],
        "source_record_id": address_ref["record_id"],
        "source_dataset_version": source["release"],
        "source_license": source["license"]["identifier"],
        "source_permission_status": source["license"]["osm_import_permission"],
        "house_number": tags["addr:housenumber"],
        "street_name": tags["addr:street"],
        "street_prefix": "",
        "street_suffix": "",
        "unit": tags.get("addr:unit", ""),
        "city": tags.get("addr:city", ""),
        "state": tags.get("addr:state", ""),
        "zip_code": tags.get("addr:postcode", ""),
        "latitude": lat,
        "longitude": lon,
        "crs": "EPSG:4326",
        "source_location_type": "unknown",
        "positional_accuracy_m": None,
        "original_source_attributes": {},
        "upstream_assessment": None,
    }


def _nearby_address_evidence(
    osm: dict, target: dict, point: Point, tags: dict
) -> list[dict]:
    evidence = []
    center = target["geometry"].centroid
    project = local_xy(center.x, center.y)
    target_m = transform(project, target["geometry"])
    point_m = transform(project, point)
    for address in osm["addresses"]:
        geom_m = transform(project, address["geometry"])
        if geom_m.distance(target_m) > 2 and geom_m.distance(point_m) > 4:
            continue
        existing = address["object"]
        comparison = compare_tags(tags, existing.get("tags", {}))
        evidence.append(
            {
                "osm_type": existing["type"],
                "osm_id": existing["id"],
                "osm_version": existing.get("version"),
                "address_tags": {
                    key: value
                    for key, value in existing.get("tags", {}).items()
                    if key.startswith("addr:")
                },
                "comparison": comparison["relationship"],
                "reason_codes": comparison["reason_codes"],
            }
        )
    return sorted(evidence, key=lambda item: (item["osm_type"], item["osm_id"]))


def _check_existing(candidate: dict, finding: dict, osm: dict, legacy: dict) -> None:
    target_ref = candidate["target_osm"]
    key = f"{target_ref['type']}/{target_ref['id']}"
    target = next(
        (building for building in osm["buildings"] if building["key"] == key), None
    )
    reasons = set(finding["reason_codes"])
    if target is None:
        reasons.add(
            "INVALID_TARGET_GEOMETRY"
            if key in osm["invalid_buildings"]
            else "TARGET_BUILDING_NOT_IN_EXTRACT"
        )
        finding["validation_status"] = "MISSING_OR_STALE_EVIDENCE"
    elif target["object"].get("version") != target_ref["version"]:
        reasons.add("STALE_OSM_TARGET_VERSION")
        finding["validation_status"] = "MISSING_OR_STALE_EVIDENCE"
    else:
        point = Point(*candidate["source_address_point"]["coordinates"])
        inside = target["geometry"].contains(point)
        finding["geometric_association"] = {
            "target_contains_point": inside,
            "spatial_relationship": legacy["spatial_relationship"],
            "associated_osm_buildings": legacy["associated_osm_buildings"],
            "competing_buildings": legacy["competing_candidate_buildings"],
        }
        finding["existing_address_evidence"] = _nearby_address_evidence(
            osm, target, point, candidate["proposed_tags"]
        )
        finding["local_osm_checks"] = "CHECKED"
        if not inside or key not in legacy["associated_osm_buildings"]:
            reasons.add("TARGET_ASSOCIATION_AMBIGUOUS")
        if legacy["primary_decision"] in (
            "REVIEW_SPATIAL_AMBIGUITY",
            "REVIEW_NO_BUILDING",
        ):
            reasons.update(
                code
                for code in legacy["reason_codes"]
                if code
                not in (
                    "UNSUPPORTED_SOURCE_POSITION_TYPE",
                    "INSUFFICIENT_POSITIONAL_ACCURACY",
                )
            )
        if legacy["primary_decision"] == "REVIEW_MULTIPLE_ADDRESSES":
            reasons.add("MULTIPLE_BUILDING_ADDRESSES")
        if legacy["primary_decision"] in ("SOURCE_INVALID", "SOURCE_DUPLICATE"):
            reasons.add("SOURCE_EVIDENCE_REQUIRES_REVIEW")
        target_tags = target["object"].get("tags", {})
        if any(key.startswith("addr:") for key in target_tags):
            if not (
                target_tags.get("addr:housenumber") and target_tags.get("addr:street")
            ):
                reasons.add("EXISTING_TARGET_ADDRESS_TAGS_INCOMPLETE")
            else:
                comparison = compare_tags(candidate["proposed_tags"], target_tags)
                if comparison["relationship"] == "UNCERTAIN":
                    reasons.add("AMBIGUOUS_ADDRESS_NORMALIZATION")
                elif comparison["relationship"] == "DIFFERENT":
                    reasons.add("CONFLICTING_TARGET_ADDRESS")
        comparisons = {
            item["comparison"] for item in finding["existing_address_evidence"]
        }
        if "UNCERTAIN" in comparisons:
            reasons.add("AMBIGUOUS_ADDRESS_NORMALIZATION")
        if "DIFFERENT" in comparisons:
            reasons.add("NEARBY_OSM_ADDRESS_CONFLICT")
        if "EXACT" in comparisons:
            reasons.add("ADDRESS_ALREADY_MAPPED_IN_OSM_EXTRACT")
        if reasons == {"ADDRESS_ALREADY_MAPPED_IN_OSM_EXTRACT"}:
            finding["validation_status"] = "NO_EDIT_NEEDED"
        else:
            finding["validation_status"] = "REVIEW_REQUIRED"
            if not reasons:
                reasons.add("SOURCE_POSITION_AND_RIGHTS_NOT_VERIFIED")
    finding["reason_codes"] = sorted(reasons)


def check_package(package_path: Path, osm_path: Path) -> dict:
    """Recheck local OSM facts without treating a package as edit authorization."""
    structural = validate_file(package_path)
    osm_hash = sha256(osm_path) if osm_path.is_file() else None
    result = {
        "schema_version": "1.0.0",
        "rule_version": RULE_VERSION,
        "package_id": structural["package_id"],
        "package_sha256": structural["input_sha256"],
        "osm_file_sha256": osm_hash,
        "structural_status": structural["status"],
        "candidate_findings": [],
        "import_authorized": False,
    }
    if structural["reason_codes"] == ["INVALID_JSON"]:
        result["reason_codes"] = ["INVALID_PACKAGE_JSON"]
        return result
    package = json.loads(package_path.read_text(encoding="utf-8"))
    if not isinstance(package, dict):
        result["reason_codes"] = ["INVALID_PACKAGE_STRUCTURE"]
        return result
    source_snapshots = package.get("source_snapshots", [])
    source_snapshots = source_snapshots if isinstance(source_snapshots, list) else []
    snapshots = {
        item["snapshot_id"]: item
        for item in source_snapshots
        if isinstance(item, dict) and isinstance(item.get("snapshot_id"), str)
    }
    package_invalid = bool(structural["reason_codes"])
    osm = None
    parse_error = False
    if osm_hash is None:
        parse_error = True
    else:
        try:
            osm = read_osm(osm_path)
        except (
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            AttributeError,
            ET.ParseError,
            GEOSException,
        ):
            parse_error = True
    ready, ready_candidates, ready_findings = [], [], []
    candidates = package.get("candidates", [])
    if not isinstance(candidates, list):
        candidates = []
    for index, candidate in enumerate(candidates):
        if not isinstance(candidate, dict):
            continue
        checked = structural["candidate_results"][index]
        finding = _finding(candidate, snapshots, checked)
        result["candidate_findings"].append(finding)
        if package_invalid or checked["status"] != "STRUCTURALLY_VALID":
            finding["validation_status"] = (
                "INVALID_EVIDENCE"
                if (package_invalid or checked["status"] == "INVALID")
                else "REVIEW_REQUIRED"
            )
            continue
        if candidate["operation"] == "MANUAL_REVIEW_ONLY":
            finding["validation_status"] = "REVIEW_REQUIRED"
            finding["reason_codes"] = ["MANUAL_REVIEW_ONLY"]
            continue
        if candidate["operation"] != "ADD_ADDRESS_TO_EXISTING_BUILDING":
            finding["validation_status"] = "NOT_IMPLEMENTED"
            finding["reason_codes"] = ["BUILDING_CREATE_OSM_CHECK_NOT_IMPLEMENTED"]
            continue
        snapshot = snapshots[candidate["conflict_evidence"]["osm_snapshot_id"]]
        if osm_hash is None:
            finding["validation_status"] = "MISSING_OR_STALE_EVIDENCE"
            finding["reason_codes"] = ["OSM_FILE_MISSING"]
        elif snapshot["sha256"] != result["osm_file_sha256"]:
            finding["validation_status"] = "MISSING_OR_STALE_EVIDENCE"
            finding["reason_codes"] = ["OSM_SNAPSHOT_HASH_MISMATCH"]
        elif parse_error:
            finding["validation_status"] = "MISSING_OR_STALE_EVIDENCE"
            finding["reason_codes"] = ["OSM_SNAPSHOT_PARSE_FAILED"]
        else:
            ready.append(_source_row(candidate, snapshots))
            ready_candidates.append(candidate)
            ready_findings.append(finding)
    if ready:
        try:
            decisions, _, _, _, _ = run(ready, osm, allow_missing_locality=True)
        except (
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            AssertionError,
            GEOSException,
        ):
            for finding in ready_findings:
                finding["validation_status"] = "MISSING_OR_STALE_EVIDENCE"
                finding["reason_codes"] = ["OSM_COMPARISON_FAILED"]
        else:
            for candidate, finding, legacy in zip(
                ready_candidates, ready_findings, decisions
            ):
                _check_existing(candidate, finding, osm, legacy)
    result["candidate_findings"].sort(key=lambda item: str(item["candidate_id"] or ""))
    return result


def _exit_code(report: dict) -> int:
    """Classify command completion without changing candidate eligibility findings."""
    if report["structural_status"] != "STRUCTURALLY_VALID":
        return EXIT_INVALID_PACKAGE
    findings = report["candidate_findings"]
    if any("OSM_COMPARISON_FAILED" in item["reason_codes"] for item in findings):
        return EXIT_LOCAL_COMPARISON_FAILED
    if any(
        item["validation_status"] == "MISSING_OR_STALE_EVIDENCE" for item in findings
    ):
        return EXIT_MISSING_OR_STALE_OSM
    return EXIT_COMPARISON_COMPLETED


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=Path)
    parser.add_argument("--osm", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    report = check_package(args.package, args.osm)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "output": str(args.output),
                "candidates": len(report["candidate_findings"]),
            },
            sort_keys=True,
        )
    )
    return _exit_code(report)


if __name__ == "__main__":
    raise SystemExit(main())
