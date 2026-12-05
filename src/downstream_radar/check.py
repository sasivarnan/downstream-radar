from __future__ import annotations

import os
import subprocess
from pathlib import Path

from .documents import InputError, JsonObject, object_value, parse_json, write_json
from .report import validate_report


def check_bundle(bundle: Path, database: Path, report_path: Path) -> JsonObject:
    if database.resolve() == report_path.resolve():
        raise InputError("the database and JSON report need different paths")
    database.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [
            os.environ.get("RELATE_BIN", "relate"),
            "run",
            "downstream-radar",
            str(bundle),
            "-d",
            str(database),
            "--report",
            "json",
        ],
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise InputError(result.stderr.strip() or "Relate extension failed")
    report = object_value(parse_json(result.stdout), "Relate report")
    validate_report(report)
    write_json(report_path, report)
    return report
