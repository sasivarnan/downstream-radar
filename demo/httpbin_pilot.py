"""Build a review bundle from two independent httpbin source trees."""

import argparse
import os
import shutil
import sys
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

from demo.review import ROOT, run_tests
from downstream_radar.documents import Bundle, InputError, write_json
from downstream_radar.test_runs import merge_test_runs

BOUNDARY = "http:httpbin:GET /get:200:application/json"


def prepare(args):
    sources = {
        "baseline": args.baseline_source.resolve(),
        "candidate": args.candidate_source.resolve(),
    }
    args.output.mkdir(parents=True)
    manifest = {
        "version": 1,
        "name": "httpbin native response review",
        "catalog": {
            "workspace": "httpbin",
            "recorded_at": args.recorded_at,
            "contracts": {
                BOUNDARY: {"owner": "HTTP API Maintainers", "repository": args.repository}
            },
            "services": {"Query Inspector": {"owner": "Client Integration"}},
        },
        "traces": ["baseline.otlp.json"],
        "test_results": "test-results.json",
    }
    for snapshot, source in sources.items():
        revision = (
            getattr(args, f"{snapshot}_revision")
            or "source:" + sha256((source / "httpbin/core.py").read_bytes()).hexdigest()
        )
        spec = f"{snapshot}.yaml"
        shutil.copyfile(source / "openapi.yaml", args.output / spec)
        manifest[snapshot] = {
            "revision": revision,
            "openapi": [{"service": "httpbin", "spec": spec}],
        }
    write_json(args.output / "radar.json", manifest)

    results = {}
    for snapshot, source in sources.items():
        results[snapshot] = args.output / f"{snapshot}-tests.json"
        run_tests(
            args.output,
            "httpbin",
            snapshot,
            manifest[snapshot]["revision"],
            args.run_id,
            results[snapshot],
            environment={
                "PYTHONPATH": os.pathsep.join((str(source), str(ROOT))),
                "RADAR_TEST_HTTPBIN_NATIVE": "1",
            },
        )
    bundle = Bundle(args.output)
    write_json(bundle.root / bundle.manifest["test_results"], merge_test_runs(**results))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline_source", type=Path)
    parser.add_argument("candidate_source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--baseline-revision")
    parser.add_argument("--candidate-revision")
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--repository", default="psf/httpbin")
    parser.add_argument("--recorded-at", default=datetime.now(timezone.utc).isoformat())
    args = parser.parse_args()
    args.output = args.output.resolve()
    try:
        prepare(args)
    except (OSError, InputError) as error:
        print(f"downstream-radar: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
