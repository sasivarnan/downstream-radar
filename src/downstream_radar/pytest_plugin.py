from __future__ import annotations

from collections.abc import Generator
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from pluggy import Result

from .contracts import Boundary, read_snapshot, snapshot_revision
from .documents import Bundle, InputError, JsonObject, string_value, write_json
from .test_runs import MissingRequiredField


@dataclass
class Capture:
    output: Path
    snapshot: str
    revision: str
    run_id: str
    boundaries: dict[str, Boundary]
    tests: dict[str, JsonObject] = field(default_factory=dict)
    errored: set[str] = field(default_factory=set)


CAPTURE = pytest.StashKey[Capture]()


def pytest_addoption(parser: pytest.Parser) -> None:
    options = parser.getgroup("Downstream Radar")
    options.addoption("--radar-bundle", type=Path, help="Downstream Radar bundle directory")
    options.addoption("--radar-snapshot", choices=("baseline", "candidate"))
    options.addoption("--radar-revision", help="Commit SHA or immutable build ID under test")
    options.addoption("--radar-run-id", help="Test run identifier or URL")
    options.addoption("--radar-output", type=Path, help="Write test evidence to this JSON file")


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "radar(consumer, boundary): export this test as Downstream Radar evidence"
    )
    options = [
        config.getoption(f"radar_{name}")
        for name in ("output", "bundle", "snapshot", "revision", "run_id")
    ]
    if not any(options):
        return
    if not all(options):
        raise pytest.UsageError(
            "Radar requires --radar-bundle, --radar-snapshot, --radar-revision, --radar-run-id and --radar-output"
        )
    output, directory, snapshot, revision, run_id = options
    try:
        bundle = Bundle(directory)
        expected = snapshot_revision(bundle, snapshot)
        if expected is not None and expected != revision:
            raise InputError(
                f"{snapshot} revision {revision!r} differs from bundle revision {expected!r}"
            )
        boundaries = read_snapshot(bundle, snapshot)
    except InputError as error:
        raise pytest.UsageError(str(error)) from error
    config.stash[CAPTURE] = Capture(output, snapshot, revision, run_id, boundaries)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    capture = config.stash.get(CAPTURE, None)
    if capture is None:
        return
    for item in items:
        marker = item.get_closest_marker("radar")
        if marker is None:
            continue
        try:
            consumer = string_value(
                marker.kwargs.get("consumer"), f"{item.nodeid} radar marker.consumer"
            )
            boundary = string_value(
                marker.kwargs.get("boundary"), f"{item.nodeid} radar marker.boundary"
            )
        except InputError as error:
            raise pytest.UsageError(str(error)) from error
        contract = capture.boundaries.get(boundary)
        capture.tests[item.nodeid] = {
            "id": item.nodeid,
            "test": item.nodeid,
            "boundary": boundary,
            "consumer": consumer,
            "schema_sha256": contract.fingerprint if contract else None,
            "status": "skipped",
        }


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item,
    call: pytest.CallInfo[None],
) -> Generator[None, Result[pytest.TestReport], None]:
    outcome = yield
    capture = item.config.stash.get(CAPTURE, None)
    if capture is None or item.nodeid not in capture.tests:
        return
    report = outcome.get_result()
    test = capture.tests[item.nodeid]
    if report.when != "call":
        if report.failed:
            test.update(status="error", failures=[])
            capture.errored.add(item.nodeid)
        return
    if item.nodeid in capture.errored:
        return
    test["status"] = "skipped" if hasattr(report, "wasxfail") else report.outcome
    failure = call.excinfo.value if call.excinfo is not None else None
    if test["status"] == "failed" and isinstance(failure, MissingRequiredField):
        test["failures"] = [{"code": "missing_required_field", "path": failure.path}]


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    capture = session.config.stash.get(CAPTURE, None)
    if capture is None or exitstatus not in (pytest.ExitCode.OK, pytest.ExitCode.TESTS_FAILED):
        return
    try:
        write_json(
            capture.output,
            {
                "version": 1,
                "snapshot": capture.snapshot,
                "revision": capture.revision,
                "run_id": capture.run_id,
                "tests": [capture.tests[key] for key in sorted(capture.tests)],
            },
        )
    except OSError as error:
        raise pytest.UsageError(f"Could not write Radar evidence: {error}") from error
