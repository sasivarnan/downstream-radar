# Downstream Radar

See which services a contract change affects before you merge it. Downstream Radar is a Relate extension for HTTP APIs and Kafka events. It connects a changed field to the services seen in a trace and to the tests that show what breaks.

## Quick start

Use Python 3.10 or later and [Relate CLI 1.5.0](https://github.com/relatedb/relate/releases/tag/v1.5.0). Run this from a clone of the repo.

    python3 -m venv .venv
    . .venv/bin/activate
    python -m pip install '.[pytest]'
    python demo/review.py invoice --output build/invoice-review

The example removes `currency` from a Kafka event. **Ledger breaks**, **Notifications passes**, and **Audit is unknown** because its trace shows a consumer with no test. The replay uses a saved trace and runs the two sets of consumer tests locally. It needs no Kafka broker or credentials.

The command saves a Relate graph, a JSON report, and a Markdown summary. You can also inspect the [saved graph](demo/impact.rl) and [report](demo/report.json) in this repo.

## Use cases

- **Coding agents.** Give the agent the report and graph before it edits a shared API or event. Have it read the affected consumers and their tests, update the provider and consumers together, and rerun the check. An unknown result tells the agent where it needs a test before it can verify the change.
- **CI and pull requests.** Run the check on the base and proposed versions. Make the check required in your branch rules. A verified break blocks the merge. Strict mode also blocks changed contracts with missing, stale, or ambiguous evidence and changes outside the current check.
- **Pre-commit checks.** Use the same command locally to catch problems earlier. Put it after the step that builds the bundle and reruns tests for the staged changes. A local hook gives fast feedback, and a required CI check enforces the rule for the team.
- **API and platform reviews.** Use the trace path to find the caller, Kafka publisher, and consumers involved. Share the report so reviewers can see the field, test, and run that support a decision.

## Check your own change

Keep the virtual environment active so the Relate extension can use its Python dependencies.

    downstream-radar package build/extension
    relate extension check build/extension
    relate extension install downstream-radar --from build/extension

Prepare a bundle with your base and proposed contracts. Attach your consumer test results and, if available, an OpenTelemetry trace. Run the check.

    downstream-radar validate ./bundle
    downstream-radar check ./bundle --fail-on-unknown
    downstream-radar explain build/radar/impact.rl --report build/radar/report.json

`check` saves the graph and JSON report before it applies the gate. It exits **0** when the gate passes, **1** when it blocks, or **2** when an input or command fails. For automation, use `explain --format json`. For a PR job summary, use `explain --format markdown`. The [GitHub Actions example](examples/github-actions/radar-pr.yml) runs the invoice checks from the actual base and head Git refs.

To use [pre-commit](https://pre-commit.com/), add a local hook with `entry: downstream-radar check build/contract-review --fail-on-unknown`, `language: system`, and `pass_filenames: false`. Set the entry to your bundle-building script if the hook also needs to prepare the contracts and rerun tests.

| Result | Meaning |
| --- | --- |
| **Breaks** | A test passes on the base version and fails on the proposed version because the field is missing. |
| **Passes** | All current tests supplied for this consumer pass on both versions. |
| **Unknown** | The available evidence cannot verify this change. The report gives a reason, such as a missing test, stale evidence, a removed endpoint, or an unsupported type change. |

## Export test results with pytest

Mark a consumer test with its service and contract. Use `require_field` for fields the consumer needs. A regular test failure still appears in the report. A missing-field assertion also tells Radar which field caused the failure.

```python
import pytest
from downstream_radar.test_runs import require_field


@pytest.mark.radar(
    consumer="Ledger",
    boundary="kafka:demo/invoice.created#InvoiceCreated",
)
def test_ledger_reads_currency(invoice_event):
    require_field(invoice_event, "/currency")
```

Run the same tests against each build. Set `BASE_SHA`, `HEAD_SHA`, and `TEST_RUN_URL` to the real revision and run IDs. Keep your normal test setup responsible for selecting the build or endpoint.

    pytest -p downstream_radar.pytest_plugin tests/contracts \
      --radar-bundle ./bundle --radar-snapshot baseline --radar-revision "$BASE_SHA" \
      --radar-run-id "$TEST_RUN_URL" --radar-output build/baseline-tests.json

    pytest -p downstream_radar.pytest_plugin tests/contracts \
      --radar-bundle ./bundle --radar-snapshot candidate --radar-revision "$HEAD_SHA" \
      --radar-run-id "$TEST_RUN_URL" --radar-output build/candidate-tests.json

    downstream-radar evidence build/baseline-tests.json build/candidate-tests.json \
      --output ./bundle/test-results.json

A failing assertion still writes evidence. Set each snapshot's `revision` in `radar.json` to require matching test revisions. The graph stores both revisions, test run IDs, and schema fingerprints.

## Bundle format

A bundle is a folder with a version 1 `radar.json`. Use paths relative to the bundle.

| Field | What to put in it |
| --- | --- |
| `baseline`, `candidate` | `openapi` entries with `service` and `spec`, or Kafka `events` with `cluster`, `topic`, `event`, and `schema`. Set optional `revision` to pin test evidence to a commit or build ID. Use an empty array when a snapshot has no contracts. |
| `traces` | Optional OTLP exports in JSON or JSONL. Each trace resource needs `service.name`. |
| `trace_snapshot` | Defaults to `baseline`. Use `candidate` for traces captured from the proposed build. |
| `test_results` | Path to the merged pytest evidence. You can also supply the same JSON from another tool using `downstream-radar fingerprints ./bundle`. |
| `name` | Optional name for this comparison. |

HTTP traces use method, route, status, and caller span. Kafka traces use the topic and producer-to-consumer span links. Use `radar.kafka.cluster`, `radar.event.name`, or `radar.http.response.media_type` when a trace could match more than one contract. See the [invoice bundle](demo/invoices/radar.json) and [HTTP bundle](demo/http/radar.json).

## How it uses Relate

Relate stores each comparison in a **single local .rl file** so reviewers and agents can reuse the result after CI finishes. The saved example is `demo/impact.rl`. Cypher connects each field to its consumer, tests, and trace. The report includes Kafka-only paths when a producer span is present and labels partial paths when context is missing.

    downstream-radar explain demo/impact.rl --report demo/report.json --format json

Radar verifies removed fields in OpenAPI 3.1 JSON responses and Kafka JSON Schema events. It flags tracked type, required-field, and constraint changes as unknown. Complex schema shapes such as unions and external references can stop import with a clear error. Trace paths cover up to 12 hops. The graph stores trace metadata and test results, with no HTTP or Kafka message bodies.

## Development

    python -m pip install -e '.[dev]'
    ruff check .
    ruff format --check .
    mypy
    python -m unittest discover -s tests -v
    python -m build
    downstream-radar package build/extension --archive build/downstream-radar.tar.gz

See the [replay cases](demo/README.md) for expected results, comparison with a schema-only check, and live trace capture. OpenAI Codex assisted with implementation, tests, and docs.
