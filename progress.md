# Progress

Handover notes for future sessions. Keep under 150 lines. Update at the end of every session.
Rules and detail live in `CLAUDE.md` and `docs/`; this file holds only state and next steps.

Last updated: 2026-12-18 (session 11).

## Where we are

**Track A, phase A4: paper trading** (`docs/12-owner-first.md`). Paper only (owner 17 Dec, 0057):
gates, then paper, then hand-over; the owner trades live outside AlgoVerify. A0-A3 exits met
1-8 Dec (0042, 0049). Track B paused (`docs/08-roadmap.md`). First market NQ, Databento (0023).
A4 exit test: thirty days of paper trading reconcile with a rerun over the same dates.
A4 plan agreed 8 Dec: 1 `live/` controls on LEAN's simulated broker, 2 IBKR paper connection
(re-login alert, kill switch tested in paper), 3 reconciliation (gate 11), 4 monitoring vs
gate 08, 5 30-day exit check and hand-over: rule sheet + standalone Python program (0057).
1. DONE 8 Dec (0051): `live/`: guard in front of the strategy (brokerage model's
   `can_submit_order`; position, open orders, daily loss; flatten and quit), config
   `live/config/1.json` (placeholder limits, paper only), ledger kinds `deployment_started`/
   `deployment_stopped`/`kill_switch`/`live_override` + `live_events` (migration 0011),
   `python -m live.kill`. Isolation test: nothing in api/pipeline/engine/ai imports live.
2. IN PROGRESS (0052). IBKR directly, not LEAN's plugin (needs a paid licence); each traded
   strategy has a Python live version in `live/`; LEAN stays the backtest engine. Built and
   tested against fakes: guard, bars (minute complete at its :55 bar), record, IBKR adapter
   (`ib_async`), live NQ opening range (898 real fills agree), live roll schedule (3,481 real
   sessions agree), runner `live/runner.py` (fills equal the reference over two synthetic
   weeks; late start rebuilds from IBKR history; leftover position refuses to start; owner
   16 Dec), command `make paper` (`live/run.py`; config 1 refuses a non-DU account) and
   `make kill`. Windows notification checked from WSL; the owner saw it 16 Dec.
   NEXT, needs the owner (paper account applied 16 Dec, active about 18 Dec): IB Gateway
   logged in to paper, API on 4002, `make paper`; check the list at the end of 0052.
3. BUILT 16 Dec (0055), not yet run on a real record: `make reconcile ID=<id>` reruns LEAN on
   the recorded bars, pairs fills, writes `reconciliation_run` first (migration 0013). A fake
   deployment through LEAN: every fill paired. Exit-test pass mark: owner, step 5.
4. 4a BUILT 17 Dec (0056): `make monitor TRIAL=<run id>`: deployments' session P&L from their
   records against gate 08's resampled range; config `live/monitor_config/1.json` (5th-95th,
   alert after 5 sessions; not set by owner). Writes nothing to the ledger. 4b BUILT 17 Dec
   (0058): `/app/paper` (read-only, no buttons) fed by `make live-viewer` (127.0.0.1:8001).
   DONE 9 Dec (0054): market orders fill at the next traded bar's open (owner ledger seq 2).
5. Exit check BUILT 18 Dec (0061): `make paper-exit TRIAL=<id>`, marks `live/exit_config/1.json`
   (draft: 30 sessions, 0 unexplained, 1/4 ticks). Rule sheet BUILT 18 Dec (0062): `make
   rule-sheet TRIAL=<id> [DRAFT=1]`. Program BUILT 18 Dec (0063): `make handover`. Left: owner's.
Strategy Lab (`docs/strategy-lab-brief.md`, 0053): separate project. Here: split NQ holdout (to
30 Nov 2025) and a sealed time vault (from 1 Dec 2025) before any real gate 09 read.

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
  127.0.0.1:3000; needs `make api`), `make e2e`, `make api-schema` (after any API model change),
  `make paper` / `make kill` (IBKR paper, kill switch), `make reconcile ID=<id>` (0055),
  `make monitor TRIAL=<id>` (0056), `make paper-exit TRIAL=<id>` (0061), `make rule-sheet` (0062), `make handover` (0063), `make live-viewer` / `make live-schema` (0058), `make backup` (0059), `make nq-trial` (0060).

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

## A3 (done 8 Dec): built in steps 1-6, decisions 0044-0050

Publishing thresholds (0044; `thresholds/3.json` published in `algoverify_owner`, ledger seq 1),
holdout store (0045), `open_holdout` once per strategy id and code hash (0046), gate 09 at the
5th percentile (0047), portfolio view (0048), exit check (0049). Gate 01 for hand-written
strategies by known answers (0050): a real trial reads the holdout only with cases for its
strategy. No command yet runs gate 09 on real data.

## Known limits

- exchange_calendars applies today's CME hours to all years: 0.4% of real NQ bars excluded and
  recorded (0027). LEAN conversion writes the whole root (~90 s per run); restrict to the window
  when gate re-runs make it matter.
- Gate 02 does not support scaling in or out (gate errors). Futures fills that land after the
  order minute (no trade in that contract) must be reported; not yet surfaced in results.
- Look-ahead reruns cost two more LEAN runs and conversions per trial; a full-sample statistic
  that barely moves when data is cut can slip past them (0029 "Limits").

## Environment notes

- Python 3.12 via `uv`; run tools as `uv run ...`. WSL2 with Docker Desktop.
- `make db` starts Postgres (127.0.0.1:54329, trust) and MinIO (127.0.0.1:59000) for tests;
  integration tests create a fresh database per session. The LEAN image is ~42 GB; tests marked
  `lean` run locally only.
- The LEAN image's sample data is AlgoSeek-licensed: never read; ours is mounted over it.
- Package is `pipeline/marketdata`, not `data`: `.gitignore` excludes `data/` folders.
- Before replacing `docs/` from Windows, merge, don't overwrite (22 Nov incident).
- `make verify` 18 Dec: ~1360 pytest (LEAN incl., 36 min), 49 vitest, e2e 13 (+1 skipped).

## Open questions for the owner

- A4 step 2 (owner 9 Dec): check market data is real-time; IB Gateway on Windows, logged in by
  hand; remove the LEAN guard once the Python one is in use; phone push alert before live.
- Live risk limits (max contracts, daily loss, open orders): owner to set in a new
  `live/config/` version before anything goes live; version 1 is paper-only placeholders.
- Owner ledger database `algoverify_owner`: set up 4 Dec (11a); `make backup` (0059) copies it
  to `~/algoverify-data/backups/` and proves the copy restores. Copying backups off this disk
  is the owner's step. Real NQ trial 1 (0060), 18 Dec: ended in error, the $100k account fell
  below one contract's margin in Feb 2018. Recorded. Trial 2 (more capital?) is the owner's.
- Viewer stack, owner 4 Dec: Next.js (`web/`) talking to FastAPI (`api/`), as agreed. Node 26 and
  pnpm are in `~/.local/node` (the Makefile adds it to PATH); Playwright's Chromium is in
  `~/.cache/ms-playwright`.
- Ledger chart: docs/05 says pass-mark lines are orange, the design draws gate 06's bar grey
  dashed; the design was followed (0040). Owner to choose.
