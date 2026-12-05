"""Replay the invoice payloads through the same functions used by the demo consumers."""

import argparse
import json
from pathlib import Path

from downstream_radar.contracts import KafkaEvent, compare
from downstream_radar.documents import Bundle, pointer_value

BOUNDARY = KafkaEvent("demo", "invoice.created", "InvoiceCreated").key


class MissingField(Exception):
    def __init__(self, path):
        super().__init__(path)
        self.path = path


def require(payload, path):
    try:
        return pointer_value(payload, path)
    except (KeyError, IndexError, TypeError, ValueError) as error:
        raise MissingField(path) from error


def ledger_post_invoice(payload):
    return require(payload, "/invoiceId"), require(payload, "/currency")


def notifications_email_customer(payload):
    return require(payload, "/invoiceId")


def audit_record_invoice(payload):
    return payload.get("invoiceId")


CONSUMERS = {
    "Ledger": ledger_post_invoice,
    "Notifications": notifications_email_customer,
    "Audit": audit_record_invoice,
}


def run_case(case, payload, fingerprint):
    try:
        case(payload)
    except MissingField as error:
        return {
            "status": "failed",
            "schema_sha256": fingerprint,
            "failures": [{"code": "missing_required_field", "path": error.path}],
        }
    return {"status": "passed", "schema_sha256": fingerprint}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument(
        "--restore", action="store_true", help="Test the baseline payload as the restored candidate"
    )
    args = parser.parse_args()
    bundle = Bundle(args.bundle)
    comparison = compare(bundle)
    before = bundle.read("payloads/before.json")
    after = bundle.read("payloads/before.json" if args.restore else "payloads/after.json")
    results = []
    for service, check in CONSUMERS.items():
        if service == "Audit":
            continue
        results.append(
            {
                "id": check.__name__,
                "consumer": service,
                "boundary": BOUNDARY,
                "test": f"demo/consumer_contracts.py::{check.__name__}",
                "baseline": run_case(check, before, comparison.baseline[BOUNDARY].fingerprint),
                "candidate": run_case(check, after, comparison.candidate[BOUNDARY].fingerprint),
            }
        )
    output = args.bundle / bundle.manifest["test_results"]
    output.write_text(
        json.dumps({"version": 1, "results": results}, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
