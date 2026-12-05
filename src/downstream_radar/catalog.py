from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from .documents import Bundle, InputError, object_value, string_value


@dataclass(frozen=True)
class Ownership:
    owner: str
    repository: str


@dataclass(frozen=True)
class Catalog:
    workspace: str
    recorded_at: str
    contracts: dict[str, Ownership]
    services: dict[str, Ownership]


def recorded_at(value: object) -> str:
    source = "radar.json.catalog.recorded_at"
    text = string_value(value, source)
    try:
        date = datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith("Z") else text)
        if date.utcoffset() is not None and "T" in text:
            return date.astimezone(timezone.utc).isoformat(timespec="microseconds")
    except (ValueError, OverflowError):
        pass
    raise InputError(f"{source}: expected an ISO 8601 timestamp with a time zone")


def read_ownership(value: object, source: str) -> dict[str, Ownership]:
    result = {}
    for key, item in object_value(value, source).items():
        string_value(key, f"{source} key")
        position = f"{source}.{key}"
        entry = object_value(item, position)
        result[key] = Ownership(
            string_value(entry.get("owner"), f"{position}.owner"),
            string_value(entry["repository"], f"{position}.repository")
            if "repository" in entry
            else "",
        )
    return result


def read_catalog(bundle: Bundle, contracts: set[str]) -> Catalog | None:
    if "catalog" not in bundle.manifest:
        return None
    source = "radar.json.catalog"
    value = object_value(bundle.manifest["catalog"], source)
    ownership = read_ownership(value.get("contracts", {}), f"{source}.contracts")
    if unknown := ownership.keys() - contracts:
        raise InputError(f"{source}.contracts: unknown contract {min(unknown)!r}")
    return Catalog(
        string_value(value.get("workspace"), f"{source}.workspace"),
        recorded_at(value.get("recorded_at")),
        ownership,
        read_ownership(value.get("services", {}), f"{source}.services"),
    )
