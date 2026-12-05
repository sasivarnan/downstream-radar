from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .analysis import analyze
from .check import check_bundle
from .contracts import compare
from .documents import Bundle, InputError, object_value, parse_json, write_json
from .explain import explain, render_explanation, require_comparison_id
from .graph import QUERY_NAMES, query_text
from .history import history, render_history
from .migration import migration_status, read_migration, render_migration
from .packaging import build_extension
from .report import render_findings, validate_report
from .shared_history import check_shared_history
from .test_runs import merge_test_runs


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        prog="downstream-radar", description="Review and manage HTTP and Kafka contract changes."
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
    check.add_argument("--history", metavar="S3_URI", help="Restore a shared Relate history store.")
    check.add_argument("--publish-history", action="store_true", help="Publish the updated store.")
    check.add_argument(
        "--initialize-history", action="store_true", help="Allow the first publication."
    )
    query = commands.add_parser("query", help="Print a Cypher query for an existing Radar store.")
    query.add_argument("name", choices=QUERY_NAMES)
    describe = commands.add_parser(
        "explain", help="Read joined consumer evidence from a Relate store."
    )
    describe.add_argument("database", type=Path)
    comparison_arguments(describe)
    describe.add_argument("--format", choices=("text", "json", "markdown"), default="text")
    timeline = commands.add_parser("history", help="Find contract owners and downstream evidence.")
    timeline.add_argument("database", type=Path)
    timeline.add_argument("--workspace", required=True)
    timeline.add_argument("--contract", required=True)
    timeline.add_argument("--field", help="Limit comparisons to a field by JSON Pointer.")
    timeline.add_argument("--format", choices=("text", "json"), default="text")
    migration = commands.add_parser("migration", help="Check readiness to retire a contract field.")
    migration.add_argument("database", type=Path)
    migration.add_argument("plan", type=Path)
    comparison_arguments(migration)
    migration.add_argument("--format", choices=("text", "json"), default="text")
    migration.add_argument(
        "--enforce", action="store_true", help="Exit 1 if retirement is blocked."
    )
    evidence = commands.add_parser("evidence", help="Merge baseline and candidate pytest runs.")
    evidence.add_argument("baseline", type=Path)
    evidence.add_argument("candidate", type=Path)
    evidence.add_argument("--output", type=Path, required=True)
    return root


def comparison_arguments(command: argparse.ArgumentParser) -> None:
    comparison = command.add_mutually_exclusive_group(required=True)
    comparison.add_argument("--report", type=Path)
    comparison.add_argument("--comparison-id")


def comparison_id(args: argparse.Namespace) -> str:
    if args.report:
        report = object_value(parse_json(args.report.read_text(encoding="utf-8")), "report")
        return require_comparison_id(report.get("comparison_id"))
    return require_comparison_id(args.comparison_id)


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "package":
            build_extension(args.directory, args.archive)
            print(args.directory)
        elif args.command == "query":
            print(query_text(args.name), end="")
        elif args.command == "explain":
            print(render_explanation(explain(args.database, comparison_id(args)), args.format))
        elif args.command == "history":
            result = history(args.database, args.workspace, args.contract, args.field)
            print(
                json.dumps(result, sort_keys=True)
                if args.format == "json"
                else render_history(result)
            )
        elif args.command == "migration":
            result = migration_status(args.database, read_migration(args.plan), comparison_id(args))
            print(
                json.dumps(result, sort_keys=True)
                if args.format == "json"
                else render_migration(result)
            )
            return int(args.enforce and not result["ready"])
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
                if args.history:
                    report = check_shared_history(
                        args.bundle,
                        args.database,
                        args.report,
                        args.history,
                        publish=args.publish_history,
                        initialize=args.initialize_history,
                    )
                elif args.publish_history or args.initialize_history:
                    raise InputError("history write flags require --history")
                else:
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
