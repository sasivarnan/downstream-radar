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

## Run against the upstream source

Use the same tests against two source trees of PSF's httpbin. This path runs the actual `GET /get` implementation from each source tree. [Upstream revision](https://github.com/psf/httpbin/tree/f7b02ae1c6f760a26d08e0e080097e6c9b2cc923)

1. Check out the pinned upstream revision shown above. Copy this directory's `openapi.yaml` into the root of each source tree you want to compare.
2. In the candidate, remove `"args"` from the `get_dict` call in `view_get` in `httpbin/core.py`. Remove `args` from the candidate OpenAPI response as well. Keep the baseline untouched.
3. Prepare the bundle and run the check from the Downstream Radar checkout.

```sh
python -m demo.httpbin_pilot /path/to/base /path/to/candidate build/native-httpbin \
  --run-id local-httpbin-trial
downstream-radar check build/native-httpbin --fail-on-unknown
```

The removal breaks Query Inspector, while URL Monitor still passes. Restore the handler and OpenAPI field, prepare a fresh bundle, and rerun the check with the same database path to see the passing result and keep both comparisons.

### Use a shared store on GitHub

Copy the [workflow example](../../examples/github-actions/httpbin-shared-history.yml) into your httpbin fork's `.github/workflows` directory. Commit the supplied `openapi.yaml` at the fork root. Configure `DOWNSTREAM_RADAR_SHA` with the pinned Radar revision containing the action, `RADAR_HISTORY_URI` with the S3 object URI, `RADAR_AWS_REGION` with its region, and `RADAR_READER_ROLE` and `RADAR_WRITER_ROLE` with the IAM role ARNs.

Use the fork's AWS OIDC subject `repo:OWNER/REPO:pull_request` for the read-only role. Limit the write role to `repo:OWNER/REPO:ref:refs/heads/DEFAULT_BRANCH` and restrict both roles to the history object. An initialization job also needs permission to list the key's prefix so S3 can report when it is missing.

Run the workflow manually on the default branch with initialization enabled to create the first snapshot. A pull request from the same repository then reads that snapshot, runs both builds, and publishes the review report and summary. Set `RADAR_UPLOAD_GRAPH` to `true` if the workflow's artifact audience can access the full history graph. After the fix merges, run the workflow again from the default branch to publish the accepted snapshot. [Shared-history behavior](../../README.md#share-history-across-ci-runs)
