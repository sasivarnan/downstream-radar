"""Capture a real HTTP call and Kafka fan-out as a metadata-only OTLP JSON export."""

import argparse
import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request, urlopen

from confluent_kafka import Consumer, KafkaException, Producer
from confluent_kafka.admin import AdminClient, NewTopic
from consumer_contracts import CONSUMERS
from opentelemetry.context import Context
from opentelemetry.propagate import extract, inject
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import Link, SpanKind, get_current_span

TOPIC = "invoice.created"
PAYLOAD = {"invoiceId": "inv-demo", "currency": "USD"}
EVENT_ATTRIBUTES = {
    "messaging.system": "kafka",
    "messaging.destination.name": TOPIC,
    "radar.kafka.cluster": "demo",
    "radar.event.name": "InvoiceCreated",
}
CAPTURE_ATTRIBUTES = {
    *EVENT_ATTRIBUTES,
    "http.route",
    "http.request.method",
    "http.response.status_code",
    "messaging.consumer.group.name",
    "messaging.operation.type",
}


def tracer_for(name, exporter):
    provider = TracerProvider(resource=Resource.create({"service.name": name}))
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return provider.get_tracer("downstream-radar.demo")


def to_otlp(spans):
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
                if key in CAPTURE_ATTRIBUTES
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


def create_topic(bootstrap):
    client = AdminClient({"bootstrap.servers": bootstrap})
    try:
        client.create_topics(
            [NewTopic(TOPIC, num_partitions=1, replication_factor=1)], request_timeout=10
        )[TOPIC].result()
    except KafkaException as error:
        if error.args[0].name() != "TOPIC_ALREADY_EXISTS":
            raise


def capture(bootstrap):
    create_topic(bootstrap)
    exporter = InMemorySpanExporter()
    checkout = tracer_for("Checkout", exporter)
    billing = tracer_for("Billing", exporter)
    producer = Producer({"bootstrap.servers": bootstrap})
    run_key = uuid.uuid4().hex

    class BillingHandler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            headers = {key.lower(): value for key, value in self.headers.items()}
            with billing.start_as_current_span(
                "POST /invoices",
                context=extract(headers),
                kind=SpanKind.SERVER,
                attributes={"http.request.method": "POST", "http.route": "/invoices"},
            ) as request:
                self.rfile.read(int(self.headers.get("Content-Length", "0")))
                with billing.start_as_current_span(
                    "send invoice.created",
                    kind=SpanKind.PRODUCER,
                    attributes={**EVENT_ATTRIBUTES, "messaging.operation.type": "send"},
                ):
                    carrier = {}
                    inject(carrier)
                    errors = []
                    producer.produce(
                        TOPIC,
                        key=run_key,
                        value=json.dumps(PAYLOAD),
                        headers=carrier,
                        on_delivery=lambda error, _: errors.append(error) if error else None,
                    )
                    if producer.flush(timeout=10) or errors:
                        raise RuntimeError(f"Kafka publish failed: {errors}")
                request.set_attribute("http.response.status_code", 202)
                self.send_response(202)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"invoiceId":"inv-demo","status":"accepted"}')

    with ThreadingHTTPServer(("127.0.0.1", 0), BillingHandler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/invoices"
            with checkout.start_as_current_span(
                "POST", kind=SpanKind.CLIENT, attributes={"http.request.method": "POST"}
            ) as request:
                carrier = {"Content-Type": "application/json"}
                inject(carrier)
                with urlopen(Request(url, data=b"{}", headers=carrier), timeout=15) as response:
                    request.set_attribute("http.response.status_code", response.status)
                    response.read()
        finally:
            server.shutdown()
            thread.join()

    for service, handle in CONSUMERS.items():
        tracer = tracer_for(service, exporter)
        group = f"{service.lower()}-radar-{run_key[:8]}"
        consumer = Consumer(
            {
                "bootstrap.servers": bootstrap,
                "group.id": group,
                "auto.offset.reset": "earliest",
                "enable.auto.commit": False,
            }
        )
        try:
            consumer.subscribe([TOPIC])
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                message = consumer.poll(1)
                if message is None:
                    continue
                if message.error():
                    raise KafkaException(message.error())
                if message.key() != run_key.encode():
                    continue
                headers = {
                    key.lower(): value.decode() for key, value in message.headers() or [] if value
                }
                sent = get_current_span(extract(headers)).get_span_context()
                if not sent.is_valid:
                    raise RuntimeError("Kafka message arrived without valid trace context")
                with tracer.start_as_current_span(
                    "process invoice.created",
                    context=Context(),
                    kind=SpanKind.CONSUMER,
                    links=[Link(sent)],
                    attributes={
                        **EVENT_ATTRIBUTES,
                        "messaging.operation.type": "process",
                        "messaging.consumer.group.name": group,
                    },
                ):
                    handle(json.loads(message.value()))
                break
            else:
                raise RuntimeError(f"{service} did not receive the demo event")
        finally:
            consumer.close()
    return to_otlp(exporter.get_finished_spans())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bootstrap", default="127.0.0.1:19092")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = capture(args.bootstrap)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
