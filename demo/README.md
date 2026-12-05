# Downstream Radar examples

Run these examples to check a Kafka event or HTTP response, review a pull request, or see if consumers are ready for a field removal. Each run saves a report and a Relate graph that you can inspect later.

## Replay a Kafka event change

Checkout calls Billing over HTTP. Billing publishes `invoice.created` to Kafka. Ledger, Notifications, and Audit receive the event in separate consumer groups.

The proposed version removes `currency`. Ledger's test fails because it reads that field. Notifications passes. Audit has no test against the proposed version, so its result is unknown.

```mermaid
flowchart TB
    checkout["Checkout"] -->|"POST /invoices"| billing["Billing"]
    billing -->|"Publishes"| event["Kafka topic invoice.created"]
    event --> ledger["Ledger<br/>BREAKS · requires currency"]
    event --> notifications["Notifications<br/>PASSES · reads invoiceId"]
    event --> audit["Audit<br/>UNKNOWN · no test for the proposed build"]
```

The release walkthrough shows the contract change, the trace, and the check before and after the fix. [Download the walkthrough](https://github.com/sasivarnan/downstream-radar/releases/download/v0.3.1/downstream-radar-demo.mp4)

Use Python 3.10 or later and put [Relate CLI 1.5.0](https://github.com/relatedb/relate/releases/tag/v1.5.0) on your `PATH`. Run these commands from the repository root. The example uses a saved trace and runs the tests locally, so you can run it without a Kafka broker or credentials.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install '.[pytest]'
python demo/review.py invoice --output build/invoice-review
```

Open `build/invoice-review/summary.md` to see each result with its trace path and test. The folder also contains `impact.rl`, `report.json`, and the test results for both builds.

## Inspect the saved graph

You can inspect the included graph without rerunning the example. Install the CLI, then run `explain` with the graph and the report. The report tells Radar which comparison to open. [Install the CLI](../README.md#build-from-source) · [Graph](impact.rl) · [JSON report](report.json)

```sh
downstream-radar explain demo/impact.rl --report demo/report.json
```

## Verify the gate

The first command exits `1` because the removal breaks Ledger. The replay restores the field. The last command exits `0` on the restored version.

```sh
downstream-radar gate build/invoice-review/report.json
bash demo/replay.sh build/restored restore
downstream-radar gate build/restored/report.json
```

## Review an HTTP response change

Run this command from the same environment as the Kafka example. The consumer tests send real requests to a local HTTP endpoint.

```sh
python demo/review.py http --output build/http-review
```

Both examples save test results, a Relate graph, and a Markdown summary. Add `--enforce` to have the command return the strict check's exit code after saving the results.

| Example | Schema change | Downstream Radar result |
| --- | --- | --- |
| Kafka removes `/currency` | One removed field | Ledger breaks, Notifications passes, Audit is unknown |
| HTTP removes `/status` | One removed field | Checkout breaks, Support passes |
| Kafka replay has no HTTP spans | Same removed field | The producer-to-consumer path is visible and marked partial |
| Kafka changes `/currency` from string to integer | Type change | Unknown because the type changed. The strict check blocks. |
| Kafka changes a type inside `additionalProperties` | Constraint change | Unknown because the constraint changed. The strict check blocks. |
| Tests refer to another build | Same removed field | Test results are stale. The strict check blocks. |
| Kafka restores `/currency` | No removed fields | No findings. The check passes. |

The project tests cover these cases. For the HTTP example, oasdiff 1.42.0 reports `response-required-property-removed` on the `202` response. Radar also shows that Checkout's test fails and Support's test passes. [oasdiff 1.42.0](https://github.com/oasdiff/oasdiff/releases/tag/v1.42.0)

```sh
oasdiff breaking demo/http/before.json demo/http/after.json --format json
```

## Check a pull request in GitHub Actions

The workflow runs httpbin locally and compares the response contract from two Git commits. Open the job summary to review the result, or download the graph, traces, and test results from the workflow artifacts. [httpbin CI example](httpbin/README.md)

## Track a field migration

[Build and install from source](../README.md#build-from-source), then run the walkthrough from the repository root.

```sh
bash demo/run-migration.sh
```

The script prints its output folder. Use the files there to follow the migration.

1. **Open `trial.md`.** Follow the trace to Ledger's failing `/currency` test. Notifications passes. Audit has no test for the proposed build. The contract check and the retirement check exit `1`.
2. **Open `migrated.md`.** Ledger now reads `currencyCode`, and Audit has a test. The checks exit `0`. The new comparison saves its own build revisions and test run IDs.
3. **Open `history.txt`.** Find both comparison IDs, owners, and trace timestamps. Both comparisons are in `history.rl`. Pass an ID to `explain --comparison-id` to open that comparison again.

## Capture a new trace

```sh
python -m pip install '.[capture]'
docker compose -f demo/compose.yaml up -d --wait
python demo/capture.py --bootstrap 127.0.0.1:19092 --output build/invoice-trace.otlp.json
docker compose -f demo/compose.yaml down
```

The capture script sends a local HTTP request, publishes a Kafka event with trace context, and waits for all three consumer groups. To use the new trace in a check, copy it into your bundle and set `traces` in `radar.json` to its path. The export contains span metadata, trace IDs, and links.
