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
