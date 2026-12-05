import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from urllib.request import Request, urlopen

import pytest

from downstream_radar.test_runs import require_field

BOUNDARY = "http:Billing:POST /invoices:202:application/json"


@pytest.fixture(scope="session")
def response():
    bundle = Path(os.environ["RADAR_TEST_BUNDLE"])
    fixture = "before" if os.environ["RADAR_TEST_SNAPSHOT"] == "baseline" else "after"
    payload = (bundle / "payloads" / f"{fixture}.json").read_bytes()

    class BillingHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.send_response(202)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with HTTPServer(("127.0.0.1", 0), BillingHandler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/invoices"
            with urlopen(Request(url, data=b"{}"), timeout=5) as result:
                assert result.status == 202
                yield json.load(result)
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.radar(consumer="Checkout", boundary=BOUNDARY)
def test_checkout_status(response):
    require_field(response, "/status")


@pytest.mark.radar(consumer="Support", boundary=BOUNDARY)
def test_support_invoice_id(response):
    require_field(response, "/invoiceId")
