from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor


def tracer_for(name, exporter):
    provider = TracerProvider(resource=Resource.create({"service.name": name}))
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return provider.get_tracer("downstream-radar.demo")


def to_otlp(spans, capture_attributes):
    services = {}
    for span in spans:
        name = span.resource.attributes["service.name"]
        record = {
            "name": span.name,
            "kind": span.kind.value + 1,
            "traceId": f"{span.context.trace_id:032x}",
            "spanId": f"{span.context.span_id:016x}",
            "startTimeUnixNano": str(span.start_time),
            "endTimeUnixNano": str(span.end_time),
            "status": {"code": span.status.status_code.value},
            "attributes": [
                {
                    "key": key,
                    "value": {"intValue": str(value)}
                    if isinstance(value, int)
                    else {"stringValue": value},
                }
                for key, value in span.attributes.items()
                if key in capture_attributes
            ],
            "links": [
                {
                    "traceId": f"{link.context.trace_id:032x}",
                    "spanId": f"{link.context.span_id:016x}",
                }
                for link in span.links
            ],
        }
        if span.parent:
            record["parentSpanId"] = f"{span.parent.span_id:016x}"
        services.setdefault(name, []).append(record)
    return {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [{"key": "service.name", "value": {"stringValue": name}}]
                },
                "scopeSpans": [{"scope": {"name": "downstream-radar.demo"}, "spans": records}],
            }
            for name, records in services.items()
        ]
    }
