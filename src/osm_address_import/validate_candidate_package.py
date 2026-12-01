"""Offline, read-only validation of proposed OSM improvement candidate packages.

This module does not inspect current OSM, verify licenses, or authorize edits.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from shapely.errors import GEOSException
from shapely.geometry import shape

VALIDATION_VERSION = "1.0.0"
SCHEMA_PATH = (
    Path(__file__).resolve().parents[2]
    / "schemas/osm_improvement_candidate_v1.schema.json"
)
EXTERNAL_CHECKS = {
    "source_license": "NOT_VERIFIED",
    "source_permission": "NOT_VERIFIED",
    "source_record_integrity": "NOT_VERIFIED",
    "current_osm_and_duplicates": "NOT_VERIFIED",
    "human_approval": "NOT_VERIFIED",
    "community_approval": "NOT_VERIFIED",
    "sandbox_validation": "NOT_VERIFIED",
}
REVIEW_DECISIONS = {
    "APPROVED": "APPROVE",
    "MODIFIED": "MODIFY",
    "REJECTED": "REJECT",
    "DEFERRED": "DEFER",
}
ADDRESS_OPERATIONS = {
    "CREATE_BUILDING_WITH_ADDRESS",
    "ADD_ADDRESS_TO_EXISTING_BUILDING",
}
CREATE_OPERATIONS = {"CREATE_BUILDING_WITH_ADDRESS", "CREATE_BUILDING_ONLY"}


def proposal_sha256(candidate: dict) -> str:
    """Hash the exact evidence/proposal reviewed, excluding only review and authorization."""
    proposal = {
        key: value
        for key, value in candidate.items()
        if key not in {"review", "import_authorized"}
    }
    canonical = json.dumps(
        proposal,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _schema_issue(error) -> str:
    if error.validator == "const" and list(error.path) == ["schema_version"]:
        return "UNSUPPORTED_SCHEMA_VERSION"
    if error.validator == "enum" and "operation" in error.path:
        return "UNSUPPORTED_OPERATION"
    if error.validator == "const" and "import_authorized" in error.path:
        return "IMPORT_AUTHORIZATION_PROHIBITED"
    if error.validator == "additionalProperties":
        return "UNRECOGNIZED_FIELD"
    if error.validator == "required":
        return "MISSING_REQUIRED_FIELD"
    return "SCHEMA_INVALID"


def _geometry_codes(geometry: dict) -> set[str]:
    codes: set[str] = set()
    if not isinstance(geometry, dict) or geometry.get("type") not in {
        "Polygon",
        "MultiPolygon",
    }:
        return {"INVALID_BUILDING_GEOMETRY"}
    polygons = (
        [geometry.get("coordinates")]
        if geometry["type"] == "Polygon"
        else geometry.get("coordinates")
    )
    if not isinstance(polygons, list) or not polygons:
        return {"INVALID_BUILDING_GEOMETRY"}
    try:
        for polygon in polygons:
            for ring in polygon:
                if len(ring) < 4 or ring[0] != ring[-1]:
                    codes.add("UNCLOSED_POLYGON_RING")
        if codes:
            return codes
        footprint = shape(geometry)
        if footprint.is_empty or not footprint.is_valid or footprint.area <= 0:
            codes.add("INVALID_BUILDING_GEOMETRY")
    except (TypeError, ValueError, IndexError, KeyError, GEOSException):
        codes.add("INVALID_BUILDING_GEOMETRY")
    return codes


def _address_key(tags: dict) -> tuple[str, str, str] | None:
    """Conservative exact key; advanced street equivalence belongs in a later public PR."""
    house = tags.get("addr:housenumber")
    street = tags.get("addr:street")
    if (
        not isinstance(house, str)
        or not isinstance(street, str)
        or not house.strip()
        or not street.strip()
    ):
        return None
    unit = tags.get("addr:unit", "")
    if not isinstance(unit, str):
        return None
    return tuple(" ".join(value.split()).casefold() for value in (house, street, unit))


def _source_role_codes(refs: object, operation: object) -> set[str]:
    """Check proposal evidence roles without assigning meaning to dataset kinds."""
    if not isinstance(refs, list) or not isinstance(operation, str):
        return set()
    by_role: dict[str, set[tuple]] = defaultdict(set)
    for ref in refs:
        if isinstance(ref, dict) and isinstance(ref.get("evidence_role"), str):
            identity = (ref.get("snapshot_id"), ref.get("record_id"))
            if all(isinstance(value, str) for value in identity):
                by_role[ref["evidence_role"]].add(identity)
    codes = set()
    if operation in CREATE_OPERATIONS and not by_role["BUILDING_GEOMETRY"]:
        codes.add("BUILDING_GEOMETRY_EVIDENCE_MISSING")
    if operation in ADDRESS_OPERATIONS and not by_role["ADDRESS"]:
        codes.add("ADDRESS_EVIDENCE_MISSING")
    if (
        operation == "CREATE_BUILDING_WITH_ADDRESS"
        and by_role["BUILDING_GEOMETRY"] & by_role["ADDRESS"]
    ):
        codes.add("GEOMETRY_ADDRESS_EVIDENCE_NOT_INDEPENDENT")
    return codes


def _building_address_relationship_codes(geometry: object, point: object) -> set[str]:
    """Check only the two supplied geometries; no OSM lookup or eligibility claim."""
    if not isinstance(geometry, dict) or not isinstance(point, dict):
        return set()  # JSON Schema reports absent or wrong geometry types.
    if _geometry_codes(geometry):
        return set()  # Invalid footprints already have a stronger finding.
    try:
        footprint = shape(geometry)
        address = shape(point)
        if address.geom_type != "Point" or address.is_empty:
            return set()
        if footprint.contains(address):
            return set()
        if footprint.touches(address):
            return {"ADDRESS_POINT_ON_PROPOSED_BUILDING_BOUNDARY"}
        return {"ADDRESS_POINT_OUTSIDE_PROPOSED_BUILDING"}
    except (TypeError, ValueError, IndexError, KeyError, GEOSException):
        return set()  # Malformed coordinates are reported by JSON Schema.


def validate_package(data: object, input_sha256: str) -> dict:
    """Return deterministic structural findings; external facts stay NOT_VERIFIED."""
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    package = data if isinstance(data, dict) else {}
    candidates = package.get("candidates", [])
    candidates = candidates if isinstance(candidates, list) else []
    snapshots = package.get("source_snapshots", [])
    snapshots = snapshots if isinstance(snapshots, list) else []
    package_codes: set[str] = set()
    candidate_codes: list[set[str]] = [set() for _ in candidates]

    for error in validator.iter_errors(data):
        path = list(error.path)
        code = _schema_issue(error)
        if len(path) >= 2 and path[0] == "candidates" and isinstance(path[1], int):
            candidate_codes[path[1]].add(code)
        else:
            package_codes.add(code)

    snapshot_ids: dict[str, dict] = {}
    for snapshot in snapshots:
        if not isinstance(snapshot, dict):
            continue
        identifier = snapshot.get("snapshot_id")
        if not isinstance(identifier, str):
            continue
        if identifier in snapshot_ids:
            package_codes.add("DUPLICATE_SNAPSHOT_ID")
        snapshot_ids[identifier] = snapshot

    candidate_ids: dict[str, list[int]] = defaultdict(list)
    addresses: dict[tuple[str, str, str], list[int]] = defaultdict(list)
    building_addresses: dict[str, set[tuple[str, str, str]]] = defaultdict(set)
    building_members: dict[str, list[int]] = defaultdict(list)
    source_records: dict[tuple[str, str, str], list[int]] = defaultdict(list)
    for index, candidate in enumerate(candidates):
        if not isinstance(candidate, dict):
            continue
        codes = candidate_codes[index]
        identifier = candidate.get("candidate_id")
        if isinstance(identifier, str):
            candidate_ids[identifier].append(index)
        operation = candidate.get("operation")
        operation = operation if isinstance(operation, str) else None
        refs = candidate.get("source_refs", [])
        codes.update(_source_role_codes(refs, operation))
        if isinstance(refs, list):
            for ref in refs:
                if not isinstance(ref, dict):
                    continue
                snapshot_id = ref.get("snapshot_id")
                if not isinstance(snapshot_id, str) or snapshot_id not in snapshot_ids:
                    codes.add("SOURCE_SNAPSHOT_REFERENCE_MISSING")
                else:
                    license_data = snapshot_ids[snapshot_id].get("license")
                    if isinstance(license_data, dict):
                        if license_data.get("usage_rights") == "prohibited":
                            codes.add("SOURCE_USAGE_PROHIBITED")
                        if license_data.get("redistribution_rights") != "permitted":
                            codes.add("SOURCE_REDISTRIBUTION_NOT_CLEARED")
                key = (
                    str(snapshot_id),
                    str(ref.get("identity_kind")),
                    str(ref.get("record_id")),
                )
                source_records[key].append(index)
        evidence = candidate.get("conflict_evidence", {})
        if isinstance(evidence, dict):
            osm_id = evidence.get("osm_snapshot_id")
            if (
                not isinstance(osm_id, str)
                or osm_id not in snapshot_ids
                or snapshot_ids[osm_id].get("source_kind") != "OSM"
            ):
                codes.add("OSM_SNAPSHOT_REFERENCE_MISSING")
            if evidence.get("reason_codes") and operation != "MANUAL_REVIEW_ONLY":
                codes.add("DECLARED_CONFLICT_REQUIRES_REVIEW")
        target = candidate.get("target_osm")
        if operation == "ADD_ADDRESS_TO_EXISTING_BUILDING" and isinstance(target, dict):
            target_key = f"{target.get('type')}/{target.get('id')}"
            nearby = (
                evidence.get("nearby_osm", []) if isinstance(evidence, dict) else []
            )
            if isinstance(nearby, list):
                for observed in nearby:
                    if (
                        isinstance(observed, dict)
                        and observed.get("type") == target.get("type")
                        and observed.get("id") == target.get("id")
                        and observed.get("version") != target.get("version")
                    ):
                        codes.add("OSM_TARGET_VERSION_MISMATCH")
        elif operation in CREATE_OPERATIONS and isinstance(
            candidate.get("proposed_geometry"), dict
        ):
            target_key = "geometry:" + proposal_sha256(
                {"geometry": candidate["proposed_geometry"]}
            )
        else:
            target_key = None
        if operation in CREATE_OPERATIONS:
            codes.update(_geometry_codes(candidate.get("proposed_geometry")))
        if operation == "CREATE_BUILDING_WITH_ADDRESS":
            codes.update(
                _building_address_relationship_codes(
                    candidate.get("proposed_geometry"),
                    candidate.get("source_address_point"),
                )
            )
        if operation in ADDRESS_OPERATIONS:
            key = (
                _address_key(candidate.get("proposed_tags", {}))
                if isinstance(candidate.get("proposed_tags"), dict)
                else None
            )
            if key is None:
                codes.add("ADDRESS_INCOMPLETE")
            else:
                addresses[key].append(index)
                if target_key:
                    building_addresses[target_key].add(key)
                    building_members[target_key].append(index)
        if operation in {
            "CREATE_BUILDING_WITH_ADDRESS",
            "CREATE_BUILDING_ONLY",
            "ADD_ADDRESS_TO_EXISTING_BUILDING",
        }:
            for ref in refs if isinstance(refs, list) else []:
                if not isinstance(ref, dict):
                    continue
                source_id = ref.get("snapshot_id")
                snapshot = (
                    snapshot_ids.get(source_id, {})
                    if isinstance(source_id, str)
                    else {}
                )
                permission = (
                    snapshot.get("license", {}).get("osm_import_permission")
                    if isinstance(snapshot.get("license"), dict)
                    else None
                )
                if permission != "cleared":
                    codes.add("SOURCE_PERMISSION_NOT_CLEARED")
                usage = (
                    snapshot.get("license", {}).get("usage_rights")
                    if isinstance(snapshot.get("license"), dict)
                    else None
                )
                if usage != "permitted":
                    codes.add("SOURCE_USAGE_NOT_CLEARED_FOR_EDIT")
        review = candidate.get("review", {})
        if isinstance(review, dict):
            status = review.get("status")
            decisions = review.get("decisions", [])
            if status in REVIEW_DECISIONS and isinstance(decisions, list) and decisions:
                if (
                    not isinstance(decisions[-1], dict)
                    or decisions[-1].get("decision") != REVIEW_DECISIONS[status]
                ):
                    codes.add("REVIEW_STATUS_INCONSISTENT")
                for decision in decisions:
                    try:
                        if decision.get("proposal_sha256") != proposal_sha256(
                            candidate
                        ):
                            codes.add("REVIEW_PROPOSAL_HASH_MISMATCH")
                    except (AttributeError, TypeError, ValueError):
                        codes.add("REVIEW_PROPOSAL_HASH_MISMATCH")

    for indices in candidate_ids.values():
        if len(indices) > 1:
            for index in indices:
                candidate_codes[index].add("DUPLICATE_CANDIDATE_ID")
    for indices in source_records.values():
        if len(set(indices)) > 1:
            for index in indices:
                candidate_codes[index].add("SOURCE_RECORD_REUSED")
    for indices in addresses.values():
        if len(indices) > 1:
            for index in indices:
                candidate_codes[index].add("DUPLICATE_PACKAGE_ADDRESS")
    for building_key, keys in building_addresses.items():
        if len(keys) > 1:
            for index in building_members[building_key]:
                candidate_codes[index].add("MULTIPLE_PACKAGE_ADDRESSES_FOR_BUILDING")

    blocked_codes = {
        "SOURCE_PERMISSION_NOT_CLEARED",
        "SOURCE_USAGE_PROHIBITED",
        "SOURCE_USAGE_NOT_CLEARED_FOR_EDIT",
        "SOURCE_REDISTRIBUTION_NOT_CLEARED",
        "DECLARED_CONFLICT_REQUIRES_REVIEW",
        "ADDRESS_POINT_ON_PROPOSED_BUILDING_BOUNDARY",
        "ADDRESS_POINT_OUTSIDE_PROPOSED_BUILDING",
    }
    results = []
    for index, candidate in enumerate(candidates):
        codes = candidate_codes[index]
        status = (
            "INVALID"
            if codes - blocked_codes
            else "BLOCKED"
            if codes
            else "STRUCTURALLY_VALID"
        )
        results.append(
            {
                "candidate_id": candidate.get("candidate_id")
                if isinstance(candidate, dict)
                else None,
                "status": status,
                "reason_codes": sorted(codes),
                "external_checks": dict(EXTERNAL_CHECKS),
                "import_authorized": False,
            }
        )
    overall = (
        "INVALID"
        if package_codes or any(r["status"] == "INVALID" for r in results)
        else "BLOCKED"
        if any(r["status"] == "BLOCKED" for r in results)
        else "STRUCTURALLY_VALID"
    )
    return {
        "schema_version": "1.0.0",
        "validation_version": VALIDATION_VERSION,
        "package_id": package.get("package_id")
        if isinstance(package.get("package_id"), str)
        else None,
        "input_sha256": input_sha256,
        "status": overall,
        "reason_codes": sorted(package_codes),
        "candidate_results": results,
        "external_checks": dict(EXTERNAL_CHECKS),
        "import_authorized": False,
    }


def validate_file(path: Path) -> dict:
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()

    def reject_non_json_number(value: str):
        raise ValueError(f"non-JSON number: {value}")

    def reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict:
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON key: {key}")
            result[key] = value
        return result

    try:
        data = json.loads(
            raw,
            parse_constant=reject_non_json_number,
            object_pairs_hook=reject_duplicate_keys,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return {
            "schema_version": "1.0.0",
            "validation_version": VALIDATION_VERSION,
            "package_id": None,
            "input_sha256": digest,
            "status": "INVALID",
            "reason_codes": ["INVALID_JSON"],
            "candidate_results": [],
            "external_checks": dict(EXTERNAL_CHECKS),
            "import_authorized": False,
        }
    return validate_package(data, digest)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.input.resolve() == args.output.resolve():
        parser.error("input and output must differ")
    report = validate_file(args.input)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(json.dumps({"status": report["status"], "output": str(args.output)}))
    return {"STRUCTURALLY_VALID": 0, "INVALID": 2, "BLOCKED": 3}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
