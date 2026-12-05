import json
import os
from pathlib import Path

import pytest

from demo.consumer_contracts import ledger_post_invoice, notifications_email_customer

BOUNDARY = "kafka:demo/invoice.created#InvoiceCreated"


@pytest.fixture(scope="session")
def event():
    bundle = Path(os.environ["RADAR_TEST_BUNDLE"])
    fixture = "before" if os.environ["RADAR_TEST_SNAPSHOT"] == "baseline" else "after"
    return json.loads((bundle / "payloads" / f"{fixture}.json").read_text(encoding="utf-8"))


@pytest.mark.radar(consumer="Ledger", boundary=BOUNDARY)
def test_ledger(event):
    ledger_post_invoice(event)


@pytest.mark.radar(consumer="Notifications", boundary=BOUNDARY)
def test_notifications(event):
    notifications_email_customer(event)
