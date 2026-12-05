#!/usr/bin/env bash
set -euo pipefail

case "${RADAR_FAIL_ON_UNKNOWN:-false}" in
  true) gate_flags=(--fail-on-unknown) ;;
  false) gate_flags=() ;;
  *) echo "fail-on-unknown must be true or false" >&2; exit 2 ;;
esac
package_extra=
if [[ -n "${RADAR_HISTORY:-}" ]]; then
  gate_flags+=(--history "$RADAR_HISTORY")
  package_extra='[s3]'
fi
case "${RADAR_PUBLISH_HISTORY:-false}" in
  true) gate_flags+=(--publish-history) ;;
  false) ;;
  *) echo "publish-history must be true or false" >&2; exit 2 ;;
esac
case "${RADAR_INITIALIZE_HISTORY:-false}" in
  true) gate_flags+=(--initialize-history) ;;
  false) ;;
  *) echo "initialize-history must be true or false" >&2; exit 2 ;;
esac
if [[ -z "${RADAR_BUNDLE:-}" || ! -f "$RADAR_BUNDLE/radar.json" ]]; then
  echo "bundle must point to a directory containing radar.json" >&2
  exit 2
fi
if [[ "$(uname -s):$(uname -m)" != Linux:x86_64 ]]; then
  echo "Downstream Radar's GitHub Action requires a Linux x86-64 runner" >&2
  exit 2
fi

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd)
runtime=$(mktemp -d "$RUNNER_TEMP/radar-runtime.XXXXXX")
trap 'rm -rf -- "$runtime"' EXIT
artifacts=$(mktemp -d "$RUNNER_TEMP/radar-artifacts.XXXXXX")
database=${RADAR_DATABASE:-"$artifacts/impact.rl"}
if [[ "$database" == *$'\n'* || "$database" == *$'\r'* || "$database" != *.rl ]]; then
  echo "database must be a single-line path ending in .rl" >&2
  exit 2
fi
database=$(realpath -m -- "$database")

curl -fsSL --retry 2 --max-time 60 -o "$runtime/relate" \
  https://github.com/relatedb/relate/releases/download/v1.5.0/relate-linux-amd64
(
  cd "$runtime"
  printf '%s  %s\n' fc4eec69a6bd1d6ece7a08fb058171d932aeee0ab4c53b6b8be194263a59dd1c relate |
    sha256sum --check
)
chmod +x "$runtime/relate"
python -m venv "$runtime/python"
export PATH="$runtime/python/bin:$PATH"
export RELATE_BIN="$runtime/relate" RELATE_TELEMETRY=off
export XDG_CONFIG_HOME="$runtime/config" XDG_DATA_HOME="$runtime/data"
python -m pip install --disable-pip-version-check "$root$package_extra"
downstream-radar package "$runtime/extension"
"$RELATE_BIN" extension install downstream-radar --from "$runtime/extension"

status=0
downstream-radar check "$RADAR_BUNDLE" "${gate_flags[@]}" \
  --database "$database" --report "$artifacts/report.json" || status=$?
if [[ "$status" -gt 1 ]]; then
  exit "$status"
fi
downstream-radar explain "$database" --report "$artifacts/report.json" --format markdown \
  > "$artifacts/summary.md"
gate=passed
if [[ "$status" -eq 1 ]]; then
  gate=blocked
fi
printf 'report=%s\ndatabase=%s\nsummary=%s\ngate=%s\n' \
  "$artifacts/report.json" "$database" "$artifacts/summary.md" "$gate" >> "$GITHUB_OUTPUT"
cat "$artifacts/summary.md" >> "$GITHUB_STEP_SUMMARY"
