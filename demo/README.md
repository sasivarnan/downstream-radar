# Downstream Radar examples

Use these examples to review Kafka and HTTP changes, track a field migration, or run a check in GitHub Actions. Each review saves a Relate graph you can inspect after the check finishes.

## Replay a Kafka event change

A Checkout HTTP request reaches Billing, which publishes `invoice.created` to Kafka. Ledger, Notifications, and Audit observe the event under separate consumer groups. The candidate removes `currency`. Ledger's test breaks, Notifications' test passes, and Audit stays unknown because it has no candidate test.

```mermaid
flowchart TB
    checkout["Checkout"] -->|"POST /invoices"| billing["Billing"]
    billing -->|"Publishes"| event["Kafka topic invoice.created"]
    event --> ledger["Ledger<br/>BREAKS · requires currency"]
    event --> notifications["Notifications<br/>PASSES · reads invoiceId"]
    event --> audit["Audit<br/>UNKNOWN · no candidate test"]
```

See the contract diff, the trace through Relate, and the gate before and after the fix. [Download the walkthrough](https://github.com/sasivarnan/downstream-radar/releases/download/v0.3.1/downstream-radar-demo.mp4)

Use Python 3.10 or later and [Relate CLI 1.5.0](https://github.com/relatedb/relate/releases/tag/v1.5.0) on PATH. Run these commands from the repository root. The replay uses a saved trace and runs the consumer tests locally. It needs no Kafka broker or credentials.

    python3 -m venv .venv
    . .venv/bin/activate
    python -m pip install '.[pytest]'
    python demo/review.py invoice --output build/invoice-review

Open `build/invoice-review/summary.md` to see each outcome beside its trace path and test evidence. The same folder contains `impact.rl`, `report.json`, and the baseline and candidate test results.

## Inspect the saved graph

The repo includes a [single-file Relate graph](impact.rl) and its [JSON report](report.json). The graph holds the evidence, and the report selects the comparison to display.

    downstream-radar explain demo/impact.rl --report demo/report.json

## Verify the gate

The gate exits `1` for the breaking change. Restore the field and it exits `0`.

    downstream-radar gate build/invoice-review/report.json
    bash demo/replay.sh build/restored restore
    downstream-radar gate build/restored/report.json

## Review an HTTP response change

    python demo/review.py http --output build/http-review

The HTTP example sends a real request to a local endpoint in each test run. Both examples save the test run JSON, the Relate graph, and a Markdown summary. Adding `--enforce` returns the strict gate status after saving the evidence.

| Reproducible case | Schema-only result | Downstream Radar result |
| --- | --- | --- |
| Kafka removes `/currency` | One removed field | Ledger breaks, Notifications passes, Audit is unknown |
| HTTP removes `/status` | One removed field | Checkout breaks, Support passes |
| Kafka replay with its HTTP spans absent | Same removed field | Producer-to-consumer paths remain visible and are labeled partial |
| Kafka changes `/currency` from string to integer | Type change | Unknown with `type changed`; strict gate blocks |
| Kafka changes a type referenced from `additionalProperties` | Constraint change | Unknown with `additionalProperties changed`; strict gate blocks |
| Tests refer to another build | Same removed field | Stale evidence; strict gate blocks |
| Kafka restores `/currency` | No removed fields | No finding; gate passes |

The schema-only column compares contract definitions. The assertions for these cases run in the project tests.

For the HTTP case, oasdiff 1.42.0 reports `response-required-property-removed` on the `202` response. Radar shows that Checkout's test fails and Support's test passes. [oasdiff 1.42.0](https://github.com/oasdiff/oasdiff/releases/tag/v1.42.0)

    oasdiff breaking demo/http/before.json demo/http/after.json --format json
    python demo/review.py http --output build/http-review

## Check a pull request in GitHub Actions

The workflow starts httpbin locally and checks two Git revisions of its response contract. It saves the graph, HTTP traces, and consumer test results as GitHub Actions artifacts. [httpbin CI example](httpbin/README.md)

## Track a field migration

Install Downstream Radar and the Relate extension from this checkout. Run the complete walkthrough from the repository root.

```sh
bash demo/run-migration.sh
```

1. **Open `trial.md` to follow the break.** Billing publishes `invoice.created` after Checkout calls the HTTP API. Follow the Kafka span to Ledger's failing `/currency` test. Notifications passes and Audit is unknown. Both the check and the retirement gate exit `1`.
2. **Open `migrated.md` to see the fix.** Ledger reads the replacement `currencyCode` and Audit has a test. Both gates exit `0`. The second comparison keeps its own test revisions and run IDs.
3. **Open `history.txt` to see both revisions.** The same `history.rl` file retains the earlier trace timestamps, owners, and current test results. Use the recorded comparison IDs to open either decision again.

The script prints its output folder and leaves the inputs, reports, and graph there for inspection.

## Capture the trace again

    python -m pip install '.[capture]'
    docker compose -f demo/compose.yaml up -d --wait
    python demo/capture.py --bootstrap 127.0.0.1:19092 --output build/invoice-trace.otlp.json
    docker compose -f demo/compose.yaml down

The capture program sends a local HTTP request, publishes a Kafka event with trace context, and waits for all three consumer groups. To compare using the new trace, copy it into your bundle and update `traces` in `radar.json` to point to it. The export contains span metadata, trace IDs, and links.
