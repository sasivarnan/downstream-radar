from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal, cast

from .contracts import Change, Comparison, removed_field_contains
from .documents import (
    Bundle,
    InputError,
    array_value,
    check_version,
    object_value,
    pointer_tokens,
    string_value,
)

TestStatus = Literal["passed", "failed", "error", "skipped"]
SHA256 = re.compile(r"[a-fA-F0-9]{64}")


@dataclass(frozen=True, order=True)
class Failure:
    code: str
    path: str


@dataclass(frozen=True)
class TestRun:
    status: TestStatus
    schema_sha256: str | None
    failures: tuple[Failure, ...]
    revision: str | None
    run_id: str | None


@dataclass(frozen=True)
class ConsumerTest:
    name: str
    boundary: str
    consumer: str
    source: str
    baseline: TestRun
    candidate: TestRun
    current: bool

    def reproduces(self, change: Change) -> bool:
        return (
            self.current
            and self.baseline.status == "passed"
            and self.candidate.status == "failed"
            and change.kind == "field_removed"
            and any(
                failure.code == "missing_required_field"
                and removed_field_contains(change.field, failure.path)
                for failure in self.candidate.failures
            )
        )


def parse_test_run(value: object, source: str) -> TestRun:
    data = object_value(value, source)
    status = data.get("status")
    if status not in ("passed", "failed", "error", "skipped"):
        raise InputError(f"{source}.status: expected passed, failed, error, or skipped")
    schema_sha256 = data.get("schema_sha256")
    if schema_sha256 is not None and (
        not isinstance(schema_sha256, str) or not SHA256.fullmatch(schema_sha256)
    ):
        raise InputError(f"{source}.schema_sha256: expected a SHA-256 digest or null")
    failures = set()
    for index, item in enumerate(array_value(data.get("failures", []), f"{source}.failures")):
        position = f"{source}.failures[{index}]"
        item = object_value(item, position)
        path = string_value(item.get("path"), f"{position}.path")
        try:
            pointer_tokens(path)
        except InputError as error:
            raise InputError(f"{position}.path: {error}") from error
        failures.add(Failure(string_value(item.get("code"), f"{position}.code"), path))
    if failures and status != "failed":
        raise InputError(f"{source}: structured failures require status 'failed'")
    return TestRun(
        cast(TestStatus, status),
        schema_sha256.lower() if schema_sha256 else None,
        tuple(sorted(failures)),
        optional_text(data, "revision", source),
        optional_text(data, "run_id", source),
    )


def optional_text(document: dict[str, object], name: str, source: str) -> str | None:
    value = document.get(name)
    return string_value(value, f"{source}.{name}") if value is not None else None


def read_consumer_tests(bundle: Bundle, comparison: Comparison) -> tuple[ConsumerTest, ...]:
    filename = bundle.manifest.get("test_results")
    if filename is None:
        return ()
    filename = string_value(filename, "radar.json.test_results")
    document = object_value(bundle.read(filename), filename)
    check_version(document, filename)
    tests: dict[tuple[str, str, str], ConsumerTest] = {}
    boundaries = comparison.boundaries
    for index, item in enumerate(array_value(document.get("results"), f"{filename}.results")):
        position = f"{filename}.results[{index}]"
        item = object_value(item, position)
        boundary = string_value(item.get("boundary"), f"{position}.boundary")
        consumer = string_value(item.get("consumer"), f"{position}.consumer")
        name = string_value(item.get("id"), f"{position}.id")
        source = string_value(item.get("test"), f"{position}.test")
        identity = (boundary, consumer, name)
        if identity in tests:
            raise InputError(f"{position}: duplicate test {name!r} for {consumer} on {boundary}")
        if boundary not in boundaries:
            raise InputError(f"{position}.boundary: unknown boundary {boundary}")
        baseline = parse_test_run(item.get("baseline"), f"{position}.baseline")
        candidate = parse_test_run(item.get("candidate"), f"{position}.candidate")
        before = comparison.baseline.get(boundary)
        after = comparison.candidate.get(boundary)
        current = baseline.schema_sha256 == (
            before.fingerprint if before else None
        ) and candidate.schema_sha256 == (after.fingerprint if after else None)
        if comparison.baseline_revision is not None:
            current = (
                current
                and baseline.revision == comparison.baseline_revision
                and bool(baseline.run_id)
            )
        if comparison.candidate_revision is not None:
            current = (
                current
                and candidate.revision == comparison.candidate_revision
                and bool(candidate.run_id)
            )
        tests[identity] = ConsumerTest(
            name, boundary, consumer, source, baseline, candidate, current
        )
    return tuple(tests[key] for key in sorted(tests))
