#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
mkdir -p -- "${1:-"$root/build"}"
out=$(cd -- "${1:-"$root/build"}" && mktemp -d "$PWD/currency-migration.XXXXXX")
cd "$root"

expect_blocked() {
  local status=0
  "$@" || status=$?
  if [[ "$status" -ne 1 ]]; then
    printf 'Expected a blocked check with exit 1, got %s\n' "$status" >&2
    return 1
  fi
}

db="$out/history.rl"
plan=demo/migration-plan.json
python -m demo.migration "$out/bundles"

printf '\nTrial removal\n'
expect_blocked downstream-radar check "$out/bundles/trial" --fail-on-unknown \
  --database "$db" --report "$out/trial.json"
downstream-radar explain "$db" --report "$out/trial.json" --format markdown > "$out/trial.md"
expect_blocked downstream-radar migration "$db" "$plan" --report "$out/trial.json" --enforce

printf '\nRemoval after updating Ledger and adding Audit coverage\n'
downstream-radar check "$out/bundles/migrated" --fail-on-unknown \
  --database "$db" --report "$out/migrated.json"
downstream-radar explain "$db" --report "$out/migrated.json" --format markdown > "$out/migrated.md"
downstream-radar migration "$db" "$plan" --report "$out/migrated.json" --enforce

printf '\nContract history\n'
downstream-radar history "$db" --workspace payments \
  --contract 'kafka:demo/invoice.created#InvoiceCreated' --field /currency | tee "$out/history.txt"
printf '\nSaved comparisons, explanations, and graph in %s\n' "$out"
