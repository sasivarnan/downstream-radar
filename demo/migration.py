import argparse
import shutil
from inspect import getfile
from pathlib import Path

from demo.consumer_contracts import BOUNDARY, CONSUMERS, require, run_case
from downstream_radar.contracts import compare
from downstream_radar.documents import Bundle, write_json

FIXTURE = Path(__file__).resolve().parent / "invoices"


def ledger_reads_currency_code(payload):
    return require(payload, "/invoiceId"), require(payload, "/currencyCode")


def audit_records_invoice_id(payload):
    return require(payload, "/invoiceId")


def prepare_bundle(output: Path, migrated: bool) -> None:
    shutil.copytree(FIXTURE, output)
    bundle = Bundle(output)
    manifest = bundle.manifest
    manifest["name"] = "Invoice currency migration"
    manifest["baseline"]["revision"] = "invoice-dual-fields"
    manifest["candidate"]["revision"] = "invoice-replacement-ready" if migrated else "invoice-trial"
    if migrated:
        del manifest["traces"]
    manifest["catalog"] = {
        "workspace": "payments",
        "recorded_at": "2026-12-04T12:00:00Z" if migrated else "2026-12-04T11:00:00Z",
        "contracts": {BOUNDARY: {"owner": "@billing-team", "repository": "payments/billing"}},
        "services": {
            service: {
                "owner": f"@{service.lower()}-team",
                "repository": f"payments/{service.lower()}",
            }
            for service in ("Ledger", "Notifications", "Audit")
        },
    }
    write_json(output / "radar.json", manifest)
    for snapshot in ("before", "after"):
        filename = f"{snapshot}/event.json"
        schema = bundle.read(filename)
        schema["required"].append("currencyCode")
        schema["properties"]["currencyCode"] = {"type": "string"}
        write_json(output / filename, schema)
    bundle = Bundle(output)
    comparison = compare(bundle)
    checks = (
        {**CONSUMERS, "Ledger": ledger_reads_currency_code, "Audit": audit_records_invoice_id}
        if migrated
        else {"Ledger": CONSUMERS["Ledger"], "Notifications": CONSUMERS["Notifications"]}
    )
    evidence = []
    for consumer, check in checks.items():
        runs = {}
        for snapshot, filename in (("baseline", "before"), ("candidate", "after")):
            payload = {**bundle.read(f"payloads/{filename}.json"), "currencyCode": "USD"}
            contract = getattr(comparison, snapshot)[BOUNDARY]
            runs[snapshot] = {
                **run_case(check, payload, contract.fingerprint),
                "revision": bundle.manifest[snapshot]["revision"],
                "run_id": f"example-{bundle.manifest['candidate']['revision']}-{snapshot}",
            }
        evidence.append(
            {
                "id": check.__name__,
                "consumer": consumer,
                "boundary": BOUNDARY,
                "test": f"{Path(getfile(check)).relative_to(FIXTURE.parent.parent)}::{check.__name__}",
                **runs,
            }
        )
    write_json(output / manifest["test_results"], {"version": 1, "results": evidence})


def main() -> None:
    parser = argparse.ArgumentParser(description="Build two runnable invoice migration bundles.")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    prepare_bundle(args.output / "trial", migrated=False)
    prepare_bundle(args.output / "migrated", migrated=True)


if __name__ == "__main__":
    main()
