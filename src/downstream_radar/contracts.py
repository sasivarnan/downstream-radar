from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal
from urllib.parse import unquote

from .documents import (
    ARRAY_INDEX,
    Bundle,
    InputError,
    JsonObject,
    array_value,
    fingerprint,
    object_value,
    pointer_escape,
    pointer_tokens,
    pointer_value,
    string_value,
)

HTTP_METHODS = frozenset("get put post delete options head patch trace".split())
HTTP_RESPONSE_CODE = re.compile(r"[1-5](?:[0-9]{2}|XX)|default")


@dataclass(frozen=True)
class HttpResponse:
    service: str
    method: str
    route: str
    status: str
    media_type: str
    declared_statuses: tuple[str, ...] = ()

    @property
    def key(self) -> str:
        return f"http:{self.service}:{self.method} {self.route}:{self.status}:{self.media_type}"


@dataclass(frozen=True)
class KafkaEvent:
    cluster: str
    topic: str
    event: str

    @property
    def key(self) -> str:
        return f"kafka:{self.cluster}/{self.topic}#{self.event}"


@dataclass(frozen=True)
class Boundary:
    contract: HttpResponse | KafkaEvent
    source: str
    fields: tuple[str, ...]
    fingerprint: str


@dataclass(frozen=True)
class Change:
    boundary: str
    kind: Literal["field_removed", "boundary_removed"]
    field: str = ""


@dataclass(frozen=True)
class Comparison:
    baseline: dict[str, Boundary]
    candidate: dict[str, Boundary]
    changes: tuple[Change, ...]

    @property
    def boundaries(self) -> dict[str, Boundary]:
        return self.baseline | self.candidate


def reference_target(reference: object, document: object) -> object:
    if not isinstance(reference, str) or not (reference == "#" or reference.startswith("#/")):
        raise InputError(f"unsupported reference {reference!r}; use a local JSON Pointer")
    try:
        return pointer_value(document, unquote(reference[1:]))
    except (KeyError, IndexError, InputError) as error:
        raise InputError(f"unresolved local reference {reference}") from error


def resolve_openapi_reference(value: object, document: JsonObject) -> object:
    visited: set[int] = set()
    while isinstance(value, dict) and "$ref" in value:
        if id(value) in visited:
            raise InputError(f"cyclic reference {value['$ref']}")
        visited.add(id(value))
        value = reference_target(value["$ref"], document)
    return value


def schema_fields(
    schema: object,
    document: object,
    path: str = "",
    ancestors: frozenset[int] = frozenset(),
) -> set[str]:
    if isinstance(schema, bool):
        return set()

    source = f"schema at {path or '/'}"
    schema = object_value(schema, source)
    if id(schema) in ancestors:
        raise InputError(f"{source}: recursive schemas are unsupported")
    unsupported = sorted({"oneOf", "anyOf", "if", "prefixItems", "$dynamicRef"} & schema.keys())
    if unsupported:
        raise InputError(f"{source}: unsupported keyword {unsupported[0]}")
    if "$id" in schema and schema is not document:
        raise InputError(f"{source}: nested schema IDs are unsupported")

    lineage = ancestors | {id(schema)}
    fields: set[str] = set()
    if "$ref" in schema:
        fields.update(
            schema_fields(reference_target(schema["$ref"], document), document, path, lineage)
        )

    properties = object_value(schema.get("properties", {}), f"{source}.properties")
    for name, child in properties.items():
        if name == "*":
            raise InputError(f"{source}: '*' is reserved for array items in field paths")
        pointer = f"{path}/{pointer_escape(name)}"
        fields.add(pointer)
        fields.update(schema_fields(child, document, pointer, lineage))
    if "items" in schema:
        fields.update(schema_fields(schema["items"], document, f"{path}/*", lineage))
    for member in array_value(schema.get("allOf", []), f"{source}.allOf"):
        fields.update(schema_fields(member, document, path, lineage))
    return fields


def create_boundary(
    contract: HttpResponse | KafkaEvent, source: str, schema: object, document: object
) -> Boundary:
    try:
        fields = tuple(sorted(schema_fields(schema, document)))
        digest = fingerprint({"schema": schema, "document": document})
    except (ValueError, TypeError) as error:
        raise InputError(f"{source}: {contract.key}: {error}") from error
    return Boundary(contract, source, fields, digest)


def openapi_boundaries(bundle: Bundle, entry: JsonObject, position: str) -> list[Boundary]:
    service = string_value(entry.get("service"), f"{position}.service")
    source = string_value(entry.get("spec"), f"{position}.spec")
    document = object_value(bundle.read(source), source)
    if not re.fullmatch(r"3\.1\.\d+", str(document.get("openapi", ""))):
        raise InputError(f"{source}: expected an OpenAPI 3.1 document")

    boundaries = []
    for route, path_item in object_value(document.get("paths", {}), f"{source}.paths").items():
        if not route.startswith("/"):
            if route.startswith("x-"):
                continue
            raise InputError(f"{source}.paths: invalid route {route!r}")
        operations = object_value(
            resolve_openapi_reference(path_item, document), f"{source}: {route}"
        )
        for method in sorted(operations.keys() & HTTP_METHODS):
            operation_source = f"{source}: {method.upper()} {route}"
            operation = object_value(operations[method], operation_source)
            responses = object_value(
                operation.get("responses", {}), f"{operation_source}.responses"
            )
            declared_statuses = tuple(
                sorted(status for status in responses if HTTP_RESPONSE_CODE.fullmatch(status))
            )
            for status, response in responses.items():
                if status.startswith("x-"):
                    continue
                if not HTTP_RESPONSE_CODE.fullmatch(status):
                    raise InputError(f"{operation_source}: invalid response status {status!r}")
                response_source = f"{operation_source} {status}"
                response = object_value(
                    resolve_openapi_reference(response, document), response_source
                )
                content = object_value(response.get("content", {}), f"{response_source}.content")
                for media_type, value in content.items():
                    media = media_type.lower()
                    if media != "application/json" and not media.endswith("+json"):
                        continue
                    entry = object_value(value, f"{response_source} {media}")
                    if "schema" in entry:
                        contract = HttpResponse(
                            service, method.upper(), route, status, media, declared_statuses
                        )
                        boundaries.append(
                            create_boundary(contract, source, entry["schema"], document)
                        )
    return boundaries


def kafka_boundary(bundle: Bundle, entry: JsonObject, position: str) -> Boundary:
    cluster = string_value(entry.get("cluster"), f"{position}.cluster")
    topic = string_value(entry.get("topic"), f"{position}.topic")
    event = string_value(entry.get("event"), f"{position}.event")
    if not re.fullmatch(r"[A-Za-z0-9._-]+", topic) or topic in {".", ".."}:
        raise InputError(f"{position}.topic: invalid Kafka topic {topic!r}")
    source = string_value(entry.get("schema"), f"{position}.schema")
    schema = bundle.read(source)
    return create_boundary(KafkaEvent(cluster, topic, event), source, schema, schema)


def read_snapshot(bundle: Bundle, name: str) -> dict[str, Boundary]:
    snapshot = object_value(bundle.manifest.get(name), f"radar.json.{name}")
    if not {"openapi", "events"} & snapshot.keys():
        raise InputError(
            f"radar.json.{name}: specify openapi or events (an empty array is allowed)"
        )
    boundaries: dict[str, Boundary] = {}
    for kind in ("openapi", "events"):
        source = f"radar.json.{name}.{kind}"
        for index, item in enumerate(array_value(snapshot.get(kind, []), source)):
            position = f"{source}[{index}]"
            entry = object_value(item, position)
            if kind == "openapi":
                declared = openapi_boundaries(bundle, entry, position)
            else:
                declared = [kafka_boundary(bundle, entry, position)]
            for boundary in declared:
                key = boundary.contract.key
                if key in boundaries:
                    raise InputError(f"{position}: duplicate boundary {key}")
                boundaries[key] = boundary
    return boundaries


def compare(bundle: Bundle) -> Comparison:
    baseline = read_snapshot(bundle, "baseline")
    candidate = read_snapshot(bundle, "candidate")
    if not baseline and not candidate:
        raise InputError("both snapshots contain no supported contracts")
    changes = []
    for key, boundary in sorted(baseline.items()):
        if key not in candidate:
            changes.append(Change(key, "boundary_removed"))
            continue
        removed = set(boundary.fields).difference(candidate[key].fields)
        for field in sorted(removed):
            parents = (field[:index] for index, char in enumerate(field) if char == "/" and index)
            if not any(parent in removed for parent in parents):
                changes.append(Change(key, "field_removed", field))
    return Comparison(baseline, candidate, tuple(changes))


def removed_field_contains(field: str, failure_path: str) -> bool:
    expected = pointer_tokens(field)
    reported = pointer_tokens(failure_path)
    if len(expected) > len(reported):
        return False
    return all(
        pattern == actual if pattern != "*" else bool(ARRAY_INDEX.fullmatch(actual))
        for pattern, actual in zip(expected, reported, strict=False)
    )
