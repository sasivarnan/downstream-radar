import json
import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from downstream_radar.analysis import analyze
from downstream_radar.contracts import (
    HttpResponse,
    compare,
    removed_field_contains,
    schema_fields,
)
from downstream_radar.documents import Bundle, InputError, parse_json, pointer_value
from downstream_radar.telemetry import http_response_matches, predecessors, read_traces

FIXTURE = Path(__file__).resolve().parents[1] / "demo/invoices"


class ContractInputsTest(unittest.TestCase):
    def test_arrays_local_references_and_all_of_preserve_field_identity(self):
        document = {
            "$defs": {"base": {"properties": {"name": {"type": "string"}}}},
            "properties": {
                "line/items": {
                    "items": {
                        "$ref": "#/$defs/base",
                        "properties": {"id": {"type": "string"}},
                        "allOf": [{"properties": {"price": {"type": "number"}}}],
                    }
                }
            },
        }
        self.assertEqual(
            schema_fields(document, document),
            {
                "/line~1items",
                "/line~1items/*/name",
                "/line~1items/*/id",
                "/line~1items/*/price",
            },
        )
        self.assertTrue(removed_field_contains("/line~1items/*/id", "/line~1items/3/id"))
        self.assertFalse(removed_field_contains("/line~1items/*/id", "/line~1items/3/identity"))
        self.assertFalse(removed_field_contains("/line~1items/*/id", "/line~1items/03/id"))
        self.assertEqual(pointer_value({"line/items": [4]}, "/line~1items/0"), 4)

    def test_recursive_external_and_uninventoried_schema_shapes_fail(self):
        recursive = {"properties": {"recurse": {"$ref": "#"}}}
        with self.assertRaisesRegex(InputError, "recursive"):
            schema_fields(recursive, recursive)
        with self.assertRaisesRegex(InputError, "unsupported reference"):
            schema_fields({"$ref": "https://example.org/external.json"}, {})
        with self.assertRaisesRegex(InputError, "prefixItems"):
            schema_fields({"prefixItems": []}, {})
        with self.assertRaisesRegex(InputError, "unresolved local reference"):
            schema_fields({"additionalProperties": {"$ref": "#/$defs/missing"}}, {})

    def test_bundle_rejects_paths_outside_its_directory(self):
        with self.assertRaisesRegex(InputError, "inside the bundle"):
            Bundle(FIXTURE).read("../capture.py")

    def test_duplicate_keys_fail_in_json_and_yaml(self):
        with self.assertRaisesRegex(InputError, "duplicate object key 'version'"):
            parse_json('{"version": 0, "version": 1}')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copy(FIXTURE / "radar.json", root)
            (root / "openapi.yaml").write_text("openapi: 3.1.0\nopenapi: 3.0.0\n")
            with self.assertRaisesRegex(InputError, "openapi.yaml: duplicate object key 'openapi'"):
                Bundle(root).read("openapi.yaml")

    def test_contract_fingerprints_still_match_version_one_test_evidence(self):
        result = analyze(Bundle(FIXTURE))
        self.assertTrue(result.tests)
        self.assertTrue(all(test.current for test in result.tests))
        self.assertEqual(compare(Bundle(FIXTURE)).changes[0].field, "/currency")


class TelemetryTest(unittest.TestCase):
    def test_runtime_observation_and_cross_trace_links(self):
        analysis = analyze(Bundle(FIXTURE))
        self.assertFalse(analysis.warnings)
        observed_kafka = [
            item for item in analysis.observations if item.boundary.startswith("kafka:")
        ]
        self.assertEqual(
            {item.consumer for item in observed_kafka}, {"Audit", "Ledger", "Notifications"}
        )
        ledger = next(item for item in observed_kafka if item.consumer == "Ledger")
        upstream, evidence = next(predecessors(analysis.spans[ledger.span], analysis.spans))
        self.assertEqual(evidence, "link")
        self.assertNotEqual(upstream.split(":")[0], ledger.span.split(":")[0])
        self.assertIn("Checkout", {item.consumer for item in analysis.observations})

    def test_declared_response_status_takes_precedence_over_json_fallback(self):
        server = next(
            span for span in read_traces(Bundle(FIXTURE)).values() if span.kind == "http-server"
        )
        fallback = HttpResponse(
            "Billing", "POST", "/invoices", "default", "application/json", ("202", "default")
        )
        self.assertEqual(http_response_matches(server, [fallback]), [])
        unmatched_media = HttpResponse(
            "Billing", "POST", "/invoices", "202", "application/problem+json"
        )
        self.assertEqual(
            http_response_matches(
                replace(server, media_type="application/json"), [fallback, unmatched_media]
            ),
            [],
        )
        self.assertEqual(
            http_response_matches(replace(server, status="500"), [fallback]), [fallback.key]
        )

    def test_baseline_trace_is_not_attributed_to_candidate_only_events(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "bundle"
            shutil.copytree(FIXTURE, root)
            manifest_file = root / "radar.json"
            manifest = json.loads(manifest_file.read_text())
            manifest["candidate"]["events"].append(
                {
                    **manifest["candidate"]["events"][0],
                    "event": "Alternate",
                }
            )
            trace_file = root / manifest["traces"][0]
            trace_file.write_text(
                trace_file.read_text().replace('"radar.event.name"', '"unrelated"')
            )
            manifest_file.write_text(json.dumps(manifest))
            baseline = analyze(Bundle(root))
            self.assertEqual(len(baseline.observations), 4)
            self.assertFalse(baseline.warnings)

            manifest_file.write_text(json.dumps({**manifest, "trace_snapshot": "candidate"}))
            candidate = analyze(Bundle(root))
            self.assertEqual(len(candidate.observations), 1)
            self.assertEqual(len(candidate.warnings), 3)
