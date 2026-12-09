# Progress

Handover notes for future sessions. Keep under 150 lines. Update at the end of every session.
Rules and detail live in `CLAUDE.md` and `docs/`; this file holds only state and next steps.

Last updated: 2026-12-09 (session 9).

## Where we are

**Track A, phase A4: paper and live trading** (`docs/12-owner-first.md`). A0 and A1 exit tests
met on 1 Dec, A2 on 7 Dec (0042), A3 on 8 Dec (0049); the owner confirmed the move to A4. Track B (customer product,
`docs/08-roadmap.md`) is paused: workspace isolation/RLS already built stays, not extended.
Decisions 0001-0019 stand (0020). Owner's first market is NQ; history bought from Databento (0023).

A4 exit test: thirty days of paper trading reconcile with a rerun over the same dates.
A4 plan agreed 8 Dec ("go for it"; the owner has an IBKR account): 1 `live/` controls on LEAN's
simulated broker, 2 IBKR paper connection (Docker, re-login alert, kill switch tested in paper),
3 reconciliation (gate 11, rerun on recorded bars), 4 monitoring vs gate 08, 5 30-day exit check.
1. DONE 8 Dec (0051): `live/`: guard in front of the strategy (brokerage model's
   `can_submit_order`; position, open orders, daily loss; flatten and quit), config
   `live/config/1.json` (placeholder limits, paper only), ledger kinds `deployment_started`/
   `deployment_stopped`/`kill_switch`/`live_override` + `live_events` (migration 0011),
   `python -m live.kill`. Isolation test: nothing in api/pipeline/engine/ai imports live.
2. IN PROGRESS. 9 Dec (0052): LEAN's IB plugin needs a paid QuantConnect licence, so the owner
   chose to connect to IBKR directly. Trading runs each strategy's live version in Python;
   LEAN stays the backtest engine. Pieces: (1) DONE decision and docs; (2) DONE Python guard
   `live/guard.py`; (3) broker interface + `ib_async`, fake broker for tests, bars/orders/fills
   recorded; (4) live NQ opening-range version, same trades as `futures_reference.py`;
   (5) runner + IB Gateway container, re-login alert, kill switch tested in IBKR paper.

## Built, by area (decision records in docs/decisions/)

- Ledger: canonical JSON and hash chain (0001), append-only Postgres table with RLS (0003),
  anchors in a MinIO object-lock bucket (0005). Not built: erasable-content design (needs the
  lawyer, docs/06), the 5-minute anchor job (waits for a job queue).
- Spec: `pipeline/spec/schema.py` (0002). Stock or futures (one root, stated roll rule, slippage
  ticks, commission per contract; docs/04). JSON only.
- Runs: `pipeline/runs.py` `run_trial` records before running (0008); `market=futures` reads a
  futures snapshot, CME mount, one equity close per CME session (0018 addendum, 0026).
- Gates: runner and thresholds (0009); owner's marks in `thresholds/2.json` (0010, still
  `2-draft`; publishing built 8 Dec, 0044). Gate results recorded with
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
- Snapshots: `~/algoverify-data/snapshots/nq-databento-20231201` (development, to 30 Nov 2023).
  Full `nq-databento-20261130` (6.83M bars, 78 contracts) is in the holdout store
  `~/algoverify-data/holdout/` since 8 Dec (0045): only gate 09 reads it.
- Databento key: `~/.config/algoverify/databento.env` (mode 600). Claude's shell does not load
  `~/.bashrc`; source that file explicitly. Databento returns HTTP 206 for complete downloads.
  Every purchase is quoted to the owner first (free `metadata.get_cost`).

## A2 (done 7 Dec): built in steps 1-11, decisions 0028-0043

Futures gates 00-08 (0028-0035), research mode and holdout cut (0036), counted optimiser (0037),
viewer: results store, read API, Next.js pages (0038-0040), lazy runs (0041), owner ledger
`algoverify_owner` (`make owner-db`, `make api-owner`), exit harness 15/15 rejected (0042),
gated trials cut at the holdout (0043). Heatmap actions, sweep resume, per-trade chart wait.

## A3 plan (owner agreed 8 Dec; build in this order)

Owner's choices, 8 Dec (all as suggested): gate 09 fails if the holdout Sharpe is below the
5th percentile of development session P&L resampled (i.i.d., like gate 08) into windows of the
holdout's length; above the 95th is reported, not failed. One read per strategy id, and a read
is also refused if the same code hash already read the holdout under another id. The exit
check uses synthetic data only; the real NQ holdout waits for a strategy the owner wants judged.
Holdout storage: a separate folder plus tests proving nothing else reads it.

1. DONE 8 Dec (0044): publishing thresholds writes `threshold_change` (once per workspace, DB
   enforced); runs on a published version unknown to the ledger or changed are refused.
   Versions 1-2 stay drafts; the first published version adds gate 09's mark (step 4).
2. DONE 8 Dec (0045): holdout store folder; the snapshot reader refuses it, the builder writes
   data reaching a holdout only there; full NQ snapshot moved in.
3. DONE 8 Dec (0046): `open_holdout` writes `holdout_read` first; once per strategy id and per
   code hash (DB enforced); only for a completed standard trial on published marks with gates
   00-08 pass or reported. Futures trials have no gate 01, so no real one can read yet (ask).
4. DONE 8 Dec (0047): `run_gate_09` (checks first, then the read, then one run on the holdout
   store); thresholds `3.json` = v2 + gate 09 `>= 0.05`. Published in `algoverify_owner` by
   the owner on 8 Dec (ledger seq 1). No command yet runs gate 09 on real data.
5. DONE 8 Dec (0048): portfolio view. `pipeline/portfolio.py` (overlap, weights as capital
   shares, gate 08's range, correlation, risk share, initial-margin peak, what each adds),
   `GET /api/portfolio`, `/app/portfolio`. Crisis correlation and weight editing wait.
6. DONE 8 Dec (0049): `tests/integration/test_a3_exit.py` (LEAN, synthetic): gate 09 read once,
   four second reads refused, two strategies' combined drawdown and correlation shown.
   A3's exit test is met; the owner confirmed it on 8 Dec and the phase moved to A4.
Gate 01 for hand-written strategies (owner chose known answers, 8 Dec; 0050): the trial's
code runs on hand-shaped price cases whose trades were worked out by hand, must match exactly.
`run_trial(known_answers=KnownAnswerSetup(...))`; template cases in `engine/known_answers/`.
A real trial reads the holdout only with cases for its strategy.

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
- pytest after 0051: 1111 passed (0052's guard adds 27 unit tests, run alone), none skipped (LEAN incl., 30 min). `make verify` on 4 Dec: 912 pytest passed, none skipped (LEAN included, 16 min); 35 vitest;
  e2e 7 passed (the phone-menu test is skipped at desktop width by design); lint, mypy, tsc,
  pip-audit, pnpm audit, secrets.

## Open questions for the owner

- A4 step 2 (asked 9 Dec, unanswered): CME real-time data shared with the paper account?
  IB Gateway in Docker with IBC (credentials file, mode 600) or by hand on Windows? How the
  Sunday re-login alert reaches the owner? Remove the LEAN guard (`live/lean/`, `deploy.py`,
  `simulated.py`) once the Python guard is in use?

- Live risk limits (max contracts, daily loss, open orders): owner to set in a new
  `live/config/` version before anything goes live; version 1 is paper-only placeholders.
- Owner ledger database `algoverify_owner`: set up 4 Dec (11a). No command yet runs research
  on real NQ into it; ask the owner when they want one. It lives in Docker volume `pgdata`
  with no backup: raise backups before it holds real trials.
- Viewer stack, owner 4 Dec: Next.js (`web/`) talking to FastAPI (`api/`), as agreed. Node 26 and
  pnpm are in `~/.local/node` (the Makefile adds it to PATH); Playwright's Chromium is in
  `~/.cache/ms-playwright`.
- Ledger chart: docs/05 says pass-mark lines are orange, the design draws gate 06's bar grey
  dashed; the design was followed (0040). Owner to choose.
