"""Synthetic candidate-package to pinned-OSM checks; no network or writes."""

import copy
import json
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from osm_address_import.address_normalization import compare_structured, compare_tags
from osm_address_import.building_conflation import sha256
from osm_address_import.check_candidate_package_osm import _exit_code, check_package

FIXTURE = ROOT / "tests/fixtures/osm_improvement_candidate_v1.synthetic.json"
LON, LAT = -95.0, 30.0


def package():
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    item = next(
        candidate
        for candidate in data["candidates"]
        if candidate["operation"] == "ADD_ADDRESS_TO_EXISTING_BUILDING"
    )
    item["candidate_id"] = "synthetic-existing-building-address"
    item["source_address_point"]["coordinates"] = [LON, LAT]
    item["proposed_tags"] = {"addr:housenumber": "123", "addr:street": "Main Street"}
    item["target_osm"] = {"type": "way", "id": 10, "version": 7}
    item["conflict_evidence"]["nearby_osm"] = [{"type": "way", "id": 10, "version": 7}]
    data["candidates"] = [item]
    return data


def osm_data(building_tags=None, extra=None):
    coordinates = [
        (LON - 0.0001, LAT - 0.0001),
        (LON + 0.0001, LAT - 0.0001),
        (LON + 0.0001, LAT + 0.0001),
        (LON - 0.0001, LAT + 0.0001),
    ]
    nodes = [
        {"type": "node", "id": 100 + i, "version": 1, "lon": x, "lat": y, "tags": {}}
        for i, (x, y) in enumerate(coordinates)
    ]
    building = {
        "type": "way",
        "id": 10,
        "version": 7,
        "nodes": [100, 101, 102, 103, 100],
        "tags": {"building": "yes", **(building_tags or {})},
    }
    street = {
        "type": "way",
        "id": 77,
        "version": 1,
        "nodes": [100, 101],
        "tags": {"highway": "residential", "name": "Main Street"},
    }
    return {
        "elements": nodes + [building, street] + (extra or []),
        "osm3s": {"timestamp_osm_base": "2026-01-01T00:00:00Z"},
    }


class NormalizationPolicyTests(unittest.TestCase):
    def test_shared_synthetic_edge_fixture(self):
        cases = json.loads(
            (
                ROOT / "tests/fixtures/address_normalization_policy_v1.synthetic.json"
            ).read_text()
        )
        for case in cases:
            with self.subTest(case=case["name"]):
                self.assertEqual(
                    compare_tags(case["left"], case["right"])["relationship"],
                    case["relationship"],
                )

    def test_exact_documented_uncertain_and_different(self):
        exact = compare_tags(
            {"addr:housenumber": "0012", "addr:street": "Main  Street"},
            {"addr:housenumber": "0012", "addr:street": "main street"},
        )
        self.assertEqual(exact["relationship"], "EXACT")
        uncertain = compare_tags(
            {"addr:housenumber": "123", "addr:street": "Main Street"},
            {"addr:housenumber": "123", "addr:street": "Main St"},
        )
        self.assertEqual(
            (uncertain["relationship"], uncertain["reason_codes"]),
            ("UNCERTAIN", ["STREET_EQUIVALENCE_UNVERIFIED"]),
        )
        unicode_case = compare_tags(
            {"addr:housenumber": "123", "addr:street": "Straße"},
            {"addr:housenumber": "123", "addr:street": "STRASSE"},
        )
        self.assertEqual(unicode_case["relationship"], "UNCERTAIN")
        different = compare_tags(
            {"addr:housenumber": "0012", "addr:street": "Main Street"},
            {"addr:housenumber": "12", "addr:street": "Main Street"},
        )
        self.assertEqual(different["relationship"], "DIFFERENT")
        unit = compare_tags(
            {"addr:housenumber": "12", "addr:street": "Main Street", "addr:unit": "01"},
            {"addr:housenumber": "12", "addr:street": "Main Street", "addr:unit": "1"},
        )
        self.assertEqual(unit["reason_codes"], ["UNIT_DIFFERS"])

        left = {
            "house_number": "12",
            "pre_directional": "North",
            "street_name": "Main",
            "street_suffix": "Road",
            "unit_type": "Apartment",
            "unit_id": "01",
        }
        right = {
            **left,
            "pre_directional": "N",
            "street_suffix": "RD",
            "unit_type": "APT",
        }
        self.assertEqual(
            compare_structured(left, right)["relationship"], "DOCUMENTED_EQUIVALENT"
        )
        self.assertEqual(
            compare_structured(left, {**right, "unit_id": "1"})["relationship"],
            "DIFFERENT",
        )


class CandidateOsmEligibilityTests(unittest.TestCase):
    def test_committed_synthetic_cli_demo(self):
        package_path = ROOT / "tests/fixtures/eligibility_demo_package.synthetic.json"
        osm_path = ROOT / "tests/fixtures/synthetic_osm_candidate_check.json"
        report = check_package(package_path, osm_path)
        self.assertEqual(report["structural_status"], "STRUCTURALLY_VALID")
        statuses = {
            item["requested_operation"]: item["validation_status"]
            for item in report["candidate_findings"]
        }
        self.assertEqual(
            statuses["ADD_ADDRESS_TO_EXISTING_BUILDING"], "REVIEW_REQUIRED"
        )
        self.assertEqual(statuses["CREATE_BUILDING_WITH_ADDRESS"], "NOT_IMPLEMENTED")
        self.assertEqual(statuses["MANUAL_REVIEW_ONLY"], "REVIEW_REQUIRED")
        self.assertFalse(report["import_authorized"])
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "findings.json"
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "osm_address_import.check_candidate_package_osm",
                    "--package",
                    str(package_path),
                    "--osm",
                    str(osm_path),
                    "--output",
                    str(output),
                ],
                cwd=ROOT,
                env={"PYTHONPATH": str(ROOT / "src")},
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(json.loads(output.read_text()), report)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def check(self, data=None, osm=None):
        data = copy.deepcopy(data if data is not None else package())
        osm = osm if osm is not None else osm_data()
        osm_path = self.root / "osm.json"
        osm_path.write_text(json.dumps(osm, sort_keys=True), encoding="utf-8")
        for source in data["source_snapshots"]:
            if source["snapshot_id"] == "synthetic-osm-v1":
                source["sha256"] = sha256(osm_path)
        package_path = self.root / "package.json"
        package_path.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")
        return check_package(package_path, osm_path), package_path, osm_path

    def run_cli(self, package_path, osm_path):
        output = self.root / "cli-findings.json"
        output.unlink(missing_ok=True)
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "osm_address_import.check_candidate_package_osm",
                "--package",
                str(package_path),
                "--osm",
                str(osm_path),
                "--output",
                str(output),
            ],
            cwd=ROOT,
            env={"PYTHONPATH": str(ROOT / "src")},
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertTrue(output.is_file(), completed.stderr)
        report = json.loads(output.read_text(encoding="utf-8"))
        self.assertFalse(report["import_authorized"])
        self.assertTrue(
            all(not item["import_authorized"] for item in report["candidate_findings"])
        )
        return completed.returncode, report

    def test_cli_exit_codes_write_reports_for_completed_invalid_missing_and_review(
        self,
    ):
        _, package_path, osm_path = self.check(
            osm=osm_data({"addr:housenumber": "123", "addr:street": "Main Street"})
        )
        code, report = self.run_cli(package_path, osm_path)
        self.assertEqual(code, 0)
        self.assertEqual(
            report["candidate_findings"][0]["validation_status"], "NO_EDIT_NEEDED"
        )

        _, package_path, osm_path = self.check()
        code, report = self.run_cli(package_path, osm_path)
        self.assertEqual(code, 0)
        self.assertEqual(
            report["candidate_findings"][0]["validation_status"], "REVIEW_REQUIRED"
        )

        data = package()
        data["candidates"][0]["source_refs"] = []
        _, package_path, osm_path = self.check(data)
        code, report = self.run_cli(package_path, osm_path)
        self.assertEqual(code, 2)
        self.assertEqual(report["structural_status"], "INVALID")

        _, package_path, osm_path = self.check()
        osm_path.unlink()
        code, report = self.run_cli(package_path, osm_path)
        self.assertEqual(code, 3)
        self.assertEqual(
            report["candidate_findings"][0]["reason_codes"], ["OSM_FILE_MISSING"]
        )

        _, package_path, osm_path = self.check()
        data = json.loads(package_path.read_text(encoding="utf-8"))
        next(
            source
            for source in data["source_snapshots"]
            if source["snapshot_id"] == "synthetic-osm-v1"
        )["sha256"] = "d" * 64
        package_path.write_text(json.dumps(data), encoding="utf-8")
        code, report = self.run_cli(package_path, osm_path)
        self.assertEqual(code, 3)
        self.assertEqual(
            report["candidate_findings"][0]["reason_codes"],
            ["OSM_SNAPSHOT_HASH_MISMATCH"],
        )

    def test_failed_local_comparison_has_distinct_exit_code(self):
        _, package_path, osm_path = self.check()
        with patch(
            "osm_address_import.check_candidate_package_osm.run",
            side_effect=ValueError("synthetic comparison failure"),
        ):
            report = check_package(package_path, osm_path)
        self.assertEqual(_exit_code(report), 4)
        self.assertEqual(
            report["candidate_findings"][0]["reason_codes"],
            ["OSM_COMPARISON_FAILED"],
        )
        self.assertFalse(report["import_authorized"])

    def test_empty_building_is_review_required_and_ids_are_preserved(self):
        report, _, _ = self.check()
        finding = report["candidate_findings"][0]
        self.assertEqual(finding["validation_status"], "REVIEW_REQUIRED")
        self.assertEqual(finding["target_osm"], {"type": "way", "id": 10, "version": 7})
        self.assertEqual(finding["local_osm_checks"], "CHECKED")
        self.assertTrue(finding["geometric_association"]["target_contains_point"])
        self.assertEqual(
            finding["normalized_address_evidence"]["original"]["addr:street"],
            "Main Street",
        )
        self.assertEqual(
            finding["checks_not_verified"]["source_license_and_permission"],
            "NOT_VERIFIED",
        )
        self.assertFalse(report["import_authorized"] or finding["import_authorized"])

    def test_already_addressed_building_and_entrance(self):
        report, _, _ = self.check(
            osm=osm_data({"addr:housenumber": "123", "addr:street": "Main Street"})
        )
        self.assertEqual(
            report["candidate_findings"][0]["validation_status"], "NO_EDIT_NEEDED"
        )
        entrance = {
            "type": "node",
            "id": 900,
            "version": 2,
            "lon": LON,
            "lat": LAT,
            "tags": {
                "entrance": "yes",
                "addr:housenumber": "123",
                "addr:street": "Main Street",
            },
        }
        report, _, _ = self.check(osm=osm_data(extra=[entrance]))
        finding = report["candidate_findings"][0]
        self.assertEqual(finding["validation_status"], "NO_EDIT_NEEDED")
        self.assertIn(
            900, [item["osm_id"] for item in finding["existing_address_evidence"]]
        )

    def test_conflict_and_ambiguous_street_require_review(self):
        report, _, _ = self.check(
            osm=osm_data({"addr:housenumber": "125", "addr:street": "Main Street"})
        )
        self.assertIn(
            "CONFLICTING_TARGET_ADDRESS",
            report["candidate_findings"][0]["reason_codes"],
        )
        report, _, _ = self.check(
            osm=osm_data({"addr:housenumber": "123", "addr:street": "Main St"})
        )
        finding = report["candidate_findings"][0]
        self.assertEqual(finding["validation_status"], "REVIEW_REQUIRED")
        self.assertIn("AMBIGUOUS_ADDRESS_NORMALIZATION", finding["reason_codes"])

    def test_multiple_existing_osm_addresses_require_review(self):
        first = {
            "type": "node",
            "id": 900,
            "version": 1,
            "lon": LON,
            "lat": LAT,
            "tags": {"addr:housenumber": "123", "addr:street": "Main Street"},
        }
        second = {
            "type": "node",
            "id": 901,
            "version": 1,
            "lon": LON + 0.00001,
            "lat": LAT,
            "tags": {"addr:housenumber": "125", "addr:street": "Main Street"},
        }
        report, _, _ = self.check(osm=osm_data(extra=[first, second]))
        finding = report["candidate_findings"][0]
        self.assertEqual(finding["validation_status"], "REVIEW_REQUIRED")
        self.assertIn("NEARBY_OSM_ADDRESS_CONFLICT", finding["reason_codes"])

    def test_local_osm_xml_is_supported_without_api_access(self):
        root = ET.Element("osm", version="0.6")
        for obj in osm_data()["elements"]:
            attributes = {"id": str(obj["id"]), "version": str(obj["version"])}
            if obj["type"] == "node":
                attributes.update(lon=str(obj["lon"]), lat=str(obj["lat"]))
            element = ET.SubElement(root, obj["type"], attributes)
            for ref in obj.get("nodes", []):
                ET.SubElement(element, "nd", ref=str(ref))
            for key, value in obj["tags"].items():
                ET.SubElement(element, "tag", k=key, v=value)
        osm_path = self.root / "osm.osm"
        ET.ElementTree(root).write(osm_path, encoding="utf-8")
        data = package()
        next(
            source
            for source in data["source_snapshots"]
            if source["snapshot_id"] == "synthetic-osm-v1"
        )["sha256"] = sha256(osm_path)
        package_path = self.root / "package.json"
        package_path.write_text(json.dumps(data), encoding="utf-8")
        report = check_package(package_path, osm_path)
        self.assertEqual(report["candidate_findings"][0]["local_osm_checks"], "CHECKED")

    def test_multiple_and_duplicate_source_addresses_fail_structural_gate(self):
        data = package()
        second = copy.deepcopy(data["candidates"][0])
        second["candidate_id"] = "synthetic-second"
        second["source_refs"][0]["record_id"] = "address-second"
        second["proposed_tags"]["addr:housenumber"] = "125"
        data["candidates"].append(second)
        report, _, _ = self.check(data)
        self.assertEqual(report["structural_status"], "INVALID")
        self.assertTrue(
            all(
                item["validation_status"] == "INVALID_EVIDENCE"
                for item in report["candidate_findings"]
            )
        )
        second["proposed_tags"]["addr:housenumber"] = "123"
        report, _, _ = self.check(data)
        self.assertEqual(report["structural_status"], "INVALID")

    def test_invalid_relation_missing_member_and_stale_target(self):
        relation = {
            "type": "relation",
            "id": 20,
            "version": 1,
            "tags": {"type": "multipolygon", "building": "yes"},
            "members": [{"type": "way", "ref": 999, "role": "outer"}],
        }
        data = package()
        data["candidates"][0]["target_osm"] = {
            "type": "relation",
            "id": 20,
            "version": 1,
        }
        data["candidates"][0]["conflict_evidence"]["nearby_osm"] = [
            {"type": "relation", "id": 20, "version": 1}
        ]
        report, _, _ = self.check(data, osm_data(extra=[relation]))
        finding = report["candidate_findings"][0]
        self.assertEqual(finding["validation_status"], "MISSING_OR_STALE_EVIDENCE")
        self.assertIn("INVALID_TARGET_GEOMETRY", finding["reason_codes"])
        data = package()
        data["candidates"][0]["target_osm"]["version"] = 6
        data["candidates"][0]["conflict_evidence"]["nearby_osm"][0]["version"] = 6
        report, _, _ = self.check(data)
        self.assertIn(
            "STALE_OSM_TARGET_VERSION", report["candidate_findings"][0]["reason_codes"]
        )

    def test_missing_snapshot_hash_and_source_ref(self):
        report, package_path, osm_path = self.check()
        data = json.loads(package_path.read_text())
        next(
            source
            for source in data["source_snapshots"]
            if source["snapshot_id"] == "synthetic-osm-v1"
        )["sha256"] = "d" * 64
        package_path.write_text(json.dumps(data), encoding="utf-8")
        report = check_package(package_path, osm_path)
        self.assertIn(
            "OSM_SNAPSHOT_HASH_MISMATCH",
            report["candidate_findings"][0]["reason_codes"],
        )
        osm_path.unlink()
        report = check_package(package_path, osm_path)
        self.assertIn(
            "OSM_FILE_MISSING", report["candidate_findings"][0]["reason_codes"]
        )
        data["candidates"][0]["source_refs"] = []
        package_path.write_text(json.dumps(data), encoding="utf-8")
        report = check_package(package_path, osm_path)
        self.assertEqual(
            report["candidate_findings"][0]["validation_status"], "INVALID_EVIDENCE"
        )

    def test_malformed_package_is_reported_without_osm_assertions(self):
        _, package_path, osm_path = self.check()
        data = json.loads(package_path.read_text())
        data["source_snapshots"] = None
        package_path.write_text(json.dumps(data), encoding="utf-8")
        report = check_package(package_path, osm_path)
        self.assertEqual(report["structural_status"], "INVALID")
        self.assertEqual(
            report["candidate_findings"][0]["validation_status"], "INVALID_EVIDENCE"
        )
        self.assertFalse(report["import_authorized"])

    def test_building_create_is_explicitly_not_implemented(self):
        data = json.loads(FIXTURE.read_text())
        report, _, _ = self.check(data)
        statuses = {
            item["requested_operation"]: item["validation_status"]
            for item in report["candidate_findings"]
        }
        self.assertEqual(statuses["CREATE_BUILDING_WITH_ADDRESS"], "NOT_IMPLEMENTED")
        self.assertEqual(statuses["CREATE_BUILDING_ONLY"], "NOT_IMPLEMENTED")
        self.assertTrue(
            all(not item["import_authorized"] for item in report["candidate_findings"])
        )

    def test_repeated_read_only_runs_are_identical(self):
        first, package_path, osm_path = self.check()
        before = (package_path.read_bytes(), osm_path.read_bytes())
        second = check_package(package_path, osm_path)
        self.assertEqual(first, second)
        self.assertEqual(before, (package_path.read_bytes(), osm_path.read_bytes()))
