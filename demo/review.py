import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from downstream_radar.check import check_bundle
from downstream_radar.contracts import read_snapshot
from downstream_radar.documents import Bundle, InputError, fingerprint, write_json
from downstream_radar.explain import explain, render_explanation
from downstream_radar.packaging import build_extension
from downstream_radar.report import validate_report
from downstream_radar.test_runs import merge_test_runs

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOTS = {"baseline": "before", "candidate": "after"}
FIXTURES = {"invoice": "invoices", "http": "http", "httpbin": "httpbin"}


def git_output(*arguments):
    result = subprocess.run(["git", *arguments], cwd=ROOT, capture_output=True, check=False)
    if result.returncode:
        raise InputError(result.stderr.decode().strip())
    return result.stdout


def use_git_snapshots(bundle, case, refs):
    revisions = {}
    for snapshot, reference in refs.items():
        revision = (
            git_output("rev-parse", "--verify", "--end-of-options", f"{reference}^{{commit}}")
            .decode()
            .strip()
        )
        fixture = SNAPSHOTS[snapshot]
        files = (
            (("openapi.yaml", f"{fixture}.yaml"),)
            if case == "httpbin"
            else (
                ("after/event.json", f"{fixture}/event.json"),
                ("payloads/after.json", f"payloads/{fixture}.json"),
            )
        )
        for source, destination in files:
            (bundle / destination).write_bytes(
                git_output("show", f"{revision}:demo/{FIXTURES[case]}/{source}")
            )
        revisions[snapshot] = revision
    return revisions


def use_fixture_snapshots(bundle):
    return {
        snapshot: "fixture:"
        + fingerprint(
            {
                "schemas": {
                    key: value.fingerprint for key, value in read_snapshot(bundle, snapshot).items()
                },
                "payload": bundle.read(f"payloads/{fixture}.json"),
            }
        )
        for snapshot, fixture in SNAPSHOTS.items()
    }


def run_tests(bundle, name, snapshot, revision, run_id, output, environment=None):
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "downstream_radar.pytest_plugin",
            f"demo/contracts/{name}_checks.py",
            "--radar-bundle",
            str(bundle),
            "--radar-snapshot",
            snapshot,
            "--radar-revision",
            revision,
            "--radar-run-id",
            run_id,
            "--radar-output",
            str(output),
        ],
        cwd=ROOT,
        env={
            **os.environ,
            "RADAR_TEST_BUNDLE": str(bundle),
            "RADAR_TEST_SNAPSHOT": snapshot,
            **(environment or {}),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode not in (0, 1) or not output.is_file():
        raise InputError(
            f"{snapshot} pytest did not produce evidence\n{result.stdout}{result.stderr}"
        )


def review(args, work):
    bundle_path = work / "bundle"
    shutil.copytree(ROOT / "demo" / FIXTURES[args.case], bundle_path)
    bundle = Bundle(bundle_path)
    revisions = (
        use_git_snapshots(
            bundle_path,
            args.case,
            {"baseline": args.baseline_ref, "candidate": args.candidate_ref},
        )
        if args.baseline_ref
        else use_fixture_snapshots(bundle)
    )
    for snapshot, revision in revisions.items():
        bundle.manifest[snapshot]["revision"] = revision
    write_json(bundle_path / "radar.json", bundle.manifest)

    outputs = {}
    for snapshot, revision in revisions.items():
        output = work / f"{snapshot}-tests.json"
        run_tests(bundle_path, args.case, snapshot, revision, args.run_id, output)
        outputs[snapshot] = output
        shutil.copyfile(output, args.output / output.name)
    write_json(bundle_path / bundle.manifest["test_results"], merge_test_runs(**outputs))
    if args.case == "httpbin":
        for snapshot in SNAPSHOTS:
            shutil.copyfile(
                bundle_path / f"{snapshot}.otlp.json", args.output / f"{snapshot}.otlp.json"
            )

    os.environ.update(
        {
            "XDG_CONFIG_HOME": str(work / "config"),
            "XDG_DATA_HOME": str(work / "data"),
            "RELATE_TELEMETRY": "off",
        }
    )
    extension = work / "extension"
    build_extension(extension)
    installation = subprocess.run(
        [
            os.environ.get("RELATE_BIN", "relate"),
            "extension",
            "install",
            "downstream-radar",
            "--from",
            str(extension),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if installation.returncode:
        raise InputError(installation.stderr.strip())

    database = args.output / "impact.rl"
    report = check_bundle(bundle_path, database, args.output / "report.json")
    proof = explain(database, report["comparison_id"])
    write_json(args.output / "evidence.json", proof)
    summary = render_explanation(proof, "markdown")
    (args.output / "summary.md").write_text(summary + "\n", encoding="utf-8")
    print(render_explanation(proof, "text"))
    return validate_report(report).exit_code(fail_on_unknown=True) if args.enforce else 0


def main():
    parser = argparse.ArgumentParser(description="Run a contract review with pytest evidence.")
    parser.add_argument("case", choices=FIXTURES)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--baseline-ref")
    parser.add_argument("--candidate-ref")
    parser.add_argument("--run-id", default="local-example")
    parser.add_argument("--enforce", action="store_true")
    args = parser.parse_args()
    if bool(args.baseline_ref) != bool(args.candidate_ref):
        parser.error("Git review requires both refs")
    if args.baseline_ref and args.case == "http":
        parser.error("Git review is available for invoice and httpbin")
    if not args.baseline_ref and args.case == "httpbin":
        parser.error("httpbin requires baseline and candidate Git refs")
    args.output = args.output.resolve()
    try:
        args.output.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory() as directory:
            return review(args, Path(directory))
    except (OSError, ValueError) as error:
        print(f"downstream-radar: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
