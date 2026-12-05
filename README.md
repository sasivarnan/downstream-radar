# Downstream Radar

Downstream Radar is a Relate extension that checks the downstream impact of removing fields from HTTP responses and Kafka events. It links changes to observed consumers, compares their contract test results, and saves an inspectable graph for code review and CI.

## Install

Use Python 3.10+ and [Relate CLI 1.5.0](https://github.com/relatedb/relate/releases/tag/v1.5.0). Activate the Python environment before running Relate so its extension can use the same dependencies.

    python3 -m venv .venv
    . .venv/bin/activate
    python -m pip install .
    downstream-radar package build/extension
    relate extension check build/extension
    relate extension install downstream-radar --from build/extension

Pass `--archive PATH` to `downstream-radar package` to also build a reproducible Relate release tarball.

## Check a change

Prepare a bundle with the baseline and candidate contracts. Run your consumer tests against the corresponding builds or fixtures and add their results to the bundle. A saved OpenTelemetry export can supply observed HTTP and Kafka dependencies.

    downstream-radar fingerprints ./bundle
    downstream-radar validate ./bundle
    relate run downstream-radar ./bundle -d impact.rl --report json > radar-report.json
    downstream-radar gate radar-report.json

The extension saves the analysis in `impact.rl` before the gate evaluates the report. The gate returns **0** when policy passes, **1** when it blocks, and **2** when the report is invalid. Chain import and gate with `&&` in CI so a failed import stops the job. Use `--fail-on-unknown` to also block on incomplete or ambiguous evidence for changed contracts. Use `--report text` for a terminal summary with a starter query.

| Verdict | Evidence required |
| --- | --- |
| **Breaks** | A consumer test passes on the baseline and fails on the candidate because a removed field is missing. Both results match the submitted contract fingerprints. |
| **Passes** | All supplied, current tests for the consumer pass on both versions. The verdict applies to the submitted test coverage. |
| **Unknown** | There is no consumer evidence, test evidence is missing or stale, a failure is inconclusive, or the entire boundary was removed. |

## Bundle format

A bundle is a directory with a version 1 `radar.json`. All paths are relative to it.

| Manifest field | Format |
| --- | --- |
| `baseline`, `candidate` | Each declares `openapi`, `events`, or both. An OpenAPI entry has `service` and `spec`. A Kafka entry has `cluster`, `topic`, `event`, and `schema`. Use an explicit empty array for a snapshot with no contracts. |
| `traces` | Optional list of OTLP trace exports in JSON or JSONL. Each resource with spans supplies `service.name`. HTTP joins use the caller span and the server method, route template, and response status. Kafka joins use producer or message creation context and consumer processing spans. |
| `trace_snapshot` | Optional. Defaults to `baseline`. Set `candidate` when the traces were recorded against the candidate. |
| `test_results` | Optional path to a version 1 JSON object with a `results` array. |
| `name` | Optional comparison name stored in Relate. |

The trace importer accepts `radar.kafka.cluster` and `radar.event.name` when a topic maps to multiple event contracts. For an HTTP status with multiple JSON media types, use `radar.http.response.media_type` to identify which one was observed. The report surfaces ambiguous matches and missing caller spans for known HTTP responses.

Each consumer test result has an `id`, `consumer`, `boundary`, and `test` source reference. Its `baseline` and `candidate` entries each contain a `status` and a `schema_sha256` from `downstream-radar fingerprints`. Supported statuses are `passed`, `failed`, `error`, and `skipped`. A fingerprint may be `null` when the boundary is absent. A failed test can carry a structured `failures` array. For example, `{"code":"missing_required_field","path":"/currency"}` attributes the failure to that field. Use JSON Pointer for assertion paths.

Boundary keys identify the provider and response or the cluster, topic, and event. Examples include `http:Billing:POST /invoices:202:application/json` and `kafka:demo/invoice.created#InvoiceCreated`. The invoice example has a [complete bundle](demo/invoices/radar.json) and [consumer test results](demo/invoices/test-results.json).

## Inspect the graph

Use the report's comparison ID to query a particular run. Earlier comparisons remain available in the same store.

    comparison_id=$(python -c 'import json; print(json.load(open("radar-report.json"))["comparison_id"])')
    downstream-radar query verify | relate query -d impact.rl --read-only --param "comparison_id=\"$comparison_id\""
    downstream-radar query trace | relate query -d impact.rl --read-only --param "comparison_id=\"$comparison_id\""

The verification query shows the changed field and the test that reproduces it. The trace query returns the HTTP-to-Kafka path along with the span IDs and correlation type. Reimporting the same bundle preserves the comparison's identity. Relate applies an import as one transaction and indexes node IDs with uniqueness constraints.

## Supported contracts

Downstream Radar inventories declared fields in OpenAPI 3.1 JSON responses and Kafka JSON Schemas. It supports named properties, homogeneous arrays, local JSON Pointer references, and `allOf`. Paths use `*` for array items. External references, recursive schemas, tuple items, unions, and conditional shapes produce diagnostics. Type and constraint changes are outside the field removal check.

Trace import reads saved OTLP exports and assumes unique service names within the export. Reported HTTP-to-Kafka paths are bounded to 12 hops. The extension stores trace metadata and test evidence. It does not persist request or message bodies.

## Development

    python -m pip install -e '.[dev]'
    ruff check .
    ruff format --check .
    mypy
    python -m unittest discover -s tests -v
    python -m build

Put Relate on PATH to run the native integration suite. See the [invoice example](demo/README.md) for offline replay and optional live Kafka capture.

OpenAI Codex assisted with implementation, tests, and documentation.
