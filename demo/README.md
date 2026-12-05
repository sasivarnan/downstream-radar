# Invoice example

A Checkout HTTP request reaches Billing, which publishes `invoice.created` to Kafka. Ledger, Notifications, and Audit observe the event under separate consumer groups. The candidate removes `currency`. Ledger's test breaks, Notifications' test passes, and Audit stays unknown because it has no candidate test.

After installing Downstream Radar and Relate, run this from the project root.

    bash scripts/demo.sh build/example
    downstream-radar gate build/example/report.json
    bash scripts/demo.sh build/restored restore
    downstream-radar gate build/restored/report.json

The first gate exits 1. The restored candidate exits 0. The checked-in `demo/impact.rl` and `demo/report.json` contain the breaking example. Both replay commands use the checked-in OTLP trace and rerun the consumer tests locally.

## Capture the trace again

    python -m pip install '.[capture]'
    docker compose -f demo/compose.yaml up -d --wait
    python demo/capture.py --bootstrap 127.0.0.1:19092 --output build/invoice-trace.otlp.json
    docker compose -f demo/compose.yaml down

The capture program sends a local HTTP request, publishes a Kafka event with trace context, and waits for all three consumer groups. Copy the exported trace to a bundle to replay fresh evidence. The export contains span metadata, trace IDs, and links.

## Review real test runs

Install the optional pytest support with `python -m pip install '.[pytest]'`.

    python demo/review.py invoice --output build/invoice-review
    python demo/review.py http --output build/http-review

The HTTP example sends a real request to a local endpoint in each test run. Both examples save the test run JSON, the Relate graph, and a Markdown summary. Adding `--enforce` returns the strict gate status after saving the evidence.

| Reproducible case | Schema-only result | Downstream Radar result |
| --- | --- | --- |
| Kafka removes `/currency` | One removed field | Ledger breaks, Notifications passes, Audit is unknown |
| HTTP removes `/status` | One removed field | Checkout breaks, Support passes |
| Kafka replay with its HTTP spans absent | Same removed field | Producer-to-consumer paths remain visible and are labeled partial |
| Kafka changes `/currency` from string to integer | Type change | Unknown with `type changed`; strict gate blocks |
| Tests refer to another build | Same removed field | Stale evidence; strict gate blocks |
| Kafka restores `/currency` | No removed fields | No finding; gate passes |

The schema-only column compares contract definitions. The assertions for these cases run in the project tests.

For the HTTP case, oasdiff 1.42.0 reports `response-required-property-removed` on the `202` response. Radar shows that Checkout's test fails and Support's test passes. [oasdiff 1.42.0](https://github.com/oasdiff/oasdiff/releases/tag/v1.42.0)

    oasdiff breaking demo/http/before.json demo/http/after.json --format json
    python demo/review.py http --output build/http-review

## Two-minute walkthrough

| Time | Show |
| --- | --- |
| 0:00–0:15 | Open the schema diff and show the removed `currency` field. |
| 0:15–0:35 | Run the invoice review and show the three outcomes. |
| 0:35–1:05 | Open Ledger's evidence. Follow the HTTP call through Kafka to the consumer and point to the failed test. Show that Audit still needs evidence. |
| 1:05–1:25 | Run `bash scripts/demo.sh build/restored restore` and show the passing gate. |
| 1:25–1:45 | Show the quickstart and the saved single-file Relate graph. |
