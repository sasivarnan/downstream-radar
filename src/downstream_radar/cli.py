from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .analysis import analyze
from .contracts import compare
from .documents import Bundle, parse_json
from .graph import QUERY_NAMES, query_text
from .packaging import build_extension
from .report import render_findings, validate_report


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
    query = commands.add_parser("query", help="Print a Cypher query for an existing Radar store.")
    query.add_argument("name", choices=QUERY_NAMES)
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "package":
            build_extension(args.directory, args.archive)
            print(args.directory)
        elif args.command == "query":
            print(query_text(args.name), end="")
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
        else:
            source = (
                sys.stdin.read()
                if args.report == "-"
                else Path(args.report).read_text(encoding="utf-8")
            )
            report = parse_json(source)
            summary = validate_report(report)
            print("\n".join([*render_findings(report), summary.format()]))
            return 0 if args.summary else summary.exit_code(fail_on_unknown=args.fail_on_unknown)
    except (OSError, ValueError) as error:
        print(f"downstream-radar: {error}", file=sys.stderr)
        return 2
    return 0
