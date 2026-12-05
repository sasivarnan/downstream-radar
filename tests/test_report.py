import unittest
from copy import deepcopy

from downstream_radar.documents import InputError
from downstream_radar.report import validate_report


class GateTest(unittest.TestCase):
    def setUp(self):
        self.report = {
            "version": 1,
            "comparison_id": "a" * 64,
            "change_count": 1,
            "span_count": 1,
            "impacts": [
                {
                    "boundary": "kafka:demo/invoice.created#InvoiceCreated",
                    "field": "/currency",
                    "change": "field_removed",
                    "consumer": "Billing",
                    "observed": True,
                    "verdict": "passes",
                    "failing_tests": [],
                    "passing_tests": ["requires_id"],
                    "test_count": 1,
                }
            ],
            "warnings": [],
        }

    def test_strict_gate_blocks_ambiguity_on_an_impacted_boundary(self):
        self.report["warnings"].append(
            {
                "span": "a",
                "reason": "ambiguous_boundary",
                "choices": [self.report["impacts"][0]["boundary"], "other"],
            }
        )
        summary = validate_report(self.report)
        self.assertEqual(summary.exit_code(), 0)
        self.assertEqual(summary.exit_code(fail_on_unknown=True), 1)
        self.report["warnings"][0]["choices"] = ["other", "another"]
        self.assertEqual(validate_report(self.report).exit_code(fail_on_unknown=True), 0)

    def test_gate_refuses_incomplete_or_inconsistent_reports(self):
        for edit in ({"change_count": 2}, {"impacts": []}, {"version": True}):
            with self.subTest(edit=edit), self.assertRaises(InputError):
                validate_report(self.report | edit)
        invalid = deepcopy(self.report)
        invalid["impacts"][0]["verdict"] = "breaks"
        with self.assertRaisesRegex(InputError, "lacks matching test evidence"):
            validate_report(invalid)
