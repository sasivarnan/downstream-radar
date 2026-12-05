from __future__ import annotations

from pathlib import Path

from .documents import (
    InputError,
    JsonObject,
    array_value,
    check_version,
    object_value,
    parse_json,
    pointer_tokens,
    pointer_value,
    string_value,
)
from .evidence import parse_test_run


class MissingRequiredField(AssertionError):
    def __init__(self, path: str):
        self.path = path
        super().__init__(f"missing required field {path}")


def require_field(payload: object, path: str) -> object:
    if not pointer_tokens(path):
        raise ValueError("require_field needs a nonempty JSON Pointer")
    try:
        return pointer_value(payload, path)
    except (KeyError, IndexError) as error:
        raise MissingRequiredField(path) from error


def read_snapshot_run(path: Path, snapshot: str) -> dict[tuple[str, str, str], JsonObject]:
    document = object_value(parse_json(path.read_text(encoding="utf-8")), str(path))
    check_version(document, str(path))
    if document.get("snapshot") != snapshot:
        raise InputError(f"{path}: expected a {snapshot} pytest run")
    revision = string_value(document.get("revision"), f"{path}.revision")
    run_id = string_value(document.get("run_id"), f"{path}.run_id")
    results = {}
    for index, entry in enumerate(array_value(document.get("tests"), f"{path}.tests")):
        source = f"{path}.tests[{index}]"
        test = object_value(entry, source)
        boundary = string_value(test.get("boundary"), f"{source}.boundary")
        consumer = string_value(test.get("consumer"), f"{source}.consumer")
        name = string_value(test.get("id"), f"{source}.id")
        test_source = string_value(test.get("test"), f"{source}.test")
        run = {
            "status": test.get("status"),
            "schema_sha256": test.get("schema_sha256"),
            "failures": test.get("failures", []),
            "revision": revision,
            "run_id": run_id,
        }
        parse_test_run(run, source)
        identity = (boundary, consumer, name)
        if identity in results:
            raise InputError(f"{source}: duplicate test {name!r} for {consumer} on {boundary}")
        results[identity] = {"test": test_source, "run": run}
    return results


def merge_test_runs(baseline: Path, candidate: Path) -> JsonObject:
    before = read_snapshot_run(baseline, "baseline")
    after = read_snapshot_run(candidate, "candidate")
    results = []
    for identity in sorted(before.keys() | after.keys()):
        boundary, consumer, name = identity
        prior, current = before.get(identity), after.get(identity)
        test = current or prior
        assert test is not None
        missing = {"status": "skipped", "schema_sha256": None}
        results.append(
            {
                "id": name,
                "boundary": boundary,
                "consumer": consumer,
                "test": test["test"],
                "baseline": prior["run"] if prior else missing,
                "candidate": current["run"] if current else missing,
            }
        )
    return {"version": 1, "results": results}
