from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .documents import InputError, JsonObject, fingerprint, pointer_tokens
from .explain import read_query, short_revision


def contract_snapshots(
    database: Path, workspace: str, contract: str, through: str = ""
) -> list[JsonObject]:
    rows = read_query(
        database, "history", contract_id=fingerprint([workspace, contract]), through=through
    )
    if not rows:
        raise InputError(f"contract {contract!r} was not found in workspace {workspace!r}")
    for row in rows:
        row["baseline_fields"].sort()
        row["candidate_fields"].sort()
    return rows


def format_observed(ns: int) -> str | None:
    if not ns:
        return None
    date = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=ns // 1000)
    return date.isoformat(timespec="microseconds")


def contract_consumers(
    database: Path,
    workspace: str,
    contract: str,
    through: str = "",
    expected: tuple[str, ...] = (),
) -> list[JsonObject]:
    owners: dict[str, JsonObject] = {}
    for row in read_query(database, "history_owners", workspace=workspace, through=through):
        owners.setdefault(row["service"], row)
    per_consumer: dict[str, list[JsonObject]] = defaultdict(list)
    for row in read_query(
        database,
        "history_consumers",
        contract_id=fingerprint([workspace, contract]),
        through=through,
    ):
        row["tests"].sort(key=lambda test: test["name"])
        per_consumer[row["consumer"]].append(row)
    consumers = []
    for name in sorted(per_consumer.keys() | set(expected)):
        rows = per_consumer[name]
        assigned = owners.get(name, {})
        latest_tests = next((row for row in rows if row["tests"]), None)
        consumers.append(
            {
                "consumer": name,
                "owner": assigned.get("owner"),
                "repository": assigned.get("repository") or None,
                "observed": any(row["observed_spans"] for row in rows),
                "last_observed_at": format_observed(
                    max((row["last_observed_ns"] or 0 for row in rows), default=0)
                ),
                "latest_tests": latest_tests,
            }
        )
    return consumers


def history(database: Path, workspace: str, contract: str, field: str | None) -> JsonObject:
    comparisons = contract_snapshots(database, workspace, contract)
    current_owner = next((row for row in comparisons if row["owner"]), {})
    if field is not None:
        pointer_tokens(field)
        comparisons = [
            row for row in comparisons if field in row["baseline_fields"] + row["candidate_fields"]
        ]
        if not comparisons:
            raise InputError(f"field {field!r} was not declared for {contract!r}")
        for row in comparisons:
            row["field_baseline"] = field in row["baseline_fields"]
            row["field_candidate"] = field in row["candidate_fields"]
    return {
        "version": 1,
        "workspace": workspace,
        "contract": contract,
        "field": field,
        "consumer_scope": "contract",
        "owner": current_owner.get("owner"),
        "repository": current_owner.get("repository") or None,
        "comparisons": comparisons,
        "consumers": contract_consumers(database, workspace, contract),
    }


def render_history(result: JsonObject) -> str:
    lines = [f"{result['workspace']} · {result['contract']}"]
    if result["field"]:
        lines.append(f"Field {result['field']}")
    lines.append(f"Contract owner {result['owner'] or 'unassigned'}")
    if result["repository"]:
        lines.append(f"Repository {result['repository']}")
    lines.append("")
    for consumer in result["consumers"]:
        observation = consumer["last_observed_at"] or (
            "observed without a timestamp" if consumer["observed"] else "no trace recorded"
        )
        lines.append(
            f"{consumer['consumer']} · {consumer['owner'] or 'unassigned'} · {observation}"
        )
        if latest := consumer["latest_tests"]:
            for test in latest["tests"]:
                revision = short_revision(test["candidate_revision"]) or "unrecorded revision"
                run = test["candidate_run_id"] or "unrecorded run"
                evidence = "" if test["current"] else " (stale)"
                lines.append(
                    f"  {test['name']} · {test['candidate']}{evidence} · {revision} · {run}"
                )
    if not result["consumers"]:
        lines.append("No downstream consumers recorded.")
    lines.extend(("", "Comparisons"))
    for comparison in result["comparisons"]:
        revision = short_revision(comparison["candidate_revision"]) or "unrecorded revision"
        lines.append(f"{comparison['recorded_at']} · {revision} · {comparison['comparison_id']}")
    return "\n".join(lines)
