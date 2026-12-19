#!/usr/bin/env bash
# Start the local viewer: the results API (8000), the paper-trading API (8001) and the
# web pages (3000), all on 127.0.0.1 (decision 0066). `make ui` reads the owner's ledger;
# `make ui-sample` the sample database. Ctrl-C stops all three.
set -euo pipefail
which="${1:-owner}"
cd "$(dirname "$0")/.."
if [ "$which" = "owner" ]; then
  export ALGOVERIFY_VIEWER_DATABASE_URL=postgresql+psycopg://algoverify_app@127.0.0.1:54329/algoverify_owner
  export ALGOVERIFY_VIEWER_OUTPUTS_BUCKET=algoverify-owner-outputs
fi
for port in 3000 8000 8001; do
  # Ask which ports listen: a connect to a closed port can hang for minutes on WSL.
  if ss -ltnH "sport = :$port" | grep -q .; then
    echo "port $port is already in use: stop what is running there first" >&2
    exit 1
  fi
done
pids=()
stop() { kill "${pids[@]}" 2>/dev/null || true; wait 2>/dev/null || true; }
trap stop EXIT INT TERM
uv run python -m api.app & pids+=($!)
uv run python -m live.viewer & pids+=($!)
(cd web && pnpm build && pnpm start) & pids+=($!)
echo "AlgoVerify ($which): open http://127.0.0.1:3000 once the build finishes. Ctrl-C stops it."
wait -n "${pids[@]}"
