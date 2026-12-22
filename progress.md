# Progress

Handover notes for future sessions. Keep under 150 lines. Update at the end of every session.
Rules and detail live in `CLAUDE.md` and `docs/`; this file holds only state and next steps.

Last updated: 2026-12-22 (session 13).

## Where we are

**Track A, phase A4: paper trading** (`docs/12-owner-first.md`). Paper only (owner 17 Dec, 0057):
gates, then paper, then hand-over; the owner trades live outside AlgoVerify. A0-A3 exits met
1-8 Dec (0042, 0049). PERSONAL TOOL (0072, 20 Dec): Track B and A5 AI layer cancelled. First market NQ, Databento (0023).
A4 exit test: thirty days of paper trading reconcile with a rerun over the same dates.
A4 steps 1-5 all BUILT (0051-0063), tested against fakes; none run on IBKR yet: controls and
kill switch; IBKR runner `make paper MARKET=MNQ` (0071); `make reconcile`; `make monitor` + `/app/paper`;
`make paper-exit` (draft marks), `make rule-sheet`, `make handover` (owner's program folder).
Waits on the owner: paper login (IB Gateway paper, port 4002, `make paper`, list in 0052), real
risk limits, exit-check marks, monitoring alert, off-machine backup copies.

## NOW: paper MNQ BUILT (0071). UI plan steps 1-5 done (owner, 18 Dec; memory "ui-is-priority")
Owner could not follow the work until shown a diagram; wants to SEE runs: price chart with
trades, where a strategy fails, live progress. Plan, in order, each its own commit + verify:
1. `make ui` (owner ledger) / `make ui-sample` (`infra/ui.sh`: API 8000, live 8001, web 3000).
2. Trial chart: `api/bars.py` + `GET /api/runs/{id}/bars` (held contract per session from the
   `contracts` parameter, summed to <=1500 bars, never holdout; snapshots found by manifest
   hash under ~/algoverify-data/{snapshots,samples}); `Trade.net_dollars`; web route
   `app/data/runs/[run]/bars`, `components/TradeChart.tsx` (lightweight-charts 5.3.0: candles,
   entry/exit markers, equity pane, zoom refetch, trade list best/worst), `lib/trades.ts`.
   DONE 19 Dec (0066); owner agreed to lightweight-charts. Losing exits --fail (owner may change).
3. Gate evidence: DONE 19 Dec (0067): a panel per gate under the gates table, plain words
   from stored details + its own SVG chart.
4. Live view of a running trial: DONE 19 Dec (0068): run_trial progress events,
   ~/algoverify-data/progress/<run>.json, GET /api/runs/{id}/progress, /app/runs/{id};
   watched live on sample trial 3.
5. Home page = system map with live facts: BUILT 19 Dec (0069), /app; GET /api/status.
   "Open run" = no closing event in the ledger; owner to look at it (no design file).
MNQ BUILT 19 Dec (0070): `make snapshot-mnq` (NQ prices, x2/point; built, beb353d2...),
holdout v2 (MNQ = NQ's day), `make nq-trial ROOT=MNQ MARGIN="4690 3417"` ($0.25/side then; $0.614 all in from 0075).
MNQ trial ran 20 Dec: trial 2 of nq-opening-range, $100k, rejected at gate 02 (p 0.71).
Paper MNQ BUILT 20 Dec (0071); first run 20 Dec: error 354, paper account lacks CME L1 data
(owner subscribing/sharing). VIX/VXN/VIX3M/VIX9D in snapshots (0073; `*-indices`).
LATER PHASES WHILE A4's 30 DAYS RUN (owner, 20 Dec, 0074): crypto futures, FX futures (A7),
then options (A6). Data path BUILT 20 Dec for BTC, ETH, 6E, 6J (+MBT/MET from BTC/ETH):
`make snapshot-futures ROOT=...`, holdout v3 (new roots from 1 Dec 2024). Costs from IBKR's
pages (0075). Holdout copies; gate 09 derives micros. Donchian trend (0076) trials 21 Dec:
MET rejected at gate 00 (12 trades/200); MBT, 6E, 6J errored (LEAN >900s). Owner to choose.
OPTIONS (A6, 22 Dec, 0077): SPX OPRA data bought ($33.79), `make snapshot-spx` (to 29 Nov 2024,
SPX holdout from 1 Dec 2024), PUT calculator `engine/put_reference.py`, `make put-check`.
Result vs Cboe PUT 2013-2024: 7.59%/yr vs 7.66%, TE 0.52%/yr, max gap 1.73%. NEXT: owner sets
the 6a tolerance; offer $0.04 of 11:59 quotes (6 no-trade rolls); then SPX holdout copy
(2025-02-19 id maps to two symbols, refused), BXM (needs dividends + index VWAP), LEAN options.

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
  A1 strategy declares `range_minutes` (30, 10..60). Statistics: 252 periods, zero risk-free (0013).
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
  `make sample-nq-research` / `make sample-nq-sweep` (research run, 5-cell sweep; sample DB),
  `make api` (the viewer's read-only API on 127.0.0.1:8000, sample DB), `make web` (the pages on
  127.0.0.1:3000; needs `make api`), `make e2e`, `make api-schema` (after any API model change),
  `make paper` / `make kill` (IBKR paper, kill switch), `make reconcile ID=<id>` (0055),
  `make monitor TRIAL=<id>` (0056), `make paper-exit TRIAL=<id>` (0061), `make rule-sheet` (0062), `make handover` (0063), `make live-viewer` / `make live-schema` (0058), `make backup` (0059), `make nq-trial` (0060; `WORKERS=`, 0064).

## Data on this machine (never in the repo)

- Raw Databento NQ: `~/algoverify-data/databento/GLBX.MDP3/NQ.FUT/` with `SHA256SUMS`,
  `REQUEST.txt`, `condition.json`. Bought 1 Dec, June 2010 to Nov 2026, ~$27 (+ up to $1.55 from
  re-fetching 2010 three times; check the Databento billing page). BTC, ETH, 6E, 6J beside it,
  bought 20 Dec to 19 Dec 2026, $74.70 (0074). Dev snapshots `<root>-databento-20241201`,
  `mbt-from-btc-20241201`, `met-from-eth-20241201`. SPX/SPXW options in `OPRA.PILLAR/`, Cboe
  inputs in `~/algoverify-data/cboe/put-inputs-20261222/`, snapshot `spx-databento-20241129` (0077).
- Snapshots: `~/algoverify-data/snapshots/nq-databento-20231201` (development, to 30 Nov 2023).
  Full `nq-databento-20261130` (6.83M bars, 78 contracts) is in the holdout store
  `~/algoverify-data/holdout/` since 8 Dec (0045): only gate 09 reads it.
- Databento key: `~/.config/algoverify/databento.env` (mode 600). Claude's shell does not load
  `~/.bashrc`; source that file explicitly. Databento returns HTTP 206 for complete downloads.
  Every purchase is quoted to the owner first (free `metadata.get_cost`).

## A2 (done 7 Dec): built in steps 1-11, decisions 0028-0043

Futures gates 00-08 (0028-0035), research mode and holdout cut (0036), counted optimiser (0037),
viewer: results store, read API, Next.js pages (0038-0040), lazy runs (0041), owner ledger
`algoverify_owner` (`make owner-db`, `make api-owner`), exit harness 15/15 rejected (0042), gated
trials cut at the holdout (0043). Waiting: heatmap actions, sweep resume, per-trade chart.
Strategy Lab (0053): separate project; NQ holdout split (to 30 Nov 2025) later, sealed vault after.

## A3 (done 8 Dec): built in steps 1-6, decisions 0044-0050

Publishing thresholds (0044; `thresholds/3.json` published in `algoverify_owner`, ledger seq 1),
holdout store (0045), `open_holdout` once per strategy id and code hash (0046), gate 09 at the
5th percentile (0047), portfolio view (0048), exit check (0049). Gate 01 for hand-written
strategies by known answers (0050): a real trial reads the holdout only with cases for its
strategy. No command yet runs gate 09 on real data.

## Known limits

- exchange_calendars uses today's CME hours for all years: 0.4% of NQ bars excluded (0027).
- Gate 02: no scaling in or out (errors). Late futures fills (no trade that minute): not shown yet.

## Environment notes

- `make db` starts Postgres (127.0.0.1:54329, trust) and MinIO (127.0.0.1:59000) for tests;
  integration tests create a fresh database per session. The LEAN image is ~42 GB; tests marked
  `lean` run locally only.
- The LEAN image's sample data is AlgoSeek-licensed: never read; ours is mounted over it.
- Python 3.12 via `uv` (`uv run ...`), WSL2, Docker Desktop. Package is `pipeline/marketdata`,
  not `data`: `.gitignore` excludes `data/` folders.
- Before replacing `docs/` from Windows, merge, don't overwrite (22 Nov incident).
- `make verify` 22 Dec: 1593 pytest (LEAN incl., 30 min), 93 vitest, e2e 15 (+1 skipped).

## Open questions for the owner

- A4 step 2 (owner 9 Dec): check market data is real-time; IB Gateway on Windows, logged in by
  hand; remove the LEAN guard once the Python one is in use; phone push alert before live.
- Live risk limits (max contracts, daily loss, open orders): owner to set in a new
  `live/config/` version before anything goes live; version 1 is paper-only placeholders.
- Owner ledger database `algoverify_owner`: set up 4 Dec (11a); `make backup` (0059) copies it
  to `~/algoverify-data/backups/` and proves the copy restores. Copying backups off this disk
  is the owner's step. Real NQ trial 1 (0060), 18 Dec: ended in error, the $100k account fell
  below one contract's margin in Feb 2018. Recorded. Trial 2 (more capital?) is the owner's.
- Ledger chart pass-mark colour: design (grey dashed) followed over docs/05 (orange), 0040.
