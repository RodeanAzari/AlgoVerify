# Progress

Handover notes for future sessions. Keep under 150 lines. Update at the end of every session.
Rules and detail live in `CLAUDE.md` and `docs/`; this file holds only state and next steps.

Last updated: 2026-12-04 (session 7).

## Where we are

**Track A, phase A2: pipeline, research mode, viewer** (`docs/12-owner-first.md`). A0 and A1 exit
tests met on 1 Dec; the owner confirmed the move to A2. Track B (customer product,
`docs/08-roadmap.md`) is paused: workspace isolation/RLS already built stays, not extended.
Decisions 0001-0019 stand (0020). Owner's first market is NQ; history bought from Databento (0023).

A2 exit test: random-entry and deliberately overfit strategies are rejected every time,
including ones found by the optimiser.

## Built, by area (decision records in docs/decisions/)

- Ledger: canonical JSON and hash chain (0001), append-only Postgres table with RLS (0003),
  anchors in a MinIO object-lock bucket (0005). Not built: erasable-content design (needs the
  lawyer, docs/06), the 5-minute anchor job (waits for a job queue).
- Spec: `pipeline/spec/schema.py` (0002). Stock or futures (one root, stated roll rule, slippage
  ticks, commission per contract; docs/04). JSON only.
- Runs: `pipeline/runs.py` `run_trial` records before running (0008); `market=futures` reads a
  futures snapshot, CME mount, one equity close per CME session (0018 addendum, 0026).
- Gates: runner and thresholds (0009); owner's marks in `thresholds/2.json` (0010, still
  `2-draft`: publishing with a `threshold_change` event is not built). Gate results recorded with
  each run (0012). Gate 02 random entries (0019, stocks only), gate 05 PBO with a grid of
  robustness runs (0016, 0017), gate 06 deflated Sharpe with trial history (0014, 0015).
  Futures: gate builder `pipeline/gates/futures.py` (`futures_gates(spec, parameters)`,
  holds `roll_rule`); gate 02 on futures (0028: same time of day, held contract, net $ P&L);
  gate 00 on futures (0029: sessions with a new position >= 200, full years >= 5,
  look-ahead truncation reruns `run_trial(lookahead=True)`, match >= 1). Gate thresholds may
  list `checks` (0029); draft version 2 amended with gate 00's two checks. Gate 03 on futures
  (0030: trial's fills repriced at 2x/3x costs and one traded bar late; fixed contracts only).
  Gate 04 (0031: neighbours 10% of range either way, LEAN runs `run_trial(neighbours=)`).
  A1 strategy declares `range_minutes` (30, 10..60).
  Statistics: annualisation 252 periods, zero risk-free (0013).
- Stock data: snapshot format (0006), synthetic generator (0004), LEAN converter (0007),
  reference simulator `engine/reference.py`, session closes (0018).
- Futures data: snapshot format with every contract (0022), synthetic SYN_NQ generator, roll rules
  `rolls.py` (0024), LEAN converter `engine/lean_futures.py` (0025: trade bars + stated slippage,
  empty quote/OI files), Databento adapter `pipeline/marketdata/databento.py` (0027).
- A1 strategy: NQ opening-range breakout `engine/algorithms/nq_opening_range` with independent
  reference `engine/futures_reference.py` (0026). Matches LEAN fill for fill on synthetic and real NQ.

## Commands beyond CLAUDE.md's list

- `make sample-futures` (A0), `make sample-nq-trial` (A1 exit; its own DB `algoverify_sample`;
  since 0029 runs gates 00 and 02 with look-ahead reruns, diagnostic mode),
  `make snapshot-nq` (real NQ snapshot from the purchased files),
  `make sample-nq-research` (a research run and its rerun on synthetic data, sample DB),
  `make sample-nq-sweep` (a five-cell counted sweep on synthetic data, sample DB),
  `make api` (the viewer's read-only API on 127.0.0.1:8000, sample DB), `make web` (the pages on
  127.0.0.1:3000; needs `make api`), `make e2e`, `make api-schema` (after any API model change).

## Data on this machine (never in the repo)

- Raw Databento NQ: `~/algoverify-data/databento/GLBX.MDP3/NQ.FUT/` with `SHA256SUMS`,
  `REQUEST.txt`, `condition.json`. Bought 1 Dec, June 2010 to Nov 2026, ~$27 (+ up to $1.55 from
  re-fetching 2010 three times; check the Databento billing page).
- Snapshot: `~/algoverify-data/snapshots/nq-databento-20261130` (6.83M bars, 78 contracts).
- Databento key: `~/.config/algoverify/databento.env` (mode 600). Claude's shell does not load
  `~/.bashrc`; source that file explicitly. Databento returns HTTP 206 for complete downloads.
  Every purchase is quoted to the owner first (free `metadata.get_cost`).

## A2 plan (proposed 1 Dec; build in this order)

1. DONE 1 Dec (0028): gate builder for futures trials, gate 02 on futures; wired into
   `make sample-nq-trial`.
2. DONE 2 Dec (0029): gate 00 (mark is 200 per 0010, not 300). Planted look-ahead fixture
   `engine/algorithms/nq_opening_range_peek` is caught in LEAN.
3. DONE 2 Dec (0030): gate 03, by repricing (owner), not robustness runs.
4. DONE 2 Dec (0031): gate 04 neighbours. Price noise and session shift deferred (owner).
5. DONE 2 Dec (0032, 0033): gates 05 and 06 on futures; grid integer rule fixed (owner); PBO
   purged with an embargo; walk-forward reported; permutation test on 100 permuted markets in
   LEAN, reported. A full sample trial is ~155 LEAN runs (~1 h 45 min).
6. DONE 2 Dec (0034): gate 07 year share (loss fails at 1; part years count), eight named
   crisis periods (config `crises/1.json`), volatility terciles. Related markets and
   neighbouring timeframes deferred (owner).
7. DONE 3 Dec (0035): gate 08 drawdown range (i.i.d. session P&L, 10,000 paths), ruin at
   half the cash, sizing to a 20% p95 drawdown budget, square-root capacity; settings in
   `risk_config/1.json`.
8. DONE 3 Dec (0036): research mode. `run_exploration` (futures, no gates, `exploration_run`
   before it runs), holdout windows config (NQ from 2023-12-01, owner), data cut at the last
   session before it, rerun dedupe (same strategy, code, parameters, snapshot, cut: keeps the
   trial number), research trials in gate 06's N and V, required Sharpe for the next gated
   trial (`pipeline/research.py`). Gated runs always count (owner). Notebooks deferred (owner).
9. DONE 3 Dec (0037): counted optimiser. `plan_sweep` shows trials added and gate 06's bar
   before/after; `run_sweep` records the sweep and every cell before any runs; every cell a new
   trial (owner); surface with neighbour means (diagonals), best never suggested (owner);
   `choose_setting` records the pick. Heatmap page and sweep resume wait for step 10/later.
10. Local results viewer from `design/` (audit report, strategies list, ledger, research charts).
   Owner, 4 Dec: Next.js (`web/`) and FastAPI (`api/`); sample database for now. In three parts:
   - 10a DONE 4 Dec (0038): `run_closes` (closing payloads, checkable against the ledger) and
     `pipeline/outputs.py` (fills and equity in MinIO under their hash); samples keep results in
     `algoverify-sample-outputs`. Runs closed before 0008 have neither.
   Owner, 4 Dec: read-only first; runs, sweeps and picks stay on the command line until a
   job queue and worker exist (the pages' action buttons wait for them).
   - 10b DONE 4 Dec (0039): read-only FastAPI on 127.0.0.1 (`make api`): strategies, ledger, runs
     (equity, drawdown, trades), sweeps, chain. No telemetry. Per-trade price chart waits.
   - 10c DONE 4 Dec (0040): Next.js pages in `web/` (`make web`, `make e2e`): strategies, ledger,
     report, research, optimiser heatmap; checked at 1440 and 390 px with axe. Sweep bars before
     and after now annualised in the API.
11. Exit harness: random-entry and overfit strategies (incl. optimiser-picked) rejected on every seed.
   Owner, 4 Dec: synthetic data (>= 5 full years, so gate 00 passes and rejection is on edge)
   for every seed, then one confirmation on real NQ development data; 10 random-entry seeds;
   overfit = best of 300 random parameter sets (each a counted research trial); harness trials
   in their own database `algoverify_harness`, never the owner's ledger. Standard mode; a
   rejection counts only if gate 00 passed and an edge gate (02 to 08) failed. Parts:
   - 11a DONE 4 Dec: owner ledger `algoverify_owner` + bucket (`make owner-db`, `make api-owner`).
   - Measured 4 Dec, 6 y synthetic: snapshot 10 s, LEAN write 20 s, backtest 42 s; a gated
     trial made all ~155 extra runs up front (~2.4 h), harness ~34 h. Owner: lazy runs first.
   - Lazy DONE 4 Dec (0041): extra runs made when their gate is reached; standard runs that
     stop at 02 skip them. A failed extra run is now that gate's error, not a trial error.
   - 11b random entry; 11c overfit; 11d optimiser-picked; 11e real NQ check.
Open: gate 01 (second independent build) for hand-written strategies; ask the owner when reached.
Threshold publishing (`threshold_change`) is needed before the first real verdict.

## Known limits

- exchange_calendars applies today's CME hours to all years: 0.4% of real NQ bars excluded and
  recorded (0027). LEAN conversion writes the whole root (~90 s per run); restrict to the window
  when gate re-runs make it matter.
- Gate 02 does not support scaling in or out (gate errors). Futures fills that land after the
  order minute (no trade in that contract) must be reported; not yet surfaced in results.
- Look-ahead reruns cost two more LEAN runs and conversions per trial; a full-sample statistic
  that barely moves when data is cut can slip past them (0029 "Limits").
- `exchange_calendars` emits ~800 pandas 4 deprecation warnings per test run from its own code.

## Environment notes

- Python 3.12 via `uv`; run tools as `uv run ...`. WSL2 with Docker Desktop.
- `make db` starts Postgres (127.0.0.1:54329, trust) and MinIO (127.0.0.1:59000) for tests;
  integration tests create a fresh database per session. The LEAN image is ~42 GB; tests marked
  `lean` run locally only.
- The LEAN image's sample data is AlgoSeek-licensed: never read; ours is mounted over it.
- Package is `pipeline/marketdata`, not `data` (`.gitignore` excludes every `data/` folder).
- Before replacing `docs/` from Windows, merge, don't overwrite (22 Nov incident).
- pytest after 0041: 920 passed, none skipped (LEAN incl., 18 min). `make verify` on 4 Dec: 912 pytest passed, none skipped (LEAN included, 16 min); 35 vitest;
  e2e 7 passed (the phone-menu test is skipped at desktop width by design); lint, mypy, tsc,
  pip-audit, pnpm audit, secrets.

## Open questions for the owner

- Owner ledger database `algoverify_owner`: set up 4 Dec (11a). No command yet runs research
  on real NQ into it; ask the owner when they want one. It lives in Docker volume `pgdata`
  with no backup: raise backups before it holds real trials.
- Viewer stack, owner 4 Dec: Next.js (`web/`) talking to FastAPI (`api/`), as agreed. Node 26 and
  pnpm are in `~/.local/node` (the Makefile adds it to PATH); Playwright's Chromium is in
  `~/.cache/ms-playwright`.
- Ledger chart: docs/05 says pass-mark lines are orange, the design draws gate 06's bar grey
  dashed; the design was followed (0040). Owner to choose.
