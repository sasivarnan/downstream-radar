from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal

from .contracts import Boundary, HttpResponse, KafkaEvent
from .documents import Bundle, InputError, JsonObject, array_value, object_value, string_value

TRACE_ID = re.compile(r"[a-fA-F0-9]{32}")
SPAN_ID = re.compile(r"[a-fA-F0-9]{16}")
HTTP_STATUS = re.compile(r"[1-5][0-9]{2}")
SPAN_KINDS = {
    2: "http-server",
    3: "http-client",
    4: "producer",
    5: "consumer",
    "SPAN_KIND_SERVER": "http-server",
    "SPAN_KIND_CLIENT": "http-client",
    "SPAN_KIND_PRODUCER": "producer",
    "SPAN_KIND_CONSUMER": "consumer",
}


@dataclass(frozen=True)
class Span:
    key: str
    service: str
    kind: str
    parent: str | None
    links: tuple[str, ...]
    method: str
    route: str
    status: str
    media_type: str
    topic: str
    cluster: str
    event: str
    consumer_group: str
    outcome: str
    end_unix_nano: int = 0

    @property
    def operation(self) -> str:
        return self.topic or " ".join(filter(None, (self.method, self.route)))


@dataclass(frozen=True, order=True)
class Observation:
    boundary: str
    consumer: str
    span: str


@dataclass(frozen=True, order=True)
class TraceWarning:
    span: str
    reason: Literal["ambiguous_boundary", "missing_http_caller"]
    choices: tuple[str, ...]


def attributes(value: object, source: str) -> dict[str, str]:
    result = {}
    for entry in array_value(value, source):
        item = object_value(entry, source)
        key = string_value(item.get("key"), f"{source}.key")
        payload = object_value(item.get("value", {}), f"{source}.{key}")
        if isinstance(payload.get("stringValue"), str):
            result[key] = payload["stringValue"]
        elif type(payload.get("intValue")) in (int, str):
            result[key] = str(payload["intValue"])
    return result


def span_key(trace: object, span: object) -> str:
    if (
        isinstance(trace, str)
        and TRACE_ID.fullmatch(trace)
        and int(trace, 16)
        and isinstance(span, str)
        and SPAN_ID.fullmatch(span)
        and int(span, 16)
    ):
        return f"{trace.lower()}:{span.lower()}"
    raise InputError("traceId and spanId must be nonzero OTLP hex strings")


def parse_span(service: str, data: JsonObject) -> Span:
    trace_id = data.get("traceId")
    key = span_key(trace_id, data.get("spanId"))
    parent = span_key(trace_id, data["parentSpanId"]) if data.get("parentSpanId") else None
    links = set()
    for item in array_value(data.get("links", []), f"{key}.links"):
        link = object_value(item, f"{key}.link")
        links.add(span_key(link.get("traceId"), link.get("spanId")))
    attrs = attributes(data.get("attributes", []), f"{key}.attributes")
    method = attrs.get("http.request.method", attrs.get("http.method", "")).upper()
    kind = SPAN_KINDS.get(data.get("kind"), "internal")
    if attrs.get("messaging.system") == "kafka":
        operation = attrs.get("messaging.operation.type", attrs.get("messaging.operation"))
        if operation in {"send", "publish"} or (kind == "producer" and operation is None):
            kind = "kafka-send"
        elif operation in {"create", "process"}:
            kind = f"kafka-{operation}"
    if kind in {"http-client", "http-server"} and not method:
        kind = "internal"
    status = object_value(data.get("status", {}), f"{key}.status")
    end = data.get("endTimeUnixNano", 0)
    end_unix_nano = (
        int(end)
        if type(end) is int or (isinstance(end, str) and re.fullmatch(r"[0-9]{1,19}", end))
        else 0
    )
    return Span(
        key=key,
        service=service,
        kind=kind,
        parent=parent,
        links=tuple(sorted(links - {key})),
        method=method,
        route=attrs.get("http.route", ""),
        status=attrs.get("http.response.status_code", attrs.get("http.status_code", "")),
        media_type=attrs.get("radar.http.response.media_type", "").split(";", 1)[0].strip().lower(),
        topic=attrs.get("messaging.destination.name", ""),
        cluster=attrs.get("radar.kafka.cluster", ""),
        event=attrs.get("radar.event.name", ""),
        consumer_group=attrs.get(
            "messaging.consumer.group.name", attrs.get("messaging.kafka.consumer.group", "")
        ),
        outcome=str(status.get("code", "")),
        end_unix_nano=end_unix_nano if 0 < end_unix_nano < 2**63 else 0,
    )


def trace_spans(document: object, filename: str) -> Iterator[Span]:
    envelopes = document if isinstance(document, list) else [document]
    for index, item in enumerate(envelopes, 1):
        position = f"{filename} record {index}"
        envelope = object_value(item, position)
        for item in array_value(envelope.get("resourceSpans"), f"{position}.resourceSpans"):
            resource = object_value(item, position)
            info = object_value(resource.get("resource", {}), f"{position}.resource")
            service = attributes(info.get("attributes", []), position).get("service.name")
            for item in array_value(resource.get("scopeSpans", []), f"{position}.scopeSpans"):
                scope = object_value(item, position)
                for item in array_value(scope.get("spans", []), f"{position}.spans"):
                    try:
                        name = string_value(service, "resource service.name")
                        yield parse_span(name, object_value(item, position))
                    except (InputError, TypeError) as error:
                        raise InputError(f"{position}: {error}") from error


def read_traces(bundle: Bundle) -> dict[str, Span]:
    spans: dict[str, Span] = {}
    for item in array_value(bundle.manifest.get("traces", []), "radar.json.traces"):
        filename = string_value(item, "radar.json.traces entry")
        for span in trace_spans(bundle.read(filename), filename):
            if span.key in spans and spans[span.key] != span:
                raise InputError(f"{filename}: conflicting evidence for span {span.key}")
            spans[span.key] = span
    return spans


def http_response_matches(span: Span, responses: list[HttpResponse]) -> list[str]:
    declared = {status for response in responses for status in response.declared_statuses}
    declared.update(response.status for response in responses)
    statuses = (span.status, f"{span.status[0]}XX", "default")
    for status in statuses:
        if status in declared:
            return [
                contract.key
                for contract in responses
                if contract.status == status
                and (not span.media_type or span.media_type == contract.media_type)
            ]
    return []


def observe(
    boundaries: dict[str, Boundary], spans: dict[str, Span]
) -> tuple[tuple[Observation, ...], tuple[TraceWarning, ...]]:
    http: dict[tuple[str, str, str], list[HttpResponse]] = defaultdict(list)
    kafka: dict[str, list[KafkaEvent]] = defaultdict(list)
    for boundary in boundaries.values():
        contract = boundary.contract
        if isinstance(contract, HttpResponse):
            http[contract.service, contract.method, contract.route].append(contract)
        else:
            kafka[contract.topic].append(contract)

    observations = []
    warnings = []
    for span in spans.values():
        consumer = span.service
        if span.kind == "http-server" and HTTP_STATUS.fullmatch(span.status):
            candidates = http_response_matches(span, http[span.service, span.method, span.route])
            caller = spans.get(span.parent) if span.parent else None
            if not caller or caller.kind != "http-client":
                if candidates:
                    warnings.append(
                        TraceWarning(span.key, "missing_http_caller", tuple(sorted(candidates)))
                    )
                continue
            consumer = caller.service
        elif span.kind == "kafka-process" and span.topic:
            candidates = [
                contract.key
                for contract in kafka[span.topic]
                if (not span.cluster or span.cluster == contract.cluster)
                and (not span.event or span.event == contract.event)
            ]
        else:
            continue
        if len(candidates) == 1:
            observations.append(Observation(candidates[0], consumer, span.key))
        elif candidates:
            warnings.append(TraceWarning(span.key, "ambiguous_boundary", tuple(sorted(candidates))))
    return tuple(sorted(observations)), tuple(sorted(warnings))


def predecessors(span: Span, spans: dict[str, Span]) -> Iterator[tuple[str, str]]:
    if span.parent and span.parent in spans and span.parent != span.key:
        yield span.parent, "parent"
    if span.kind not in {"kafka-process", "kafka-send"}:
        return
    for link in span.links:
        upstream = spans.get(link)
        if (
            link != span.parent
            and upstream
            and upstream.kind in {"kafka-send", "kafka-create"}
            and (not upstream.topic or not span.topic or upstream.topic == span.topic)
            and (not upstream.cluster or not span.cluster or upstream.cluster == span.cluster)
            and (not upstream.event or not span.event or upstream.event == span.event)
        ):
            yield link, "link"
