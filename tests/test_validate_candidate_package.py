"""Synthetic, offline checks for the public candidate-package validator."""

import copy
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from osm_address_import.validate_candidate_package import (
    _address_key,
    proposal_sha256,
    validate_file,
    validate_package,
)

FIXTURE = ROOT / "tests/fixtures/osm_improvement_candidate_v1.synthetic.json"


def fixture():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def check(value):
    return validate_package(value, "0" * 64)


def candidate_codes(report, index=0):
    return report["candidate_results"][index]["reason_codes"]


class CandidatePackageTests(unittest.TestCase):
    def test_synthetic_normalization_policy_edges(self):
        cases = json.loads(
            (
                ROOT / "tests/fixtures/address_normalization_policy_v1.synthetic.json"
            ).read_text()
        )
        for case in cases:
            with self.subTest(case=case["name"]):
                self.assertEqual(
                    _address_key(case["left"]) == _address_key(case["right"]),
                    case["same"],
                )

    def test_all_four_operations_are_structurally_valid_but_not_authorized(self):
        report = validate_file(FIXTURE)
        self.assertEqual(report["status"], "STRUCTURALLY_VALID")
        self.assertEqual(len(report["candidate_results"]), 4)
        self.assertEqual(
            report["input_sha256"], hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
        )
        self.assertFalse(report["import_authorized"])
        for candidate in report["candidate_results"]:
            self.assertEqual(candidate["status"], "STRUCTURALLY_VALID")
            self.assertFalse(candidate["import_authorized"])
            self.assertEqual(
                set(candidate["external_checks"].values()), {"NOT_VERIFIED"}
            )

    def test_report_is_deterministic_and_cli_offline(self):
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / "first.json"
            second = Path(directory) / "second.json"
            command = [
                sys.executable,
                "-m",
                "osm_address_import.validate_candidate_package",
                "--input",
                str(FIXTURE),
                "--output",
            ]
            for target in (first, second):
                result = subprocess.run(
                    command + [str(target)],
                    cwd=ROOT,
                    env={"PYTHONPATH": str(ROOT / "src")},
                    check=True,
                    capture_output=True,
                    text=True,
                )
                self.assertIn("STRUCTURALLY_VALID", result.stdout)
            self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_cli_writes_report_before_nonzero_invalid_or_blocked_exit(self):
        cases = []
        invalid = fixture()
        invalid["candidates"][0]["operation"] = "UNSUPPORTED_EDIT"
        cases.append((invalid, "INVALID", 2, "UNSUPPORTED_OPERATION"))
        blocked = fixture()
        blocked["source_snapshots"][0]["license"]["osm_import_permission"] = (
            "not_cleared"
        )
        cases.append((blocked, "BLOCKED", 3, "SOURCE_PERMISSION_NOT_CLEARED"))
        with tempfile.TemporaryDirectory() as directory:
            for index, (package, status, exit_code, reason) in enumerate(cases):
                with self.subTest(status=status):
                    source = Path(directory) / f"input-{index}.json"
                    output = Path(directory) / f"report-{index}.json"
                    source.write_text(json.dumps(package), encoding="utf-8")
                    result = subprocess.run(
                        [
                            sys.executable,
                            "-m",
                            "osm_address_import.validate_candidate_package",
                            "--input",
                            str(source),
                            "--output",
                            str(output),
                        ],
                        check=False,
                        cwd=ROOT,
                        env={"PYTHONPATH": str(ROOT / "src")},
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(result.returncode, exit_code)
                    self.assertTrue(output.is_file())
                    report = json.loads(output.read_text(encoding="utf-8"))
                    self.assertEqual(report["status"], status)
                    self.assertFalse(report["import_authorized"])
                    all_codes = report["reason_codes"] + [
                        code
                        for candidate in report["candidate_results"]
                        for code in candidate["reason_codes"]
                    ]
                    self.assertIn(reason, all_codes)

    def test_operation_evidence_roles_and_source_kind_extensibility(self):
        item = fixture()
        item["source_snapshots"][0]["source_kind"] = "COUNTY_BUILDING_FOOTPRINTS"
        self.assertEqual(candidate_codes(check(item)), [])

        item = fixture()
        del item["candidates"][0]["source_refs"][1]["evidence_role"]
        self.assertIn("ADDRESS_EVIDENCE_MISSING", candidate_codes(check(item)))
        item = fixture()
        del item["candidates"][1]["source_refs"][0]["evidence_role"]
        self.assertIn(
            "BUILDING_GEOMETRY_EVIDENCE_MISSING", candidate_codes(check(item), 1)
        )
        item = fixture()
        del item["candidates"][2]["source_refs"][0]["evidence_role"]
        self.assertIn("ADDRESS_EVIDENCE_MISSING", candidate_codes(check(item), 2))

        item = fixture()
        combined = item["candidates"][0]
        combined["source_refs"][1]["snapshot_id"] = combined["source_refs"][0][
            "snapshot_id"
        ]
        combined["source_refs"][1]["record_id"] = combined["source_refs"][0][
            "record_id"
        ]
        self.assertIn(
            "GEOMETRY_ADDRESS_EVIDENCE_NOT_INDEPENDENT", candidate_codes(check(item))
        )

    def test_combined_point_outside_or_on_footprint_requires_spatial_review(self):
        for coordinates, expected in [
            ([0.005, 0.005], "ADDRESS_POINT_OUTSIDE_PROPOSED_BUILDING"),
            ([0, 0.0005], "ADDRESS_POINT_ON_PROPOSED_BUILDING_BOUNDARY"),
        ]:
            with self.subTest(coordinates=coordinates):
                item = fixture()
                item["candidates"][0]["source_address_point"]["coordinates"] = (
                    coordinates
                )
                report = check(item)
                result = report["candidate_results"][0]
                self.assertEqual(result["status"], "BLOCKED")
                self.assertIn(expected, result["reason_codes"])
                self.assertEqual(
                    result["external_checks"]["current_osm_and_duplicates"],
                    "NOT_VERIFIED",
                )
                self.assertFalse(result["import_authorized"])

    def test_missing_and_mismatched_source_references(self):
        item = fixture()
        item["candidates"][0]["source_refs"][0]["snapshot_id"] = "missing"
        self.assertIn("SOURCE_SNAPSHOT_REFERENCE_MISSING", candidate_codes(check(item)))
        item = fixture()
        item["candidates"][0]["conflict_evidence"]["osm_snapshot_id"] = (
            "synthetic-addresses-v1"
        )
        self.assertIn("OSM_SNAPSHOT_REFERENCE_MISSING", candidate_codes(check(item)))
        item = fixture()
        item["source_snapshots"][0]["sha256"] = "not-a-sha256"
        self.assertEqual(check(item)["status"], "INVALID")
        item = fixture()
        del item["source_snapshots"][0]["license"]["permission_evidence_url"]
        self.assertIn("MISSING_REQUIRED_FIELD", check(item)["reason_codes"])

    def test_duplicate_candidate_and_source_ids(self):
        item = fixture()
        item["candidates"][1]["candidate_id"] = item["candidates"][0]["candidate_id"]
        report = check(item)
        self.assertIn("DUPLICATE_CANDIDATE_ID", candidate_codes(report, 0))
        self.assertIn("DUPLICATE_CANDIDATE_ID", candidate_codes(report, 1))
        item = fixture()
        item["source_snapshots"].append(copy.deepcopy(item["source_snapshots"][0]))
        self.assertIn("DUPLICATE_SNAPSHOT_ID", check(item)["reason_codes"])
        item = fixture()
        item["candidates"][1]["source_refs"] = copy.deepcopy(
            item["candidates"][0]["source_refs"][:1]
        )
        self.assertIn("SOURCE_RECORD_REUSED", candidate_codes(check(item), 1))

    def test_geometry_validation(self):
        item = fixture()
        item["candidates"][0]["proposed_geometry"]["coordinates"][0][-1] = [
            0.001,
            0.002,
        ]
        self.assertIn("UNCLOSED_POLYGON_RING", candidate_codes(check(item)))
        item = fixture()
        item["candidates"][0]["proposed_geometry"]["coordinates"][0][1][0] = 181
        self.assertEqual(check(item)["candidate_results"][0]["status"], "INVALID")
        item = fixture()
        item["candidates"][0]["proposed_geometry"]["coordinates"] = [
            [[0, 0], [0.001, 0.001], [0, 0.001], [0.001, 0], [0, 0]]
        ]
        self.assertIn("INVALID_BUILDING_GEOMETRY", candidate_codes(check(item)))
        item = fixture()
        item["candidates"][0]["proposed_geometry"]["coordinates"] = [
            [[0, 0], [0.001, 0], [0.002, 0], [0, 0]]
        ]
        self.assertIn("INVALID_BUILDING_GEOMETRY", candidate_codes(check(item)))

    def test_missing_address_attributes_and_target_version(self):
        item = fixture()
        del item["candidates"][0]["proposed_tags"]["addr:street"]
        self.assertIn("ADDRESS_INCOMPLETE", candidate_codes(check(item)))
        item = fixture()
        del item["candidates"][2]["target_osm"]["version"]
        self.assertIn("MISSING_REQUIRED_FIELD", candidate_codes(check(item), 2))
        item = fixture()
        item["candidates"][2]["target_osm"]["version"] = 1
        self.assertIn("OSM_TARGET_VERSION_MISMATCH", candidate_codes(check(item), 2))
        item = fixture()
        item["candidates"][2]["target_osm"]["type"] = "node"
        self.assertEqual(check(item)["candidate_results"][2]["status"], "INVALID")

    def test_duplicate_address_and_multiple_addresses_per_building(self):
        item = fixture()
        other = copy.deepcopy(item["candidates"][2])
        other["candidate_id"] = "second-address"
        other["source_refs"][0]["record_id"] = "address-c"
        item["candidates"].append(other)
        self.assertIn("DUPLICATE_PACKAGE_ADDRESS", candidate_codes(check(item), 2))
        other["proposed_tags"]["addr:housenumber"] = "20"
        report = check(item)
        self.assertIn(
            "MULTIPLE_PACKAGE_ADDRESSES_FOR_BUILDING", candidate_codes(report, 2)
        )
        self.assertIn(
            "MULTIPLE_PACKAGE_ADDRESSES_FOR_BUILDING", candidate_codes(report, 4)
        )

    def test_declared_existing_osm_conflict_blocks_without_claiming_current_verification(
        self,
    ):
        item = fixture()
        item["candidates"][2]["conflict_evidence"]["reason_codes"] = [
            "EXISTING_OSM_ADDRESS"
        ]
        report = check(item)
        self.assertEqual(report["candidate_results"][2]["status"], "BLOCKED")
        self.assertIn("DECLARED_CONFLICT_REQUIRES_REVIEW", candidate_codes(report, 2))
        self.assertEqual(
            report["candidate_results"][2]["external_checks"][
                "current_osm_and_duplicates"
            ],
            "NOT_VERIFIED",
        )

    def test_unsupported_operations_fields_and_versions(self):
        item = fixture()
        item["candidates"][0]["operation"] = "UPLOAD_NOW"
        self.assertIn("UNSUPPORTED_OPERATION", candidate_codes(check(item)))
        item = fixture()
        item["candidates"][0]["private_score"] = 0.9
        self.assertIn("UNRECOGNIZED_FIELD", candidate_codes(check(item)))
        item = fixture()
        item["schema_version"] = "2.0.0"
        self.assertIn("UNSUPPORTED_SCHEMA_VERSION", check(item)["reason_codes"])

    def test_review_decision_and_exact_proposal_hash(self):
        item = fixture()
        candidate = item["candidates"][0]
        candidate["review"] = {
            "status": "APPROVED",
            "decisions": [
                {
                    "reviewer_id": "synthetic-reviewer",
                    "decision": "APPROVE",
                    "reviewed_at": "2026-12-01T00:00:00Z",
                    "proposal_sha256": proposal_sha256(candidate),
                    "notes": "Synthetic review only",
                }
            ],
        }
        self.assertEqual(candidate_codes(check(item)), [])
        candidate["review"]["decisions"][0]["decision"] = "REJECT"
        self.assertIn("REVIEW_STATUS_INCONSISTENT", candidate_codes(check(item)))
        candidate["review"]["decisions"][0]["decision"] = "APPROVE"
        candidate["proposed_tags"]["addr:housenumber"] = "14"
        self.assertIn("REVIEW_PROPOSAL_HASH_MISMATCH", candidate_codes(check(item)))

    def test_permission_and_authorization_denial(self):
        item = fixture()
        item["source_snapshots"][0]["license"]["osm_import_permission"] = "not_cleared"
        del item["source_snapshots"][0]["license"]["permission_evidence_url"]
        report = check(item)
        self.assertEqual(report["candidate_results"][0]["status"], "BLOCKED")
        self.assertIn("SOURCE_PERMISSION_NOT_CLEARED", candidate_codes(report))
        item = fixture()
        item["import_authorized"] = True
        self.assertIn("IMPORT_AUTHORIZATION_PROHIBITED", check(item)["reason_codes"])
        item = fixture()
        item["candidates"][0]["import_authorized"] = True
        self.assertIn("IMPORT_AUTHORIZATION_PROHIBITED", candidate_codes(check(item)))

    def test_declared_usage_and_redistribution_prohibitions_block(self):
        item = fixture()
        item["source_snapshots"][0]["license"]["usage_rights"] = "prohibited"
        item["source_snapshots"][0]["license"]["redistribution_rights"] = "prohibited"
        report = check(item)
        self.assertEqual(report["candidate_results"][0]["status"], "BLOCKED")
        self.assertIn("SOURCE_USAGE_PROHIBITED", candidate_codes(report))
        self.assertIn("SOURCE_REDISTRIBUTION_NOT_CLEARED", candidate_codes(report))
        self.assertEqual(
            report["candidate_results"][0]["external_checks"]["source_license"],
            "NOT_VERIFIED",
        )
        item = fixture()
        item["source_snapshots"][0]["license"]["usage_rights"] = "analysis_only"
        self.assertIn("SOURCE_USAGE_NOT_CLEARED_FOR_EDIT", candidate_codes(check(item)))

    def test_invalid_json_reports_hash_without_network(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.json"
            for payload in (
                "{not-json",
                '{"package_id":"a","package_id":"b"}',
                '{"value":NaN}',
            ):
                path.write_text(payload, encoding="utf-8")
                report = validate_file(path)
                self.assertEqual(report["reason_codes"], ["INVALID_JSON"])
                self.assertEqual(report["status"], "INVALID")
                self.assertFalse(report["import_authorized"])

    def test_malformed_reference_is_reported_without_crashing(self):
        item = fixture()
        item["candidates"][0]["source_refs"][0]["snapshot_id"] = ["wrong-type"]
        self.assertIn("SOURCE_SNAPSHOT_REFERENCE_MISSING", candidate_codes(check(item)))


if __name__ == "__main__":
    unittest.main()
