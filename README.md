# Downstream Radar

Downstream Radar helps teams ship changes across microservices. It shows which services use an HTTP API or Kafka event, which consumer tests fail after a change, and which consumers are ready for a migration.

Radar is a Relate extension. It combines OpenAPI and Kafka schemas, OpenTelemetry traces, and consumer test results in a graph. You can follow a request or event to the affected service and see the test behind each result.

[Try the examples](demo/README.md) or [run a check on your own contracts](#check-your-own-change).

## Use cases

- **Coding agents.** Before editing a shared contract, look up the field, known consumers, and owners. Use the reports and test results to plan the edit. Rerun the check after changing the code.
- **CI and pull requests.** Compare the base and proposed builds. Make the CI job a required check to block merges with a verified break. Use `--fail-on-unknown` to also block changes when Radar lacks enough evidence.
- **Pre-commit checks.** Build the bundle and run the consumer tests for the staged changes. Run the same check locally for fast feedback before committing.
- **API and platform reviews.** Follow a trace to the HTTP caller or Kafka consumer. Share the report so reviewers can see the affected field and the test that explains the result.
- **Field migrations.** Track each consumer as it moves to a replacement field. Before removing the old field, check which consumers pass, which break, and which need a test or owner approval.

## Install

Use Python 3.10 or later. Install [Relate CLI 1.5.0](https://github.com/relatedb/relate/releases/tag/v1.5.0) and make sure `relate` is on your `PATH`.

### Build from source

Use a clone of this repository to run the examples, track contract history, check migrations, or use the reusable GitHub Action. Run these commands from the repository root.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
downstream-radar package build/extension
relate extension check build/extension
relate extension install downstream-radar --from build/extension
```

Keep the virtual environment active when using the extension. Run `relate extension list` to check the install. The build is tested on Linux with Relate 1.5.0 and Python 3.10 and 3.12.

### Install the v0.3.1 release

On Linux x86-64, install the published CLI and extension from the [v0.3.1 release](https://github.com/sasivarnan/downstream-radar/releases/tag/v0.3.1).

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install https://github.com/sasivarnan/downstream-radar/releases/download/v0.3.1/downstream_radar-0.3.1-py3-none-any.whl
relate extension install downstream-radar --github sasivarnan/downstream-radar@v0.3.1
```

## Try a contract check

From the repository root, run the invoice example. It includes both schemas, a saved trace, and test results.

```sh
downstream-radar check demo/invoices --fail-on-unknown \
  --database build/invoice-example/impact.rl --report build/invoice-example/report.json
```

The check exits `1` because Ledger's test fails when the proposed event removes `currency`. It still saves the graph and report. Use `explain` to see why Notifications passes and why Audit still needs a test against the proposed build.

```sh
downstream-radar explain build/invoice-example/impact.rl --report build/invoice-example/report.json
```

To rerun the tests, restore the field, or check an HTTP response, follow the [examples guide](demo/README.md).

## Check your own change

Put the current and proposed contracts in a [bundle](#bundle-format). Add consumer test results from both builds and an OpenTelemetry trace if you have one.

```sh
downstream-radar validate ./bundle
downstream-radar check ./bundle --fail-on-unknown
downstream-radar explain build/radar/impact.rl --report build/radar/report.json
```

`check` saves the graph and JSON report before it decides whether to block the change. It exits `0` if the check passes, `1` if it blocks the change, or `2` if the input or command fails. Use `explain --format json` in scripts and `explain --format markdown` for a pull request summary.

| Result | Meaning |
| --- | --- |
| **Breaks** | A consumer test passes on the current build and fails on the proposed build because the field is missing. |
| **Passes** | The supplied, current tests for this consumer pass on both builds. |
| **Unknown** | Radar cannot verify the change. The report gives a reason, such as a missing test, stale results, a removed endpoint, or a type change. |

### Run the reusable GitHub Action

Build the bundle in an earlier workflow step. The action installs a pinned version of Relate on Linux x86-64, runs the check, and writes a job summary. Replace `<commit-sha>` with a published commit that contains the action. If your workflow runs from a Downstream Radar checkout, use `./.github/actions/check`.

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

The action blocks verified breaks by default. Set `fail-on-unknown` to block unknown results as well. Make the job a required check to enforce the result at merge time. Set `database` to a local `.rl` path to add the result to an existing graph. [Action inputs and outputs](.github/actions/check/action.yml)

The [example workflow](examples/github-actions/radar-pr.yml) compares the invoice contract at the base and head commits. To use it in your own repository, replace the example steps with commands that build your bundle, run your tests, and call `downstream-radar check`.

For [pre-commit](https://pre-commit.com/), add a local hook with the fields below. If the hook also needs to prepare the bundle and run the tests, set `entry` to a script that does those steps before calling Radar.

```yaml
entry: downstream-radar check build/contract-review --fail-on-unknown
language: system
pass_filenames: false
```

## Export test results with pytest

Install the pytest extra with `python -m pip install '.[pytest]'`. Mark each test with the consumer service and the contract it uses. Use `require_field` for a field the consumer needs. A regular test failure appears in the report. A failed `require_field` assertion also identifies the missing field.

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

Run the same tests against each build. Set `BASE_SHA` and `HEAD_SHA` to the tested revisions. Set `TEST_RUN_URL` to the test run ID or URL. Use your normal test setup to choose the build or endpoint.

```sh
pytest -p downstream_radar.pytest_plugin tests/contracts \
  --radar-bundle ./bundle --radar-snapshot baseline --radar-revision "$BASE_SHA" \
  --radar-run-id "$TEST_RUN_URL" --radar-output build/baseline-tests.json

pytest -p downstream_radar.pytest_plugin tests/contracts \
  --radar-bundle ./bundle --radar-snapshot candidate --radar-revision "$HEAD_SHA" \
  --radar-run-id "$TEST_RUN_URL" --radar-output build/candidate-tests.json

downstream-radar evidence build/baseline-tests.json build/candidate-tests.json \
  --output ./bundle/test-results.json
```

Failed assertions still write test results. Set `revision` for both versions in `radar.json` to require matching test revisions. Radar saves the revisions, test run IDs, and schema fingerprints in the graph.

## Bundle format

A bundle is a folder with a version 1 `radar.json`. Use paths relative to that folder. For a first check, save this as `bundle/radar.json` and put both OpenAPI files next to it.

```json
{
  "version": 1,
  "baseline": {"openapi": [{"service": "Catalog", "spec": "base.yaml"}]},
  "candidate": {"openapi": [{"service": "Catalog", "spec": "proposed.yaml"}]}
}
```

The schema files tell Radar what changed. Add traces to see which services used the contract. Add results from both builds to check whether a change breaks those services.

| Field | What to put in it |
| --- | --- |
| `baseline`, `candidate` | The current and proposed contracts. For `openapi`, set `service` and `spec`. For Kafka `events`, set `cluster`, `topic`, `event`, and `schema`. Use an empty array when a version has no contracts. Set `revision` to require that tests match a commit or build ID. |
| `traces` | Optional OpenTelemetry Protocol (OTLP) exports in JSON or JSONL. Each trace resource needs `service.name`. |
| `trace_snapshot` | Set to `candidate` for traces from the proposed build. The default is `baseline`. |
| `test_results` | Path to the merged test results. To supply results from another tool, use `downstream-radar fingerprints ./bundle` to get the schema fingerprints for the evidence file. |
| `name` | Optional name for this comparison. |
| `catalog` | Optional workspace, timestamp, and owner information for contract history and migrations. |

Radar matches HTTP traces using the method, route, status, and caller span. It matches Kafka traces using the topic and links between producer and consumer spans. If a trace can match multiple contracts, use `radar.kafka.cluster`, `radar.event.name`, or `radar.http.response.media_type` to identify the contract. [Kafka bundle](demo/invoices/radar.json) · [HTTP bundle](demo/http/radar.json)

## Track a contract over time

Add `catalog` to `radar.json`. Use the same workspace and contract key in every repository that tracks the contract. Give each service a unique name within that workspace. Reuse the same `recorded_at` if you retry a comparison. You can give each service or contract owner a repository link.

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

Use the same `--database` path on each run to keep the history. Use identical contract versions when you want to record dependencies before making a change. In CI, restore the graph before the check and save it afterward. Run publishing jobs one at a time so one job cannot overwrite another job's history.

```sh
downstream-radar history build/radar/impact.rl --workspace payments \
  --contract 'kafka:demo/invoice.created#InvoiceCreated' --field /currency
```

History shows known consumers, owners, the latest trace timestamps, and test results with revisions and run IDs. The field filter selects comparisons that mention that field. A trace shows that a service used the contract. A consumer test can show that it needs a specific field. Use `--format json` for coding agents or other tools.

### Share history across CI runs

Use an S3 object to share the graph for bundles with a `catalog`. Radar downloads the graph, adds the comparison to a local copy, and saves that copy beside the report. By default, the check leaves the S3 object unchanged.

```sh
python -m pip install '.[s3]'
downstream-radar check ./bundle --history s3://company-radar/payments/history.rl --fail-on-unknown
```

For the GitHub Action, pass the same URI through `history`. Use `--publish-history` or set `publish-history: "true"` in a trusted job to upload the updated graph. The first trusted run can create a missing object using `--initialize-history` or `initialize-history: "true"`. Other runs require the object to exist.

Publishing fails if another job updated the graph after this job downloaded it. Rerun the job to start from the latest copy. When publishing is enabled, the graph also records comparisons that block a change.

Give pull request jobs read-only access to the history object. Grant write access to the trusted publishing job. Enable S3 Versioning if you need to restore older copies. Keep the bucket private and limit access to artifacts that contain service names, traces, and test results. [GitHub Actions setup](examples/github-actions/httpbin-shared-history.yml)

## Check a field migration

Use a [migration plan](demo/migration-plan.json) to name the contract, the old field, the replacement, and any expected consumers. Keep the replacement in both builds. Remove the old field from the proposed version and run a comparison. Use the saved report to check whether consumers can handle the removal.

```sh
downstream-radar migration build/radar/impact.rl ./migration-plan.json \
  --report build/radar/report.json --enforce
```

Radar checks the selected comparison and the consumers known at that point in history. A verified break blocks retirement. Passing tests need matching build revisions and run IDs. If a consumer lacks tests, its recorded owner can approve that comparison. Record `consumer`, `comparison_id`, `approved_by`, and `reason` in the plan. Use required reviews to protect the ownership and approval files. Approval only applies to the selected comparison and cannot clear a verified break.

A passing test shows that the tested behavior works without the old field. To verify that a consumer reads the replacement, add a test for that behavior. [Runnable migration example](demo/README.md#track-a-field-migration)

## How it uses Relate

Radar stores comparisons in a local Relate `.rl` file. It uses Cypher to connect changes with consumers, tests, and traces. Reviewers and coding agents can read the graph after CI finishes. Radar can show a Kafka-only path when the trace has a producer span. It labels a path as partial when it lacks earlier context.

```mermaid
flowchart LR
    schemas["Current and proposed schemas"] --> radar["Downstream Radar"]
    tests["Consumer test results"] --> radar
    traces["Optional OpenTelemetry traces"] --> radar
    radar --> rl_store["Relate graph (.rl)"]
    radar --> report["JSON report"]
    rl_store --> explain["Explain findings"]
    report --> explain
    report --> gate["CI gate"]
```

Radar verifies removed fields in OpenAPI 3.1 JSON responses and Kafka JSON Schema events. It reports tracked type, required-field, and constraint changes as unknown. This includes changes inside local references used by constraints such as `additionalProperties`. Unsupported schema shapes, such as unions and external references, can stop the import with an error. Trace paths cover up to 12 hops. The graph stores trace metadata and test results and omits HTTP and Kafka message bodies.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Relate reports `no installed action` | Run `relate extension list` in the same shell. If Radar is missing, install it from `build/extension`. |
| The extension cannot find a Python dependency | Activate the virtual environment and run `python -m pip install .`. Relate uses `python3` from `PATH`. |
| `explain` cannot find the comparison | Use the graph and report from the same run. |
| The report says the test evidence is stale | Rerun the tests against both builds. Check that the test revisions and schema fingerprints match the bundle. |

## Development

```sh
python -m pip install -e '.[dev]'
ruff check .
ruff format --check .
mypy
python -m unittest discover -s tests -v
python -m build
downstream-radar package build/extension --archive build/downstream-radar.tar.gz
```

OpenAI Codex assisted with implementation, tests, and docs.
