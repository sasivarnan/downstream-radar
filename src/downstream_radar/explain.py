from __future__ import annotations

import json
import os
import re
import subprocess
from collections import defaultdict
from html import escape
from pathlib import Path
from typing import Any

from .documents import InputError, JsonObject, array_value, object_value, parse_json
from .graph import query_text


def read_query(database: Path, query: str, **parameters: object) -> list[JsonObject]:
    flags = [
        part
        for key, value in parameters.items()
        for part in ("--param", f"{key}={json.dumps(value)}")
    ]
    result = subprocess.run(
        [
            os.environ.get("RELATE_BIN", "relate"),
            "query",
            "-d",
            str(database),
            "--read-only",
            "--no-agent-mode",
            "--max-rows",
            "0",
            "--json",
            *flags,
        ],
        input=query_text(query),
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise InputError(result.stderr.strip() or f"Relate query {query} failed")
    document = object_value(parse_json(result.stdout), f"Relate query {query}")
    if document.get("truncated") or document.get("rowCap"):
        raise InputError(f"Relate truncated query {query}")
    return [object_value(row, query) for row in array_value(document.get("data"), query)]


def require_comparison_id(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{64}", value):
        raise InputError("comparison ID must be a 64-character hexadecimal digest")
    return value


def explain(database: Path, comparison_id: str) -> JsonObject:
    require_comparison_id(comparison_id)
    context = read_query(database, "context", comparison_id=comparison_id)
    if len(context) != 1:
        raise InputError("comparison not found in the supplied Relate store")
    context[0]["warnings"].sort(key=lambda warning: (warning["span"], warning["reason"]))
    findings = read_query(database, "impact", comparison_id=comparison_id)
    paths = defaultdict(list)
    if findings:
        for path in read_query(database, "trace", comparison_id=comparison_id):
            paths[path["boundary"], path["consumer"]].append(path)
    for row in findings:
        row["test_evidence"].sort(key=lambda test: test["name"])
        row["observed_paths"] = paths[row["boundary"], row["consumer"]]
    return {"version": 1, **context[0], "findings": findings}


def cell(value: str) -> str:
    return escape(value).replace("|", "&#124;").replace("\n", " ").replace("\r", " ")


def test_result(test: JsonObject) -> str:
    suffix = ""
    if not test["current"]:
        suffix = " (stale)"
    elif test["reproduces"]:
        suffix = " (reproduces this change)"
    provenance = ", ".join(
        f"{snapshot} {short_revision(test[f'{snapshot}_revision'])} · run {test[f'{snapshot}_run_id']}"
        for snapshot in ("baseline", "candidate")
        if test.get(f"{snapshot}_revision")
    )
    references = [
        source for source in (test["source"], provenance) if source and source != test["name"]
    ]
    extra = f" ({'; '.join(references)})" if references else ""
    return f"{test['name']}: {test['baseline']} → {test['candidate']}{suffix}{extra}"


def short_revision(revision: str) -> str:
    prefix, separator, identifier = revision.rpartition(":")
    if re.fullmatch(r"[a-f0-9]{40,64}", identifier):
        return f"{prefix}{separator}{identifier[:12]}"
    return revision


def render_explanation(result: JsonObject, mode: str) -> str:
    if mode == "json":
        return json.dumps(result, sort_keys=True, ensure_ascii=True)
    markdown = mode == "markdown"
    lines = ["## Downstream Radar" if markdown else "Downstream Radar"]
    findings = result["findings"]
    if not findings:
        return "\n".join([*lines, "", "No field removals or tracked schema changes detected."])
    if markdown:
        lines.extend(
            [
                "",
                "| Change | Consumer | Result | Observed path | Tests |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
    for row in findings:
        field = row["field"] or (
            "schema root" if row["change"] == "out_of_scope" else "boundary removed"
        )
        change = f"{row['boundary']} · {field}"
        verdict = row["verdict"].upper()
        details = row.get("details") or []
        status = f"{verdict} ({str(row['reason']).replace('_', ' ')})"
        if details:
            status += " · " + ", ".join(details)
        path_text = [path_label(path) for path in row["observed_paths"]]
        test_text = [test_result(test) for test in row["test_evidence"]]
        consumer = row["consumer"] or "No known consumer"
        if markdown:
            items = [
                cell(change),
                cell(consumer),
                cell(status),
                "<br>".join(map(cell, path_text)) or "No path captured",
                "<br>".join(map(cell, test_text)) or "No test evidence",
            ]
            lines.append("| " + " | ".join(items) + " |")
        else:
            lines.extend(
                [
                    "",
                    f"{consumer} · {change} · {status}",
                    *(f"  Path {item}" for item in path_text or ["not captured"]),
                    *(f"  Test {item}" for item in test_text or ["evidence missing"]),
                ]
            )
    warnings = [warning for warning in result["warnings"] if warning["affects_change"]]
    if warnings:
        lines.append("")
        for warning in warnings:
            message = f"Trace warning {warning['reason'].replace('_', ' ')} ({warning['span']})"
            lines.append(f"- {cell(message)}" if markdown else message)
    return "\n".join(lines)


def path_label(path: dict[str, Any]) -> str:
    chain = " → ".join(path["steps"])
    return f"{chain} (partial capture)" if path["partial"] else chain
