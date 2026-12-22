#!/usr/bin/env bash
# check.sh: the fast checks. Lint, types, web tests and every test outside
# tests/integration that does not need LEAN. Claude's Stop hook runs it (scripts/on-stop.sh).
# Not here: integration, LEAN and browser tests, dependency audit. `make verify` runs those.
#
# The tests run in groups side by side, because one after another they take five minutes.
# Eight groups suit this machine's eight cores; eleven were slower.
# Two groups are catch-alls (they ignore what other groups run), so a new test file is
# always picked up. If you name a file in a group, ignore it in that group's catch-all.
cd "$(dirname "$0")/.." || exit 1
export PATH="${NODE_BIN:-$HOME/.local/node/bin}:$PATH" NEXT_TELEMETRY_DISABLED=1
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 # one core per group

uv sync --locked --quiet || { echo "check: uv sync failed" >&2; exit 1; }
[ -d web/node_modules ] || { echo "check: web/node_modules is missing; run make setup" >&2; exit 1; }

logs="$(mktemp -d)" || exit 1
trap 'rm -rf "$logs"' EXIT
names=() pids=()
start() { # name command...
  local name="$1"
  shift
  "$@" >"$logs/$name" 2>&1 &
  names+=("$name") pids+=("$!")
}
tests() { # name pytest-arguments...
  local name="$1"
  shift
  start "$name" uv run --no-sync pytest -q -p no:cacheprovider -m "not lean" "$@"
}

G=tests/pipeline/gates P=tests/pipeline L=tests/live
start lint-and-types make -s lint typecheck
start web-tests pnpm --dir web -s test
tests gates-baseline-futures $G/test_baseline_futures.py
tests gates-overfitting $G/test_overfitting_gate.py $G/test_baseline.py
tests gates-rest $G --ignore=$G/test_baseline_futures.py \
  --ignore=$G/test_overfitting_gate.py --ignore=$G/test_baseline.py
tests harness-and-data $P/test_exit_harness.py $P/marketdata
tests pipeline-rest $P --ignore=$G --ignore=$P/test_exit_harness.py --ignore=$P/marketdata
tests live-runner $L/test_program.py $L/test_runner.py
tests live-reconcile $L/test_reconcile.py
tests rest tests --ignore=$P --ignore=tests/integration --ignore=$L/test_program.py \
  --ignore=$L/test_runner.py --ignore=$L/test_reconcile.py

failed=()
for i in "${!pids[@]}"; do
  wait "${pids[$i]}" || failed+=("${names[$i]}")
done
for log in "$logs"/*; do tail -n 1 "$log"; done | grep -oE '[0-9]+ passed' |
  awk '{ n += $1 } END { print "check: " n + 0 " Python tests passed" }'
[ "${#failed[@]}" -eq 0 ] && { echo "check: all passed"; exit 0; }
for name in "${failed[@]}"; do
  echo "=== $name"
  grep -E '^(FAILED|ERROR|E  )|error' "$logs/$name" | head -15
  tail -n 8 "$logs/$name"
done
echo "check: FAILED: ${failed[*]}"
exit 1
