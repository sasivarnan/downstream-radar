import json
import os
from threading import Thread
from urllib.request import Request, urlopen

import pytest
from httpbin import app
from opentelemetry.propagate import extract, inject
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind
from werkzeug.serving import make_server

from demo.trace_capture import to_otlp, tracer_for
from downstream_radar.documents import Bundle, write_json
from downstream_radar.test_runs import require_field

BOUNDARY = "http:httpbin:GET /get:200:application/json"
REQUEST_ATTRIBUTES = {"http.route": "/get", "http.request.method": "GET"}
STATUS = "http.response.status_code"


@pytest.fixture(scope="session")
def upstream():
    bundle = Bundle(os.environ["RADAR_TEST_BUNDLE"])
    snapshot = os.environ["RADAR_TEST_SNAPSHOT"]
    spec = bundle.read(bundle.manifest[snapshot]["openapi"][0]["spec"])
    response = spec["paths"]["/get"]["get"]["responses"]["200"]
    fields = response["content"]["application/json"]["schema"]["properties"]
    exporter = InMemorySpanExporter()
    service = tracer_for("httpbin", exporter)

    def apply_snapshot(response):
        payload = response.get_json()
        if response.status_code == 200 and payload.keys() - fields.keys():
            response.set_data(
                app.json.dumps({key: payload[key] for key in payload.keys() & fields.keys()})
            )
        return response

    if not os.environ.get("RADAR_TEST_HTTPBIN_NATIVE"):
        app.after_request(apply_snapshot)

    def traced_app(environ, start_response):
        headers = {"traceparent": environ.get("HTTP_TRACEPARENT", "")}
        with service.start_as_current_span(
            "GET /get",
            context=extract(headers),
            kind=SpanKind.SERVER,
            attributes=REQUEST_ATTRIBUTES,
        ) as span:

            def traced_response(status, headers, exc_info=None):
                span.set_attribute(STATUS, int(status.split()[0]))
                return start_response(status, headers, exc_info)

            return app(environ, traced_response)

    with make_server("127.0.0.1", 0, traced_app) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/get?probe=radar", exporter
        finally:
            server.shutdown()
            thread.join()
            write_json(
                bundle.root / f"{snapshot}.otlp.json",
                to_otlp(exporter.get_finished_spans(), {*REQUEST_ATTRIBUTES, STATUS}),
            )


def request_echo(upstream, consumer):
    url, exporter = upstream
    client = tracer_for(consumer, exporter)
    with client.start_as_current_span(
        "GET /get", kind=SpanKind.CLIENT, attributes=REQUEST_ATTRIBUTES
    ) as span:
        headers = {}
        inject(headers)
        with urlopen(Request(url, headers=headers), timeout=5) as response:
            span.set_attribute(STATUS, response.status)
            return json.load(response)


@pytest.mark.radar(consumer="Query Inspector", boundary=BOUNDARY)
def test_query_inspector_reads_echoed_args(upstream):
    payload = request_echo(upstream, "Query Inspector")
    require_field(payload, "/args/probe")
    assert payload["args"]["probe"] == "radar"


@pytest.mark.radar(consumer="URL Monitor", boundary=BOUNDARY)
def test_url_monitor_reads_echoed_url(upstream):
    payload = request_echo(upstream, "URL Monitor")
    require_field(payload, "/url")
    assert payload["url"].endswith("/get?probe=radar")
