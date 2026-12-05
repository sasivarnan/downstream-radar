# HTTP contract checks in GitHub Actions

This example runs httpbin 0.10.4 on a local port. Two test clients make `GET /get?probe=radar` requests. Query Inspector reads the echoed query parameter at `/args/probe`. URL Monitor reads `/url`. [Postman’s httpbin](https://github.com/postmanlabs/httpbin)

The test setup reads the OpenAPI contract at each Git revision and uses a response filter to simulate removing a field from httpbin. The same tests run against both revisions. A local OpenTelemetry export records the client and server spans for each request. [OpenAPI contract](openapi.yaml)

## Review the workflow runs

The workflow checks the base and head commits, publishes the report in the job summary, and saves the graph, traces, and test results as artifacts. [Workflow](../../.github/workflows/httpbin-pilot.yml) · [Pull request](https://github.com/sasivarnan/downstream-radar/pull/1)

- Removing `args` blocks the gate. Query Inspector fails on `/args/probe` and URL Monitor passes. [Blocked run](https://github.com/sasivarnan/downstream-radar/actions/runs/47470386456)
- Restoring `args` clears the gate. [Restored run](https://github.com/sasivarnan/downstream-radar/actions/runs/47470493956)

## Run the comparison

Use a Git checkout and install Downstream Radar, then install the example dependencies from the repo root. [Project setup](../../README.md#install)

```sh
python -m pip install '.[pytest]' -r demo/httpbin/requirements.txt
python demo/review.py httpbin --output build/httpbin-review --enforce \
  --baseline-ref HEAD --candidate-ref HEAD
```

Both snapshots match in this command, so the gate passes. To check a change, create a commit that removes `args` from both `required` and `properties` in `openapi.yaml`. Run the command again with the base commit as `--baseline-ref` and the new commit as `--candidate-ref`.

The breaking comparison exits `1`. Its Markdown summary shows Query Inspector's failed test and observed HTTP path, and shows URL Monitor passing. The output also includes `impact.rl`, the JSON report, both pytest exports, and both OTLP traces. Restoring `args` returns the gate to `0`.
