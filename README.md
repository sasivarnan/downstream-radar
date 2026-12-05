# Downstream Radar

Plan, review, and roll out changes to HTTP APIs and Kafka events. Downstream Radar is a Relate extension that connects contract changes to downstream services, owners, traces, and consumer tests. Use it to catch breaking changes in CI and check whether a field is ready to retire.

Follow the setup below to check your own contracts, or start with the [runnable examples](demo/README.md).

## Use cases

- **Coding agents.** Look up the contract, field, and known consumers before editing. Use the owner and test evidence to plan changes across services, then rerun the check. An unknown result shows where more evidence is needed.
- **CI and pull requests.** Run the check on the base and proposed versions. Make the check required in your branch rules. A verified break blocks the merge. Strict mode also blocks changed contracts with missing, stale, or ambiguous evidence and changes outside the current check.
- **Pre-commit checks.** Use the same command locally to catch problems earlier. Put it after the step that builds the bundle and reruns tests for the staged changes. A local hook gives fast feedback, and a required CI check enforces the rule for the team.
- **API and platform reviews.** Use the trace path to find the caller, Kafka publisher, and consumers involved. Share the report so reviewers can see the field, test, and run that support a decision.
- **Migrations.** Track consumers through a field replacement. Check the removal against both builds and see which consumers are ready, which are blocked, and which still need coverage or owner approval.

## Install

Use Python 3.10 or later and [Relate CLI 1.5.0](https://github.com/relatedb/relate/releases/tag/v1.5.0) on PATH. On Linux x86-64, install the Python CLI and the pinned Relate extension from the [v0.3.1 release](https://github.com/sasivarnan/downstream-radar/releases/tag/v0.3.1).

    python3 -m venv .venv
    . .venv/bin/activate
    python -m pip install https://github.com/sasivarnan/downstream-radar/releases/download/v0.3.1/downstream_radar-0.3.1-py3-none-any.whl
    relate extension install downstream-radar --github sasivarnan/downstream-radar@v0.3.1

To build from source, run these commands from the repository root.

    python3 -m venv .venv
    . .venv/bin/activate
    python -m pip install .
    downstream-radar package build/extension
    relate extension check build/extension
    relate extension install downstream-radar --from build/extension

Keep the virtual environment active when you run the extension.

The build is tested on Linux with Relate 1.5.0 and Python 3.10 and 3.12. Run `relate extension list` to confirm the install.

Use the source install for contract history, migration tracking, and the reusable action in this checkout.

## Try a contract check

From a checkout of this repository, run the invoice example with its included schemas, trace, and test results.

```sh
downstream-radar check demo/invoices --fail-on-unknown \
  --database build/invoice-example/impact.rl --report build/invoice-example/report.json
```

The check exits `1` because Ledger's test fails when `currency` is removed. It still saves the report and graph. Read the report to see why Notifications passes and why Audit needs a candidate test.

```sh
downstream-radar explain build/invoice-example/impact.rl --report build/invoice-example/report.json
```

To rerun the tests, restore the field, or review an HTTP API change, see the [examples guide](demo/README.md).

## Check your own change

Prepare a bundle with your base and proposed contracts. Attach your consumer test results and, if available, an OpenTelemetry trace. Run the check.

    downstream-radar validate ./bundle
    downstream-radar check ./bundle --fail-on-unknown
    downstream-radar explain build/radar/impact.rl --report build/radar/report.json

`check` saves the graph and JSON report before it applies the gate. It exits **0** when the gate passes, **1** when it blocks, or **2** when an input or command fails. For automation, use `explain --format json`. For a PR job summary, use `explain --format markdown`.

The example workflow compares the invoice contract at the base and head Git revisions. To use it in your repo, replace the invoice paths and review command with the steps that build your bundle, run your tests, and call `downstream-radar check`. [GitHub Actions example](examples/github-actions/radar-pr.yml)

### Run the reusable GitHub Action

Prepare your bundle in an earlier step. The action installs a pinned Relate CLI on Linux x86-64, runs the check, and publishes the findings in the job summary. Replace `<commit-sha>` with a published commit that contains the action. From a Downstream Radar checkout, use `./.github/actions/check`.

```yaml
- id: radar
  uses: sasivarnan/downstream-radar/.github/actions/check@<commit-sha>
  with:
    bundle: build/contract-bundle
    fail-on-unknown: "true"
- uses: actions/upload-artifact@v7
  if: always() && steps.radar.outputs.report != ''
  with:
    name: contract-review
    path: |
      ${{ steps.radar.outputs.report }}
      ${{ steps.radar.outputs.database }}
      ${{ steps.radar.outputs.summary }}
```

The action blocks verified breaks by default. Set `fail-on-unknown` to also block gaps in evidence. Make the job a required check to enforce the result at merge time. You can optionally give the action a local `.rl` path through `database` to add to an existing store. [Action inputs and outputs](.github/actions/check/action.yml)

To use [pre-commit](https://pre-commit.com/), add a local hook with `entry: downstream-radar check build/contract-review --fail-on-unknown`, `language: system`, and `pass_filenames: false`. Set the entry to your bundle-building script if the hook also needs to prepare the contracts and rerun tests.

| Result | Meaning |
| --- | --- |
| **Breaks** | A test passes on the base version and fails on the proposed version because the field is missing. |
| **Passes** | All current tests supplied for this consumer pass on both versions. |
| **Unknown** | The available evidence cannot verify this change. The report gives a reason, such as a missing test, stale evidence, a removed endpoint, or an unsupported type change. |

## Export test results with pytest

Install the pytest extra with `python -m pip install '.[pytest]'`. Mark a consumer test with its service and contract. Use `require_field` for fields the consumer needs. A regular test failure still appears in the report. A missing-field assertion also tells Radar which field caused the failure.

```python
import pytest
from downstream_radar.test_runs import require_field


@pytest.mark.radar(
    consumer="Storefront",
    boundary="http:Catalog:GET /products/{id}:200:application/json",
)
def test_storefront_reads_price(product_response):
    require_field(product_response, "/price")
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

For a first check, save this as `bundle/radar.json` and put the two OpenAPI files at the paths shown.

```json
{
  "version": 1,
  "baseline": {"openapi": [{"service": "Catalog", "spec": "base.yaml"}]},
  "candidate": {"openapi": [{"service": "Catalog", "spec": "proposed.yaml"}]}
}
```

This detects changes in the supported schema fields. Add traces to see observed consumers and test results to verify which consumers break.

| Field | What to put in it |
| --- | --- |
| `baseline`, `candidate` | `openapi` entries with `service` and `spec`, or Kafka `events` with `cluster`, `topic`, `event`, and `schema`. Set optional `revision` to pin test evidence to a commit or build ID. Use an empty array when a snapshot has no contracts. |
| `traces` | Optional OTLP exports in JSON or JSONL. Each trace resource needs `service.name`. |
| `trace_snapshot` | Defaults to `baseline`. Use `candidate` for traces captured from the proposed build. |
| `test_results` | Path to the merged pytest evidence. You can also supply the same JSON from another tool using `downstream-radar fingerprints ./bundle`. |
| `name` | Optional name for this comparison. |
| `catalog` | Optional workspace, record timestamp, and contract or service owners for history and migration tracking. |

HTTP traces use method, route, status, and caller span. Kafka traces use the topic and producer-to-consumer span links. Use `radar.kafka.cluster`, `radar.event.name`, or `radar.http.response.media_type` when a trace could match more than one contract. See the [invoice bundle](demo/invoices/radar.json) and [HTTP bundle](demo/http/radar.json).

## Track a contract over time

Add a `catalog` object to `radar.json`. Use the same workspace and contract key across repositories and keep service names unique within the workspace. Set `recorded_at` once per comparison so retries of the same bundle use the same identity. Contract and service owner entries can include a repository.

```json
{
  "workspace": "payments",
  "recorded_at": "2026-12-04T12:00:00Z",
  "contracts": {
    "kafka:demo/invoice.created#InvoiceCreated": {
      "owner": "@billing-team",
      "repository": "payments/billing"
    }
  },
  "services": {
    "Ledger": {"owner": "@ledger-team", "repository": "payments/ledger"}
  }
}
```

Run each check with the same `--database` path to keep its history. A comparison can use identical baseline and candidate schemas to record dependencies before there is a proposed change. For CI, restore the previous store before the check and save the resulting store afterward. Serialize jobs that publish the shared copy so one run cannot replace another run's history.

```sh
downstream-radar history build/radar/impact.rl --workspace payments \
  --contract 'kafka:demo/invoice.created#InvoiceCreated' --field /currency
```

History shows known consumers, owners, the latest observed trace timestamps, and test results with their revisions and run IDs. The field filter selects comparisons that contain that field. Consumer observations are at contract level. Use `--format json` to pass this data to a coding agent or another tool.

### Share history across CI runs

Use an S3 object as the shared store for bundles with a `catalog`. A check downloads the graph, adds the comparison in a local copy, and keeps that copy alongside the review report. A read-only check leaves the shared object alone.

```sh
python -m pip install '.[s3]'
downstream-radar check ./bundle --history s3://company-radar/payments/history.rl --fail-on-unknown
```

The GitHub Action takes the same URI through `history`. In a trusted publishing job, add `--publish-history` or set the action's `publish-history` to `"true"`. Use `--initialize-history` or `initialize-history: "true"` for the first trusted run only. A missing object otherwise fails the check. Publishing uses the version observed during download. If a newer graph has been published, the stale job fails. Rerun it to start from the latest graph. The check also records blocked comparisons when publishing is enabled.

Give PR jobs read-only access to the exact history object and grant write access to the trusted publishing job. Use S3 Versioning if your team needs to recover an older graph. Keep the bucket private and limit artifact access to the people who can see the underlying service names, traces, and test evidence. [GitHub Actions setup](examples/github-actions/httpbin-shared-history.yml)

## Check a field migration

Use a [migration plan](demo/migration-plan.json) to name the contract, the field to retire, its replacement, and any expected consumers. Run a trial comparison with the old field removed and the replacement available in both builds. Save the resulting report and check its readiness.

```sh
downstream-radar migration build/radar/impact.rl ./migration-plan.json \
  --report build/radar/report.json --enforce
```

The command uses the selected comparison and consumers known by that point in history. A verified break blocks retirement. Passing tests need matching build revisions and run IDs. A consumer with missing tests can receive an approval recorded in the plan with `consumer`, `comparison_id`, `approved_by`, and `reason`. The recorded owner must match `approved_by`. Protect ownership and approval files with your repository's required review rules. Approval applies only to that comparison and cannot clear a verified break.

Readiness describes the evidence for this proposed removal. Passing tests can show that a consumer works without the old field. To verify that a consumer reads the replacement, assert that behavior in its test. [Runnable migration example](demo/README.md#track-a-field-migration)

## How it uses Relate

Relate stores each comparison in a **single local .rl file** so reviewers and agents can reuse the result after CI finishes. Cypher connects each field to its consumer, tests, and trace. The report includes Kafka-only paths when a producer span is present and labels partial paths when context is missing.

```mermaid
flowchart LR
    schemas["Base and proposed schemas"] --> radar["Downstream Radar"]
    tests["Consumer test results"] --> radar
    traces["Optional OpenTelemetry trace"] --> radar
    radar --> rl_store["Relate graph (.rl)"]
    radar --> report["JSON report"]
    rl_store --> explain["Explain findings"]
    report --> explain
    report --> gate["CI gate"]
```

    downstream-radar explain build/radar/impact.rl --report build/radar/report.json --format json

Radar verifies removed fields in OpenAPI 3.1 JSON responses and Kafka JSON Schema events. It flags tracked type, required-field, and constraint changes as unknown. This includes changes reached through local references in constraints such as `additionalProperties`. Complex schema shapes such as unions and external references can stop import with a clear error. Trace paths cover up to 12 hops. The graph stores trace metadata and test results, with no HTTP or Kafka message bodies.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Relate reports `no installed action` | Check `relate extension list` in the same shell. Reinstall from `build/extension` if Downstream Radar is missing. |
| The extension reports a missing Python dependency | Activate the virtual environment and run `python -m pip install .`. Relate uses `python3` from PATH. |
| `explain` reports that the comparison was not found | Pass the graph and report from the same run. |
| The result is unknown because test evidence is stale | Rerun the tests against both builds. Check that the revisions and schema fingerprints in the test results match the bundle. |

## Development

    python -m pip install -e '.[dev]'
    ruff check .
    ruff format --check .
    mypy
    python -m unittest discover -s tests -v
    python -m build
    downstream-radar package build/extension --archive build/downstream-radar.tar.gz

OpenAI Codex assisted with implementation, tests, and docs.
