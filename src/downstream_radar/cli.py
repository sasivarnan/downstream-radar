from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .analysis import analyze
from .check import check_bundle
from .contracts import compare
from .documents import Bundle, object_value, parse_json, string_value, write_json
from .explain import explain, render_explanation
from .graph import QUERY_NAMES, query_text
from .packaging import build_extension
from .report import render_findings, validate_report
from .test_runs import merge_test_runs


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        prog="downstream-radar", description="Review HTTP and Kafka schema changes."
    )
    root.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = root.add_subparsers(dest="command", required=True)
    package = commands.add_parser("package", help="Build an installable Relate extension.")
    package.add_argument("directory", type=Path, nargs="?", default=Path("build/extension"))
    package.add_argument("--archive", type=Path, help="Also write a release tar.gz.")
    for name, help_text in (
        ("validate", "Validate a comparison bundle."),
        ("fingerprints", "Print each baseline and candidate contract fingerprint."),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("bundle", type=Path)
    gate = commands.add_parser("gate", help="Evaluate a saved JSON report for CI.")
    gate.add_argument("report", help="Report file path, or - for stdin.")
    gate.add_argument(
        "--fail-on-unknown",
        action="store_true",
        help="Also fail on missing, inconclusive, or ambiguous evidence.",
    )
    gate.add_argument(
        "--summary", action="store_true", help="Print the report without applying the gate."
    )
    check = commands.add_parser("check", help="Run the Relate extension and apply the CI gate.")
    check.add_argument("bundle", type=Path)
    check.add_argument("--database", type=Path, default=Path("build/radar/impact.rl"))
    check.add_argument("--report", type=Path, default=Path("build/radar/report.json"))
    check.add_argument("--fail-on-unknown", action="store_true")
    query = commands.add_parser("query", help="Print a Cypher query for an existing Radar store.")
    query.add_argument("name", choices=QUERY_NAMES)
    describe = commands.add_parser(
        "explain", help="Read joined consumer evidence from a Relate store."
    )
    describe.add_argument("database", type=Path)
    comparison = describe.add_mutually_exclusive_group(required=True)
    comparison.add_argument("--report", type=Path)
    comparison.add_argument("--comparison-id")
    describe.add_argument("--format", choices=("text", "json", "markdown"), default="text")
    evidence = commands.add_parser("evidence", help="Merge baseline and candidate pytest runs.")
    evidence.add_argument("baseline", type=Path)
    evidence.add_argument("candidate", type=Path)
    evidence.add_argument("--output", type=Path, required=True)
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "package":
            build_extension(args.directory, args.archive)
            print(args.directory)
        elif args.command == "query":
            print(query_text(args.name), end="")
        elif args.command == "explain":
            comparison_id = args.comparison_id
            if args.report:
                report = object_value(parse_json(args.report.read_text(encoding="utf-8")), "report")
                comparison_id = string_value(report.get("comparison_id"), "report.comparison_id")
            print(render_explanation(explain(args.database, comparison_id), args.format))
        elif args.command == "evidence":
            write_json(args.output, merge_test_runs(args.baseline, args.candidate))
        elif args.command == "fingerprints":
            comparison = compare(Bundle(args.bundle))
            fingerprints = {
                "baseline": {
                    key: boundary.fingerprint for key, boundary in comparison.baseline.items()
                },
                "candidate": {
                    key: boundary.fingerprint for key, boundary in comparison.candidate.items()
                },
            }
            print(json.dumps(fingerprints, indent=2, sort_keys=True))
        elif args.command == "validate":
            analysis = analyze(Bundle(args.bundle))
            print(
                f"{analysis.id} | {len(analysis.comparison.changes)} change(s) | "
                f"{len(analysis.spans)} span(s) | {len(analysis.tests)} consumer test(s)"
            )
        elif args.command in ("gate", "check"):
            if args.command == "check":
                report = check_bundle(args.bundle, args.database, args.report)
            else:
                source = (
                    sys.stdin.read()
                    if args.report == "-"
                    else Path(args.report).read_text(encoding="utf-8")
                )
                report = parse_json(source)
            summary = validate_report(report)
            print("\n".join([*render_findings(report), summary.format()]))
            return (
                0
                if getattr(args, "summary", False)
                else summary.exit_code(fail_on_unknown=args.fail_on_unknown)
            )
    except (OSError, ValueError) as error:
        print(f"downstream-radar: {error}", file=sys.stderr)
        return 2
    return 0
