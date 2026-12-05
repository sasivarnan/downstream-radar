from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from .documents import (
    InputError,
    JsonObject,
    array_value,
    check_version,
    object_value,
    string_value,
)

VERDICTS = ("breaks", "passes", "unknown")


@dataclass(frozen=True)
class ReportSummary:
    breaks: int
    passes: int
    unknown: int
    unresolved_traces: int

    def exit_code(self, *, fail_on_unknown: bool = False) -> int:
        return int(
            self.breaks > 0 or (fail_on_unknown and (self.unknown + self.unresolved_traces) > 0)
        )

    def format(self) -> str:
        result = f"{self.breaks} verified break(s), {self.passes} passing, {self.unknown} unknown"
        if self.unresolved_traces:
            result += f", {self.unresolved_traces} unresolved trace match(es) for changed contracts"
        return result


def validate_report(value: object) -> ReportSummary:
    report = object_value(value, "report")
    check_version(report, "report")
    identifier = string_value(report.get("comparison_id"), "report.comparison_id")
    if not re.fullmatch(r"[a-f0-9]{64}", identifier):
        raise InputError("report.comparison_id: expected a comparison SHA-256 digest")
    for key in ("change_count", "span_count"):
        if type(report.get(key)) is not int or report[key] < 0:
            raise InputError(f"report.{key}: expected a nonnegative integer")

    changes: set[tuple[str, str]] = set()
    findings: set[tuple[str, str, str | None]] = set()
    verdicts: Counter[str] = Counter()
    for index, item in enumerate(array_value(report.get("impacts"), "report.impacts")):
        source = f"report.impacts[{index}]"
        row = object_value(item, source)
        boundary = string_value(row.get("boundary"), f"{source}.boundary")
        field = row.get("field")
        if not isinstance(field, str):
            raise InputError(f"{source}.field: expected a string")
        kind = row.get("change")
        if kind not in ("out_of_scope", "field_removed" if field else "boundary_removed"):
            raise InputError(f"{source}: inconsistent field and change")
        consumer = row.get("consumer")
        if consumer is not None:
            string_value(consumer, f"{source}.consumer")
        if type(row.get("observed")) is not bool or (consumer is None and row["observed"]):
            raise InputError(f"{source}.observed: invalid observation")
        verdict = row.get("verdict")
        if verdict not in VERDICTS:
            raise InputError(f"{source}.verdict: expected breaks, passes, or unknown")
        if kind == "out_of_scope" and verdict != "unknown":
            raise InputError(f"{source}: out-of-scope changes must be unknown")
        failing = test_names(row.get("failing_tests"), f"{source}.failing_tests")
        passing = test_names(row.get("passing_tests"), f"{source}.passing_tests")
        count = row.get("test_count")
        if type(count) is not int or count < len(failing | passing) or failing & passing:
            raise InputError(f"{source}: inconsistent test counts")
        if (verdict == "breaks") != bool(failing) or (
            verdict == "passes" and (count == 0 or len(passing) != count or consumer is None)
        ):
            raise InputError(f"{source}: verdict lacks matching test evidence")
        finding = (boundary, field, consumer)
        if finding in findings:
            raise InputError(f"{source}: duplicate impact row")
        findings.add(finding)
        changes.add((boundary, field))
        verdicts[verdict] += 1

    if report["change_count"] != len(changes):
        raise InputError("report.change_count does not match the impact rows")
    changed_boundaries = {boundary for boundary, _ in changes}
    unresolved = 0
    for index, item in enumerate(array_value(report.get("warnings"), "report.warnings")):
        source = f"report.warnings[{index}]"
        warning = object_value(item, source)
        string_value(warning.get("reason"), f"{source}.reason")
        string_value(warning.get("span"), f"{source}.span")
        choices = set(test_names(warning.get("choices"), f"{source}.choices"))
        unresolved += bool(choices & changed_boundaries)
    return ReportSummary(verdicts["breaks"], verdicts["passes"], verdicts["unknown"], unresolved)


def test_names(value: object, source: str) -> set[str]:
    return {string_value(name, source) for name in array_value(value, source)}


def render_findings(report: JsonObject) -> list[str]:
    lines = []
    for row in report["impacts"]:
        consumer = row["consumer"] or "(no known consumer)"
        field = row["field"] or (
            "(schema root)" if row["change"] == "out_of_scope" else "(boundary removed)"
        )
        parts = [f"{row['verdict'].upper():7} {consumer}: {row['boundary']} {field}"]
        if row["verdict"] == "unknown":
            if reason := row.get("reason"):
                parts.append(reason.replace("_", " "))
            parts.extend(row.get("details", []))
        elif tests := row["failing_tests"] or row["passing_tests"]:
            parts.append(", ".join(tests))
        lines.append(" | ".join(parts))
    return lines


def render_report(report: JsonObject, summary: ReportSummary) -> str:
    lines = [
        f"Downstream Radar | {report['change_count']} change(s) | {report['span_count']} span(s)",
        *render_findings(report),
        summary.format(),
    ]
    for path in report["paths"]:
        lines.append("Trace: " + " -> ".join(path["steps"]))
    for warning in report["warnings"]:
        lines.append(f"Trace warning: {warning['reason'].replace('_', ' ')} ({warning['span']})")
    return "\n".join(lines)
