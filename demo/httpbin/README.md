# HTTP contract checks in GitHub Actions

This example uses httpbin 0.10.4 to show how CI finds which consumers break when an HTTP response loses a field. Two clients send `GET /get?probe=radar` to a local instance. Query Inspector reads the echoed query parameter at `/args/probe`. URL Monitor reads `/url`. [Postman's httpbin](https://github.com/postmanlabs/httpbin)

The test reads the OpenAPI file from each Git commit and filters the response to match that version. Both commits run the same consumer tests. OpenTelemetry records the client and server spans for each request. [OpenAPI contract](openapi.yaml)

## Review the workflow runs

GitHub Actions compares the base and proposed commits. The job summary has the result. The workflow artifacts contain the Relate graph, traces, and test results. [Workflow](../../.github/workflows/httpbin-pilot.yml) · [Pull request](https://github.com/sasivarnan/downstream-radar/pull/1)

- Removing `args` fails Query Inspector's test and blocks the check. URL Monitor still passes. [Blocked run](https://github.com/sasivarnan/downstream-radar/actions/runs/47470386456)
- Restoring `args` makes the check pass. [Passing run](https://github.com/sasivarnan/downstream-radar/actions/runs/47470493956)

## Run the comparison

Use a Git checkout. Install Downstream Radar, then run these commands from the repository root. [Project setup](../../README.md#install)

```sh
python -m pip install '.[pytest]' -r demo/httpbin/requirements.txt
python demo/review.py httpbin --output build/httpbin-review --enforce \
  --baseline-ref HEAD --candidate-ref HEAD
```

Both sides use `HEAD`, so the check passes. To try a breaking change, commit a version of `demo/httpbin/openapi.yaml` with `args` removed from both `required` and `properties`. Rerun the command. Pass the original commit as `--baseline-ref` and the new commit as `--candidate-ref`.

The breaking comparison exits `1`. Open `build/httpbin-review/summary.md` to see Query Inspector's failed test and HTTP trace path. The report also shows that URL Monitor passed. The folder contains `impact.rl`, the JSON report, and test results and traces for both builds. Restore `args` and rerun the check to get exit code `0`.

## Run against the upstream source

You can also point the tests at two copies of upstream httpbin. This runs the actual handler from each copy. [Pinned upstream revision](https://github.com/psf/httpbin/tree/f7b02ae1c6f760a26d08e0e080097e6c9b2cc923)

1. Check out the pinned revision twice, once for the current build and once for the proposed build. Copy this example's `openapi.yaml` into the root of each checkout.
2. In the proposed checkout, remove `"args"` from the `get_dict` call in `view_get` in `httpbin/core.py`. Remove `args` from that checkout's OpenAPI response too.
3. From the Downstream Radar checkout, use the two httpbin trees to build a bundle and run the check.

```sh
python -m demo.httpbin_pilot /path/to/base /path/to/candidate build/native-httpbin \
  --run-id local-httpbin-trial
downstream-radar check build/native-httpbin --fail-on-unknown
```

Query Inspector fails and URL Monitor passes. To see the passing result, restore the handler and OpenAPI field, build a new bundle, and run the check again. Use the same database path to keep both comparisons.

## Share history across GitHub Actions runs

Copy the [example workflow](../../examples/github-actions/httpbin-shared-history.yml) to `.github/workflows` in your httpbin fork. Commit this example's `openapi.yaml` at the fork's root. Set these repository variables.

| Variable | Value |
| --- | --- |
| `DOWNSTREAM_RADAR_SHA` | The Radar commit that contains the reusable action |
| `RADAR_HISTORY_URI` | The S3 URI for the shared graph |
| `RADAR_AWS_REGION` | The AWS region for the S3 bucket |
| `RADAR_READER_ROLE`, `RADAR_WRITER_ROLE` | The IAM role ARNs for reading and publishing the graph |

Allow the AWS OIDC subject `repo:OWNER/REPO:pull_request` to use the reader role. Allow only `repo:OWNER/REPO:ref:refs/heads/DEFAULT_BRANCH` to use the writer role. Limit both roles to the history object. The initialization job also needs permission to list the object's prefix so S3 can report when the object is missing.

Run the workflow manually on the default branch with initialization enabled. This creates the first shared graph. A pull request from the same repository can then read that graph, run both builds, and publish the review report and summary. Set `RADAR_UPLOAD_GRAPH` to `true` only if the people who can download the artifacts may see the full graph. After merging a fix, run the workflow again from the default branch to publish the new graph. [Shared-history behavior](../../README.md#share-history-across-ci-runs)
