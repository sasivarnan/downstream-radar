from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

from .documents import (
    InputError,
    JsonObject,
    array_value,
    check_version,
    object_value,
    parse_json,
    pointer_tokens,
    string_value,
)
from .explain import read_query, require_comparison_id
from .history import contract_consumers, contract_snapshots


@dataclass(frozen=True)
class Approval:
    consumer: str
    comparison_id: str
    approved_by: str
    reason: str


@dataclass(frozen=True)
class Migration:
    workspace: str
    contract: str
    field: str
    replacement: str
    consumers: tuple[str, ...]
    approvals: dict[tuple[str, str], Approval]


def read_migration(path: Path) -> Migration:
    source = str(path)
    document = object_value(parse_json(path.read_text(encoding="utf-8")), source)
    check_version(document, source)
    field = string_value(document.get("field"), f"{source}.field")
    replacement = string_value(document.get("replacement"), f"{source}.replacement")
    pointer_tokens(field)
    pointer_tokens(replacement)
    if field == replacement:
        raise InputError(f"{source}: field and replacement must be different")
    consumers = tuple(
        sorted(
            {
                string_value(name, f"{source}.consumers")
                for name in array_value(document.get("consumers", []), f"{source}.consumers")
            }
        )
    )
    approvals = {}
    for index, item in enumerate(array_value(document.get("approvals", []), f"{source}.approvals")):
        position = f"{source}.approvals[{index}]"
        entry = object_value(item, position)
        approval = Approval(
            string_value(entry.get("consumer"), f"{position}.consumer"),
            require_comparison_id(entry.get("comparison_id")),
            string_value(entry.get("approved_by"), f"{position}.approved_by"),
            string_value(entry.get("reason"), f"{position}.reason"),
        )
        key = (approval.consumer, approval.comparison_id)
        if key in approvals:
            raise InputError(f"{position}: duplicate approval for the same consumer and comparison")
        approvals[key] = approval
    return Migration(
        string_value(document.get("workspace"), f"{source}.workspace"),
        string_value(document.get("contract"), f"{source}.contract"),
        field,
        replacement,
        consumers,
        approvals,
    )


def consumer_result(
    snapshot: JsonObject, consumer: JsonObject, finding: JsonObject, approval: Approval | None
) -> tuple[str, str]:
    if finding.get("verdict") == "breaks":
        return "blocked", "verified break"

    test_evidence = finding.get("test_evidence", [])
    if finding.get("verdict") == "passes":
        if test_evidence and all(
            test["current"]
            and test["baseline_revision"] == snapshot["baseline_revision"]
            and test["candidate_revision"] == snapshot["candidate_revision"]
            and test["baseline_run_id"]
            and test["candidate_run_id"]
            for test in test_evidence
        ):
            return "ready", "consumer tests pass on both revisions"
        return "unknown", "passing tests lack matching revision or run evidence"
    if not test_evidence and approval and approval.approved_by == consumer["owner"]:
        return "approved", approval.reason
    reason = finding.get("reason", "no test evidence for this comparison")
    return "unknown", str(reason).replace("_", " ")


def migration_status(database: Path, plan: Migration, comparison_id: str) -> JsonObject:
    snapshots = contract_snapshots(database, plan.workspace, plan.contract)
    snapshot = next((row for row in snapshots if row["comparison_id"] == comparison_id), None)
    if snapshot is None:
        raise InputError("comparison does not contain the migration contract in this workspace")
    consumers = contract_consumers(
        database, plan.workspace, plan.contract, snapshot["recorded_at"], plan.consumers
    )
    findings = {
        row["consumer"]: row
        for row in read_query(database, "impact", comparison_id=comparison_id)
        if row["boundary"] == plan.contract
        and row["field"] == plan.field
        and row["change"] == "field_removed"
    }
    context = read_query(database, "context", comparison_id=comparison_id)[0]
    gaps = []
    if not findings:
        gaps.append("The comparison must remove the planned field.")
    if (
        plan.replacement not in snapshot["baseline_fields"]
        or plan.replacement not in snapshot["candidate_fields"]
    ):
        gaps.append("The replacement must be present in both contract revisions.")
    if not snapshot["baseline_revision"] or not snapshot["candidate_revision"]:
        gaps.append("The comparison must record both build revisions.")
    if not consumers:
        gaps.append("No downstream consumers are recorded or declared.")
    if any(plan.contract in warning["choices"] for warning in context["warnings"]):
        gaps.append("The comparison has unresolved trace matches for this contract.")

    rows = []
    for consumer in consumers:
        name = consumer["consumer"]
        finding = findings.get(name, {})
        approval = plan.approvals.get((name, comparison_id))
        status, reason = (
            consumer_result(snapshot, consumer, finding, approval)
            if findings
            else ("unknown", "the planned removal has not been tested")
        )
        rows.append(
            {
                **consumer,
                "status": status,
                "reason": reason,
                "test_evidence": finding.get("test_evidence", []),
                "approval": asdict(approval) if status == "approved" and approval else None,
            }
        )
    return {
        "version": 1,
        "workspace": plan.workspace,
        "contract": plan.contract,
        "field": plan.field,
        "replacement": plan.replacement,
        "comparison_id": comparison_id,
        "candidate_revision": snapshot["candidate_revision"],
        "ready": not gaps and all(row["status"] in ("ready", "approved") for row in rows),
        "gaps": gaps,
        "consumers": rows,
    }


def render_migration(result: JsonObject) -> str:
    lines = [f"{result['contract']} · {result['field']} → {result['replacement']}"]
    for row in result["consumers"]:
        lines.append(
            f"{row['status'].upper()} · {row['consumer']} · {row['owner'] or 'unassigned'}"
            f" · {row['reason']}"
        )
        for test in row["test_evidence"]:
            run = test["candidate_run_id"] or "unrecorded run"
            lines.append(f"  {test['name']} · {test['candidate']} · {run}")
    lines.extend(result["gaps"])
    lines.append("Ready to retire" if result["ready"] else "Retirement is blocked")
    return "\n".join(lines)
