#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
out=${1:-"$root/build/demo"}
scenario=${2:-break}
case "$scenario" in
  break|restore) ;;
  *) printf '%s\n' 'Usage: scripts/demo.sh [OUTPUT_DIR] [break|restore]' >&2; exit 2 ;;
esac
relate_bin=${RELATE_BIN:-relate}
work=$(mktemp -d)
report_tmp=
trap 'rm -rf -- "$work"; if [[ -n "$report_tmp" ]]; then rm -f -- "$report_tmp"; fi' EXIT
mkdir -p -- "$out"
out=$(cd -- "$out" && pwd)
cp -R "$root/demo/invoices" "$work/bundle"

if [[ $scenario == restore ]]; then
  cp "$work/bundle/before/event.json" "$work/bundle/after/event.json"
  python3 "$root/demo/consumer_contracts.py" "$work/bundle" --restore
else
  python3 "$root/demo/consumer_contracts.py" "$work/bundle"
fi

export XDG_CONFIG_HOME="$work/config"
export XDG_DATA_HOME="$work/data"
export RELATE_TELEMETRY=off
cd "$root"
package=$(bash scripts/package.sh "$work/extension")
"$relate_bin" extension install downstream-radar --from "$package" > /dev/null
report_tmp=$(mktemp "$out/.report.XXXXXX")
"$relate_bin" run downstream-radar "$work/bundle" -d "$out/impact.rl" --report json > "$report_tmp"
mv -- "$report_tmp" "$out/report.json"
python3 -m downstream_radar gate --summary "$out/report.json"
printf 'Graph %s\nReport %s\n' "$out/impact.rl" "$out/report.json"
