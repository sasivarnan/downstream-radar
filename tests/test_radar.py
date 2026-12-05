import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from demo.consumer_contracts import require, run_case
from demo.migration import prepare_bundle
from downstream_radar.contracts import HttpResponse, compare
from downstream_radar.documents import Bundle
from downstream_radar.graph import query_text

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "demo/invoices"
RELATE = os.environ.get("RELATE_BIN") or shutil.which("relate")


@unittest.skipUnless(RELATE, "Relate CLI is required for end-to-end tests")
class EndToEndTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.work = Path(cls.temp.name)
        cls.env = {
            **os.environ,
            "XDG_CONFIG_HOME": str(cls.work / "config"),
            "XDG_DATA_HOME": str(cls.work / "data"),
            "RELATE_TELEMETRY": "off",
        }
        cls.env["PATH"] = f"{Path(sys.executable).parent}{os.pathsep}{cls.env.get('PATH', '')}"
        package = subprocess.check_output(
            [sys.executable, "-m", "downstream_radar", "package", str(cls.work / "extension")],
            cwd=ROOT,
            text=True,
        ).strip()
        subprocess.run(
            [RELATE, "extension", "check", package],
            cwd=ROOT,
            env=cls.env,
            check=True,
            capture_output=True,
        )
        subprocess.run(
            [RELATE, "extension", "install", "downstream-radar", "--from", package],
            cwd=ROOT,
            env=cls.env,
            check=True,
            capture_output=True,
        )

    def setUp(self):
        self.case = Path(tempfile.mkdtemp(dir=self.work))
        self.bundle = self.case / "bundle"
        self.graph = self.case / "impact.rl"
        shutil.copytree(FIXTURE, self.bundle)

    def native_run(self):
        command = [
            RELATE,
            "run",
            "downstream-radar",
            str(self.bundle),
            "-d",
            str(self.graph),
            "--report",
            "json",
        ]
        process = subprocess.run(command, env=self.env, text=True, capture_output=True)
        self.assertEqual(process.returncode, 0, process.stderr)
        return json.loads(process.stdout)

    def graph_query(self, query, comparison):
        return json.loads(
            subprocess.check_output(
                [
                    RELATE,
                    "query",
                    "--read-only",
                    "--json",
                    "-d",
                    str(self.graph),
                    "--param",
                    f"comparison_id={json.dumps(comparison)}",
                    query,
                ],
                env=self.env,
                text=True,
            )
        )["data"]

    def strict_check(self):
        report = self.case / "report.json"
        check = subprocess.run(
            [
                sys.executable,
                "-m",
                "downstream_radar",
                "check",
                str(self.bundle),
                "--database",
                str(self.graph),
                "--report",
                str(report),
                "--fail-on-unknown",
            ],
            env={**self.env, "RELATE_BIN": RELATE},
            text=True,
            capture_output=True,
        )
        self.assertTrue(report.is_file(), check.stderr)
        return check, json.loads(report.read_text())

    def radar_json(self, *arguments, status=0):
        run = subprocess.run(
            [sys.executable, "-m", "downstream_radar", *arguments, "--format", "json"],
            env={**self.env, "RELATE_BIN": RELATE},
            check=False,
            text=True,
            capture_output=True,
        )
        self.assertEqual(run.returncode, status, run.stderr)
        return json.loads(run.stdout)

    def test_replay_and_restore_in_same_store(self):
        first = self.native_run()
        self.assertEqual(
            {row["consumer"]: row["verdict"] for row in first["impacts"]},
            {
                "Audit": "unknown",
                "Ledger": "breaks",
                "Notifications": "passes",
            },
        )
        self.assertEqual(first["paths"][1]["correlation"], ["parent", "parent", "link"])
        self.assertEqual(first["paths"][1]["steps"][0], "Checkout http-client POST")
        proof = self.graph_query(query_text("verify"), first["comparison_id"])
        self.assertEqual(
            [(row["consumer"], row["field"], row["baseline"], row["candidate"]) for row in proof],
            [("Ledger", "/currency", "passed", "failed")],
        )
        count_query = "MATCH (n) RETURN count(n) AS nodes"
        node_count = self.graph_query(count_query, first["comparison_id"])
        self.assertEqual(first, self.native_run())
        self.assertEqual(node_count, self.graph_query(count_query, first["comparison_id"]))
        report = self.case / "report.json"
        report.write_text(json.dumps(first))
        gate = [sys.executable, "-m", "downstream_radar", "gate", str(report)]
        self.assertEqual(subprocess.run(gate, capture_output=True).returncode, 1)

        shutil.copyfile(self.bundle / "before/event.json", self.bundle / "after/event.json")
        run_tests = [
            sys.executable,
            str(ROOT / "demo/consumer_contracts.py"),
            str(self.bundle),
            "--restore",
        ]
        subprocess.run(run_tests, check=True, capture_output=True)
        restored = self.native_run()
        self.assertEqual(restored["change_count"], 0)
        self.assertEqual(restored["impacts"], [])
        report.write_text(json.dumps(restored))
        self.assertEqual(subprocess.run(gate, capture_output=True).returncode, 0)
        self.assertEqual(proof, self.graph_query(query_text("verify"), first["comparison_id"]))

    def test_history_and_migration_keep_prior_consumers_and_scope_approvals(self):
        trial = self.case / "trial"
        migrated = self.case / "migrated"
        prepare_bundle(trial, migrated=False)
        prepare_bundle(migrated, migrated=True)
        self.bundle = trial
        trial_report = self.native_run()
        self.assertEqual(trial_report, self.native_run())
        self.bundle = migrated
        migrated_report = self.native_run()
        plan = self.case / "migration.json"
        document = json.loads((ROOT / "demo/migration-plan.json").read_text())

        def readiness(identifier, expected_exit):
            plan.write_text(json.dumps(document))
            result = self.radar_json(
                "migration",
                str(self.graph),
                str(plan),
                "--comparison-id",
                identifier,
                "--enforce",
                status=expected_exit,
            )
            return result["ready"], {row["consumer"]: row["status"] for row in result["consumers"]}

        history = self.radar_json(
            "history",
            str(self.graph),
            "--workspace",
            document["workspace"],
            "--contract",
            document["contract"],
            "--field",
            document["field"],
        )
        self.assertEqual(history["owner"], "@billing-team")
        self.assertEqual(
            [row["comparison_id"] for row in history["comparisons"]],
            [migrated_report["comparison_id"], trial_report["comparison_id"]],
        )
        self.assertTrue(all(row["last_observed_at"] for row in history["consumers"]))
        self.assertTrue(
            all(
                row["field_baseline"] and not row["field_candidate"]
                for row in history["comparisons"]
            )
        )

        first = trial_report["comparison_id"]
        second = migrated_report["comparison_id"]
        self.assertEqual(
            readiness(first, 1),
            (
                False,
                {
                    "Audit": "unknown",
                    "Ledger": "blocked",
                    "Notifications": "ready",
                },
            ),
        )
        self.assertEqual(
            readiness(second, 0),
            (
                True,
                {
                    "Audit": "ready",
                    "Ledger": "ready",
                    "Notifications": "ready",
                },
            ),
        )

        document["approvals"] = [
            {
                "consumer": name,
                "comparison_id": first,
                "approved_by": f"@{name.lower()}-team",
                "reason": "Approved after reviewing the rollout",
            }
            for name in ("Audit", "Ledger")
        ]
        self.assertEqual(
            readiness(first, 1),
            (
                False,
                {
                    "Audit": "approved",
                    "Ledger": "blocked",
                    "Notifications": "ready",
                },
            ),
        )
        document["approvals"][0]["comparison_id"] = second
        self.assertEqual(readiness(first, 1)[1]["Audit"], "unknown")

        results = migrated / "test-results.json"
        evidence = json.loads(results.read_text())
        evidence["results"] = [row for row in evidence["results"] if row["consumer"] != "Audit"]
        results.write_text(json.dumps(evidence))
        document["consumers"].remove("Audit")
        without_audit = self.native_run()["comparison_id"]
        self.assertEqual(readiness(without_audit, 1)[1]["Audit"], "unknown")

    def test_field_history_uses_current_owner_after_retirement(self):
        self.bundle = self.case / "migration"
        prepare_bundle(self.bundle, migrated=True)
        removal = self.native_run()

        shutil.copyfile(self.bundle / "after/event.json", self.bundle / "before/event.json")
        manifest_path = self.bundle / "radar.json"
        manifest = json.loads(manifest_path.read_text())
        manifest.pop("test_results")
        catalog = manifest["catalog"]
        catalog["recorded_at"] = "2026-12-05T12:00:00Z"
        catalog["contracts"]["kafka:demo/invoice.created#InvoiceCreated"]["owner"] = "@new-owner"
        manifest_path.write_text(json.dumps(manifest))
        self.native_run()

        history = self.radar_json(
            "history",
            str(self.graph),
            "--workspace",
            "payments",
            "--contract",
            "kafka:demo/invoice.created#InvoiceCreated",
            "--field",
            "/currency",
        )
        self.assertEqual(history["owner"], "@new-owner")
        self.assertEqual(
            [entry["comparison_id"] for entry in history["comparisons"]], [removal["comparison_id"]]
        )

    def test_stale_test_cannot_verify_break(self):
        results = self.bundle / "test-results.json"
        document = json.loads(results.read_text())
        document["results"][0]["candidate"]["schema_sha256"] = "0" * 64
        results.write_text(json.dumps(document))
        report = self.native_run()
        ledger = next(row for row in report["impacts"] if row["consumer"] == "Ledger")
        self.assertEqual(ledger["verdict"], "unknown")
        self.assertEqual(ledger["reason"], "stale_evidence")
        self.assertEqual(ledger["failing_tests"], [])

    def test_http_response_removal_uses_the_actual_caller(self):
        manifest_file = self.bundle / "radar.json"
        manifest = json.loads(manifest_file.read_text())
        manifest["candidate"]["events"] = manifest["baseline"]["events"]
        manifest["candidate"]["openapi"][0]["spec"] = "candidate.yaml"
        manifest_file.write_text(json.dumps(manifest))
        original = (self.bundle / "openapi.yaml").read_text()
        candidate = original.replace("        status:\n          type: string\n", "").replace(
            "required: [invoiceId, status]", "required: [invoiceId]"
        )
        (self.bundle / "candidate.yaml").write_text(candidate)
        comparison = compare(Bundle(self.bundle))
        key = HttpResponse("Billing", "POST", "/invoices", "202", "application/json").key

        def checkout_expects_status(payload):
            return require(payload, "/status")

        (self.bundle / "test-results.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "results": [
                        {
                            "id": "checkout_expects_status",
                            "boundary": key,
                            "consumer": "Checkout",
                            "test": "tests/test_radar.py::checkout_expects_status",
                            "baseline": run_case(
                                checkout_expects_status,
                                {"status": "accepted"},
                                comparison.baseline[key].fingerprint,
                            ),
                            "candidate": run_case(
                                checkout_expects_status, {}, comparison.candidate[key].fingerprint
                            ),
                        }
                    ],
                }
            )
        )
        report = self.native_run()
        self.assertEqual(
            [(r["consumer"], r["field"], r["verdict"], r["observed"]) for r in report["impacts"]],
            [("Checkout", "/status", "breaks", True)],
        )
        self.assertEqual(report["paths"][0]["correlation"], ["parent"])

    def test_ambiguous_trace_is_reported(self):
        manifest_file = self.bundle / "radar.json"
        manifest = json.loads(manifest_file.read_text())
        for snapshot in ("baseline", "candidate"):
            event = manifest[snapshot]["events"][0]
            manifest[snapshot]["events"].append({**event, "event": "Alternative"})
        manifest_file.write_text(json.dumps(manifest))
        trace_file = self.bundle / manifest["traces"][0]
        trace_file.write_text(trace_file.read_text().replace('"radar.event.name"', '"unrelated"'))
        report = self.native_run()
        self.assertEqual(len(report["warnings"]), 3)
        self.assertTrue(
            all(
                warning["affects_change"] and warning["reason"] == "ambiguous_boundary"
                for warning in report["warnings"]
            )
        )
        self.assertFalse(report["paths"])

    def test_removing_last_boundary_returns_unknown(self):
        manifest_file = self.bundle / "radar.json"
        manifest = json.loads(manifest_file.read_text())
        manifest["baseline"].pop("openapi")
        manifest["candidate"] = {"events": []}
        manifest.pop("test_results")
        manifest_file.write_text(json.dumps(manifest))
        report = self.native_run()
        self.assertEqual(report["change_count"], 1)
        self.assertEqual({row["reason"] for row in report["impacts"]}, {"boundary_removed"})

    def test_bad_input_leaves_previous_comparison_intact(self):
        original = self.native_run()
        file = self.bundle / "test-results.json"
        before = self.graph_query("MATCH (n) RETURN count(n) AS nodes", original["comparison_id"])
        file.write_text('{"version": 1, "results": null}')
        error = subprocess.run(
            [
                RELATE,
                "run",
                "downstream-radar",
                str(self.bundle),
                "-d",
                str(self.graph),
                "--report",
                "json",
            ],
            env=self.env,
            text=True,
            capture_output=True,
        )
        self.assertNotEqual(error.returncode, 0)
        self.assertIn("test-results.json.results", error.stderr)
        self.assertEqual(
            before,
            self.graph_query("MATCH (n) RETURN count(n) AS nodes", original["comparison_id"]),
        )

    def test_strict_check_blocks_type_and_requiredness_changes(self):
        candidate = json.loads((self.bundle / "before/event.json").read_text())
        candidate["properties"]["currency"]["type"] = "integer"
        candidate["properties"]["taxId"] = {"type": "string"}
        candidate["required"].append("taxId")
        (self.bundle / "after/event.json").write_text(json.dumps(candidate))
        check, report = self.strict_check()
        self.assertEqual(check.returncode, 1, check.stderr)
        findings = report["impacts"]
        self.assertEqual(
            {(row["field"], tuple(row["details"])) for row in findings},
            {
                ("/currency", ("type changed",)),
                ("/taxId", ("became required",)),
            },
        )
        self.assertTrue(all(row["verdict"] == "unknown" for row in findings))

    def test_strict_check_follows_references_in_constraints(self):
        before = self.bundle / "before/event.json"
        after = self.bundle / "after/event.json"
        schema = json.loads(before.read_text())
        schema["additionalProperties"] = {"$ref": "#/$defs/extra"}
        schema["$defs"] = {
            "extra": {"allOf": [{"$ref": "#/$defs/extraType"}]},
            "extraType": {"type": "string"},
        }
        before.write_text(json.dumps(schema))
        schema["$defs"]["extraType"]["type"] = "integer"
        after.write_text(json.dumps(schema))

        check, report = self.strict_check()
        self.assertEqual(check.returncode, 1, check.stderr)
        self.assertEqual(report["change_count"], 1)
        self.assertEqual(
            {(row["verdict"], tuple(row["details"])) for row in report["impacts"]},
            {("unknown", ("additionalProperties changed",))},
        )

        schema["$defs"]["extraType"] = {"type": "string", "description": "Extra value"}
        schema["$defs"]["unused"] = {"type": "boolean"}
        after.write_text(json.dumps(schema))
        check, report = self.strict_check()
        self.assertEqual(check.returncode, 0, check.stderr)
        self.assertEqual(report["change_count"], 0)

    def test_explanation_joins_test_proof_and_partial_kafka_path(self):
        trace_file = self.bundle / "invoice-trace.otlp.json"
        trace = json.loads(trace_file.read_text())
        for resource in trace["resourceSpans"]:
            for scope in resource["scopeSpans"]:
                scope["spans"] = [span for span in scope["spans"] if span["kind"] not in (2, 3)]
        trace_file.write_text(json.dumps(trace))
        report = self.native_run()
        output = subprocess.check_output(
            [
                sys.executable,
                "-m",
                "downstream_radar",
                "explain",
                str(self.graph),
                "--comparison-id",
                report["comparison_id"],
                "--format",
                "json",
            ],
            env={**self.env, "RELATE_BIN": RELATE},
            text=True,
        )
        evidence = json.loads(output)["findings"]
        ledger = next(row for row in evidence if row["consumer"] == "Ledger")
        self.assertEqual(ledger["field"], "/currency")
        self.assertTrue(ledger["test_evidence"][0]["reproduces"])
        self.assertTrue(ledger["observed_paths"][0]["partial"])
        self.assertEqual(ledger["observed_paths"][0]["origin"], "kafka")
        self.assertEqual(
            ledger["observed_paths"][0]["steps"][0], "Billing kafka-send invoice.created"
        )
        audit = next(row for row in evidence if row["consumer"] == "Audit")
        self.assertEqual(audit["reason"], "missing_tests")
        self.assertFalse(audit["test_evidence"])

    def test_matching_schema_hashes_do_not_override_a_stale_revision(self):
        manifest_path = self.bundle / "radar.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["baseline"]["revision"] = "expected-base"
        manifest["candidate"]["revision"] = "expected-head"
        manifest_path.write_text(json.dumps(manifest))
        evidence_path = self.bundle / manifest["test_results"]
        evidence = json.loads(evidence_path.read_text())
        for test in evidence["results"]:
            test["baseline"].update(revision="expected-base", run_id="baseline-1")
            test["candidate"].update(revision="unrelated-head", run_id="candidate-1")
        evidence_path.write_text(json.dumps(evidence))
        self.assertEqual(
            {row["reason"] for row in self.native_run()["impacts"]},
            {
                "stale_evidence",
                "missing_tests",
            },
        )

    def test_http_example_uses_pytest_results_from_both_builds(self):
        if importlib.util.find_spec("pytest") is None:
            self.skipTest("pytest extra is required")
        output = self.case / "http-review"
        result = subprocess.run(
            [
                sys.executable,
                str(ROOT / "demo/review.py"),
                "http",
                "--output",
                str(output),
                "--enforce",
            ],
            env={**self.env, "RELATE_BIN": RELATE},
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        evidence = json.loads((output / "evidence.json").read_text())["findings"]
        self.assertEqual(
            {row["consumer"]: row["verdict"] for row in evidence},
            {
                "Checkout": "breaks",
                "Support": "passes",
            },
        )
        checkout = next(row for row in evidence if row["consumer"] == "Checkout")
        test = checkout["test_evidence"][0]
        self.assertNotEqual(test["baseline_revision"], test["candidate_revision"])
        self.assertEqual(test["baseline_run_id"], "local-example")
        self.assertTrue(checkout["observed_paths"])


if __name__ == "__main__":
    unittest.main()
