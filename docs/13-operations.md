# Operations: commands, data and environment

What is installed on the owner's machine and how to run it. Not state: that is `PROGRESS.md`.
The `Makefile` is the source for every command and its options; each target has a comment.

## Commands beyond CLAUDE.md's list

| Command | What it does |
|---|---|
| `make db` | Postgres (127.0.0.1:54329, trust) and MinIO (127.0.0.1:59000) for tests and the viewer |
| `make owner-db` | Creates and migrates the owner's ledger database `algoverify_owner` and its results bucket; never resets them |
| `make ui-sample` | The whole viewer on the sample database (`make ui` shows the owner's) |
| `make api`, `make api-owner`, `make web` | The parts of the viewer: API on 127.0.0.1:8000, pages on 127.0.0.1:3000 |
| `make api-schema`, `make live-schema` | Regenerate the OpenAPI files and the web types, after any change to an API model |
| `make live-viewer` | The paper-trading screens' server on 127.0.0.1:8001 (0058) |
| `make nq-trial`, `make trend-trial` | The owner's gated trials (0060, 0076). They print the plan; `CONFIRM=1` records and runs. Hours; `WORKERS=` runs extra runs side by side (0064) |
| `make paper MARKET=MNQ`, `make kill` | IBKR paper trading and the kill switch (0052, 0071) |
| `make reconcile ID=`, `make monitor TRIAL=` | Reconcile a deployment (0055); compare with the expected range (0056) |
| `make paper-exit TRIAL=`, `make rule-sheet TRIAL=`, `make handover TRIAL= CONFIG=` | The A4 exit check (0061), rule sheet (0062) and hand-over program (0063) |
| `make backup`, `make backup-check DIR=` | A dated copy of the owner's ledger and results, proved by restoring it (0059) |
| `make publish-thresholds VERSION=`, `make engine-change CHANGE=` | Permanent ledger events (0044, 0054) |
| `make snapshot-nq`, `snapshot-mnq`, `snapshot-futures ROOT=`, `snapshot-indices CBOE=`, `snapshot-spx` | Development snapshots from purchased files (0027, 0070, 0074, 0073, 0077) |
| `make cboe-download` | Cboe's free daily volatility indices (0073) |
| `make put-check` | PUT computed from the SPX snapshot, compared with Cboe's (0077) |
| `make sample-futures`, `sample-nq-trial`, `sample-nq-research`, `sample-nq-sweep` | Synthetic samples in their own database, `algoverify_sample` |
| `make exit-harness` | The A2 exit test, in `algoverify_harness`; hours (0042) |

## Data on the owner's machine (never in the repo)

Everything is under `~/algoverify-data/`.

- `databento/GLBX.MDP3/<root>.FUT/`: raw futures, each with `SHA256SUMS`, `REQUEST.txt` and
  `condition.json`. NQ, June 2010 to November 2026, bought 1 Dec 2026 for about $27 (plus up to
  $1.55 from fetching 2010 three times: check the Databento billing page). BTC, ETH, 6E and 6J, to
  19 Dec 2026, bought 20 Dec 2026 for $74.70 (0074).
- `databento/OPRA.PILLAR/`: SPX and SPXW options, $33.83. `cboe/put-inputs-20261222/`: Cboe's and
  the Treasury's free inputs (0077).
- `snapshots/`: development data, ending before each root's holdout: `nq-databento-20231201`,
  `mnq-from-nq-20231201`, both also with `-indices` (0073); `<root>-databento-20241201`,
  `mbt-from-btc-20241201`, `met-from-eth-20241201`; `spx-databento-20241129`.
- `holdout/`: the holdout store. **Only gate 09 reads it** (0045). It holds the full NQ copy
  `nq-databento-20261130` (6.83 million bars, 78 contracts) and the BTC, ETH, 6E and 6J copies; gate
  09 derives the micros from them (0074).
- `progress/`: a running trial's progress file (0068). `backups/`: from `make backup`.
- Databento key: `~/.config/algoverify/databento.env` (mode 600). Claude's shell does not load
  `~/.bashrc`; source that file explicitly. Databento answers HTTP 206 for complete downloads.
  Quote every purchase with the free `metadata.get_cost` and ask the owner first.

## Environment

- WSL2 with Docker Desktop. Python 3.12 through `uv`. Node 24 and pnpm in `~/.local/node/bin`,
  which the Makefile puts on `PATH`.
- Integration tests create a fresh database per session.
- The LEAN image is about 42 GB, so tests marked `lean` run on this machine only, never in CI.
- LEAN's bundled sample data is AlgoSeek-licensed: never read it. Ours is mounted over it.
- The market-data package is `pipeline/marketdata`, not `data`: `.gitignore` excludes `data/`.
