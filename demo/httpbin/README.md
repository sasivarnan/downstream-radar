# httpbin PR pilot

This pilot runs [Postman’s httpbin](https://github.com/postmanlabs/httpbin) 0.10.4 on a local port. Two test clients make real `GET /get?probe=radar` requests. Query Inspector reads the echoed query parameter at `/args/probe`. URL Monitor reads `/url`.

This repo supplies a small OpenAPI contract for the endpoint. The pilot reads the contract at each Git revision and uses a response filter to simulate removing a field from httpbin. Both tests stay the same. A local OpenTelemetry export records the client and server spans for each real request.

## Run the comparison

Use the [project setup](../../README.md#install), then install the pilot dependencies from the repo root.

```sh
python -m pip install '.[pytest]' -r demo/httpbin/requirements.txt
python demo/review.py httpbin --output build/httpbin-review --enforce \
  --baseline-ref HEAD --candidate-ref HEAD
```

Both snapshots match in this command, so the gate passes. To check a change, create a commit that removes `args` from both `required` and `properties` in `openapi.yaml`. Run the command again with the base commit as `--baseline-ref` and the new commit as `--candidate-ref`.

The breaking comparison exits `1`. Its Markdown summary shows Query Inspector's failed test and observed HTTP path, and shows URL Monitor passing. The output also includes `impact.rl`, the JSON report, both pytest exports, and both OTLP traces. Restoring `args` returns the gate to `0`.
