"""Inputs that once broke the page, a scan or a request: each stays here under its own name."""

from __future__ import annotations

import json
import logging
import tempfile
import unittest
from pathlib import Path

from hub.checks.pins import JAVASCRIPT, PinReader, package_drift
from hub.checks.testresults import TestResults
from hub.data.store import Store
from hub.scan.roots import ScanRoots
from hub.services.declare import DeclareRefused, ManifestWriter, ServiceSuggester
from hub.services.manifest import LaunchManifest
from tests.test_fuzz_requests import HostileRequests

DEEP = "[" * 100_000


class Folder(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def put(self, name: str, text: str) -> Path:
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


class TestReports(Folder):
    def report(self, xml: str) -> dict:
        self.put("test-results/app/unit.xml", xml)
        report = TestResults(self.dir).report([])
        json.dumps(report, allow_nan=False)  # what a browser can read
        return report["suites"][0]

    def test_a_test_time_of_nan_or_infinity_reads_as_zero(self):
        suite = self.report('<testsuite><testcase name="a" time="nan"/><testcase name="b" time="1e999"/></testsuite>')
        self.assertEqual([case["seconds"] for case in suite["slowest"]], [0.0, 0.0])

    def test_a_report_in_an_unknown_or_unreadable_encoding_is_reported_not_raised(self):
        for encoding in ("nope", "utf-32", "cp932"):
            with self.subTest(encoding=encoding):
                suite = self.report(f'<?xml version="1.0" encoding="{encoding}"?><testsuite/>')
                self.assertIn("could not read", suite["error"])


class DataFolder(Folder):
    def projects(self, **fields) -> list:
        project = {"id": "a", "name": "a", "path": "C:/a", **fields}
        self.put("snapshot.json", json.dumps({"projects": [project]}))
        return Store(self.dir).snapshot.read()["projects"]

    def test_pins_of_the_wrong_shape_are_dropped_before_drift_is_judged(self):
        for pins in ("xx", [{}], [{"ecosystem": "npm", "name": "n", "spec": 1, "file": "f"}]):
            with self.subTest(pins=pins):
                projects = self.projects(pins=pins)
                self.assertEqual(projects[0]["pins"], [])
                package_drift(projects)

    def test_a_port_or_process_id_no_machine_has_is_not_used(self):
        self.put("supervised.json", json.dumps({"running": {
            "huge": {"pid": 2**70}, "wrapped": {"pid": 2**32 + 4},
            "ok": {"pid": 7, "port": [1], "started_at": "yesterday"}}}))
        running = Store(self.dir).supervised.read()["running"]
        self.assertEqual(running, {"ok": {"pid": 7, "port": None, "started_at": None}})
        projects = self.projects(services=[{"id": "a::web", "port": [8100]}])
        self.assertIsNone(projects[0]["services"][0]["port"])

    def test_nan_and_infinity_anywhere_in_a_stored_document_are_dropped(self):
        projects = self.projects(extra={"deep": [float("nan"), float("-inf")]})
        self.assertEqual(projects[0]["extra"], {"deep": [None, None]})

    def test_a_document_nested_too_deeply_to_parse_reads_as_empty(self):
        for name in ("snapshot.json", "supervised.json", "issues.json"):
            self.put(name, DEEP)
        store = Store(self.dir)
        self.assertEqual(store.snapshot.read()["projects"], [])
        self.assertEqual(store.supervised.read()["running"], {})
        self.assertEqual(store.issues.read(), {})

    def test_a_scan_folder_list_nested_too_deeply_names_no_folders(self):
        self.put("roots.json", DEEP)
        store = Store(self.dir)
        self.assertEqual(ScanRoots(store.roots).list(), [])
        self.assertEqual(ScanRoots(store.roots).add(str(self.dir)), [self.dir.resolve()])
        self.assertEqual(len(list(self.dir.glob("roots.json.unreadable-*"))), 1)


class RepositoryFiles(Folder):
    def declared(self, launch: str) -> list:
        self.put(".claude/launch.json", launch)
        return LaunchManifest().declarations(self.dir)

    def test_a_port_of_1e999_reads_as_no_port(self):
        (service,) = self.declared('{"configurations": [{"name": "w", "runtimeExecutable": "node", "port": 1e999}]}')
        self.assertIsNone(service.port)

    def test_configurations_that_are_not_a_list_declare_nothing(self):
        for value in ("5", "true", '"web"', '{"a": 1}'):
            with self.subTest(value=value):
                self.assertEqual(self.declared(f'{{"configurations": {value}}}'), [])

    def test_a_launch_file_nested_too_deeply_declares_nothing(self):
        self.assertEqual(self.declared(DEEP), [])

    def test_an_entry_with_a_nul_or_half_a_surrogate_pair_is_passed_over(self):
        for field in ("name", "runtimeExecutable", "cwd"):
            for bad in ("a\\u0000b", "a\\ud800b"):
                with self.subTest(field=field, bad=bad):
                    entry = {"name": "w", "runtimeExecutable": "node", field: "@"}
                    launch = json.dumps({"configurations": [entry]}).replace("@", bad)
                    self.assertEqual(self.declared(launch), [])

    def test_a_typed_name_that_cannot_be_saved_is_refused_with_a_reason(self):
        with self.assertRaises(DeclareRefused):
            ManifestWriter().write(self.dir, {"name": "w\ud800", "runtimeExecutable": "node", "runtimeArgs": []})

    def test_a_package_json_nested_too_deeply_is_passed_over(self):
        self.put("package.json", DEEP)
        self.assertIsNone(ServiceSuggester().suggest(self.dir))
        self.assertEqual(PinReader().read(self.dir), [])

    def test_a_version_number_of_thousands_of_digits_reads_as_drift(self):
        pin = {"ecosystem": JAVASCRIPT, "name": "n", "file": "package.json"}
        projects = [{"id": key, "name": key, "pins": [{**pin, "spec": spec}]}
                    for key, spec in (("a", "^" + "9" * 5000), ("b", "^1.0.0"))]
        self.assertEqual(len(package_drift(projects)["rows"]), 1)


class Requests(HostileRequests):
    """Runs on the fuzzer's in-memory connection; its two fuzz tests stay where they are."""

    test_odd_paths_headers_and_bodies = test_damaged_request_bytes = None

    def status(self, method: str, path: str, body: bytes = b"") -> int:
        return int(self.answer(self.request(method, path, body)).split()[1])

    def test_an_address_that_cannot_be_parsed_is_answered_400(self):
        self.assertEqual(self.status("GET", "http://[x/api/state"), 400)
        self.assertEqual(self.status("POST", "http://[x/api/scan"), 400)

    def test_a_static_path_holding_a_nul_is_answered_404(self):
        self.assertEqual(self.status("GET", "/static/\x00"), 404)

    def test_a_body_nested_too_deeply_is_answered_400(self):
        self.assertEqual(self.status("POST", "/api/scan", b"[" * 60_000), 400)

    def test_arguments_that_are_not_text_are_refused(self):
        body = {"id": "a", "name": "w", "program": "node", "args": ["x"]}
        self.assertEqual(self.status("POST", "/api/services/declare", json.dumps(body).encode()), 400)
