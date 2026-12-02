# Progress

Handover notes for future sessions. Keep under 150 lines. Update at the end of every session.
Rules and detail live in `CLAUDE.md` and `docs/`; this file holds only state and next steps.

Last updated: 2026-12-01 (session 3).

## Where we are

**Track A, phase A1 Foundation** (A0 exit test met 1 Dec on synthetic data, decision 0021; owner's A0 tasks still open) (`docs/12-owner-first.md`, owner's direction change of 1 Dec).
A0 exit test: a sample futures backtest runs from one command. Track B (customer product,
`docs/08-roadmap.md`) is paused: workspace isolation/RLS already built stays, not extended.
Decisions 0001-0019 stand (0020). Built so far, by Track A phase:
A0 LEAN sandbox (stocks only, no futures yet); A1 ledger, spec v1 (stock-shaped), stock
snapshot format, run logging; A2 gate runner, thresholds, stats, gates 02/05/06 (stock repricing).
The old phase 1/2 notes below are kept for reference.

| Phase 1 item | State |
|---|---|
| Repo, `make` targets, CI, pre-commit | Done for Python. `make dev` and `make e2e` fail loudly on purpose (no services or web yet). |
| Ledger: canonical JSON, hash chain, chain check | Done, `pipeline/ledger/` (decision 0001). |
| Ledger: append-only Postgres table, app role, RLS | Done, `pipeline/ledger/store.py`, migration 0001 (decision 0003). Integration tests mutation-checked. |
| Ledger: erasable content design | Not started. The ledger already holds only hashes and metadata. |
| Ledger: head hash stored outside the ledger table | Done, `pipeline/ledger/anchor.py` (decision 0005): per-workspace anchors in a MinIO object-lock bucket. The 5-minute scheduled job waits for the job queue. |
| Spec format and schema | Done, `pipeline/spec/schema.py` (decision 0002). JSON only; YAML loading not built. |
| LEAN in Docker, in a sandbox | Done, `engine/` (decision 0007). Known-answer test passes exactly. |
| Data adapters (as-traded vs adjusted, delisted, point-in-time membership, snapshots) | Snapshot format, adjustment, synthetic generator (`pipeline/marketdata/`) and LEAN converter (`engine/lean_data.py`) done (decisions 0004, 0006, 0007). Vendor adapter waits for phase 2. |
| Reproducibility record on every run; every run logged | Done, `pipeline/runs.py` `run_trial`, `runs` table (migration 0002, decision 0008). LEAN rerun from the stored record gives the same result hash. |

## Environment notes

- Python 3.12 via `uv`. Venv at `.venv`. Run tools as `uv run ...` or `.venv/bin/...`;
  the shell does not keep an activated venv between commands.
- WSL2 on Windows. Docker Desktop with WSL integration works here.
- Files copied from Windows carry `*:Zone.Identifier` files; they are gitignored.
- On 22 Nov a copy of `docs/` from Windows had overwritten committed docs/03, docs/04 and
  decisions 0001/0002. They were restored. **Before replacing `docs/` from Windows, merge, don't overwrite.**

## Ledger table notes

`make db` starts postgres:16 (127.0.0.1:54329, trust auth) and MinIO (127.0.0.1:59000, Chainguard image;
the official one is gone, decision 0005) from `infra/docker-compose.yml`, local only;
`make test` runs it first. Integration tests create a fresh database per session and run every
migration as `algoverify_owner`. Bug injection on 26 Nov: removing the advisory lock, the policy, either
trigger, FORCE RLS, or granting UPDATE/DELETE each fails tests. Dropping WITH CHECK is an equivalent
mutant (Postgres reuses USING). `workspace_id` is `text` with no foreign key until a `workspaces` table
exists (phase 3 accounts).

## Market data notes

The package is `pipeline/marketdata`, not `data`: `.gitignore` excludes every `data/` folder.
Generated snapshots go outside the repo. `exchange_calendars` emits pandas 4 deprecation
warnings from its own code (about 800 per run now that futures tests build many calendars);
harmless until pandas 4.

## Next steps

Phase 1 exit gate met on 2026-11-27; owner moved to phase 2 the same day. Carried over from
phase 1, by the owner's choice: the erasable-content design (needs a privilege beyond INSERT on
`runs`, and the lawyer's sign-off, docs/06).

Phase 2 so far: gate runner and thresholds config done (`pipeline/gates/`, decision 0009).
Version 2 holds the owner's marks (decision 0010).

Gate results are recorded with each run: `gate_results` table (migration 0003), a `gate_result`
ledger record per gate and the verdict in `run_finished`, all in one transaction (decision 0012).

Statistics module: `pipeline/stats/annualisation.py` (252 periods, zero risk-free, sample std,
simple returns; decision 0013). Hand-computed tests; 11 injected bugs all caught on 30 Nov.

Deflated Sharpe statistic: `pipeline/stats/deflated_sharpe.py` (decision 0014). Reproduces the
paper's worked example.

Gate 06 measure: `pipeline/gates/significance.py` (`gate_06`). Every completed run records its
Sharpe in `trial_sharpes` (migration 0004); `run_trial` passes gate builders a `TrialHistory`.
V = sample variance of trial Sharpes, floor 1/T (owner, decision 0015). Tested: best of 300
zero-skill trials fails at the 0.95 mark on every seed tried. Not built: gate 06's permutation
test (docs/03 table), and nothing in production builds the gate list yet.

Gate 05 measure: `pipeline/gates/overfitting.py` (`gate_05`), PBO by CSCV in
`pipeline/stats/overfitting.py` (decision 0016). The configurations are a grid from the declared
ranges (`pipeline/gates/grid.py`, ~50 runs), run inside `run_trial` (`grid=`); grid runs are
`robustness_run` ledger records, not trials (decision 0017, migration 0005). S = 16, oldest days
dropped. Gate builders now take `GateInputs`. Known: PBO alone passes no-edge configurations at
the 0.3 mark ~7-13% of the time (decision 0016); gate 06 still rejects them. PBO takes 2-8 s per
gate; gate 05 tests add ~20 s to `make test`. Not built: walk-forward and purged CV (docs/03 05).

Session-close equity (decision 0018, 1 Dec): LEAN samples equity at midnight New York every
calendar day plus 16:00 on sessions, so the old "daily" series had ~2 points per session and
weekend zeros; Sharpe, gate 06's T and gate 05's blocks were wrong on real LEAN output.
`run_trial` now reduces every backtest (grid runs too) with `engine.runner.session_closes`.
The LEAN known-answer test checks every session's close against `engine/reference.py`.

Gate 02 measure: `pipeline/gates/baseline.py` (`gate_02`, decision 0019, owner's design).
Trades are repriced from the snapshot; 10,000 draws move each entry date; p on total net P&L.
`GateInputs` now carries `tables` and `seed`. Measured: no-edge strategies pass ~2% (draws may
overlap, strategy trades don't, so the gate is conservative); look-ahead gets p <= 0.001.
Not built: scaling in/out of positions (gate errors), factor check, benchmark comparison.
The gate builder must seed gate 02's generator from `inputs.seed`; no production builder yet.

A0 exit test met on 1 Dec: `make sample-futures` (synthetic ES minute data, decision 0021).
Owner parts of A0 still open: IBKR paper account, futures markets and data source.
Track A order (owner, 1 Dec): A0 sample futures backtest from one command (owner: IBKR paper
account and futures data choice, docs/10 "Needed for Track A"); A1 futures intraday adapter with
every contract and explicit roll rules, futures spec. The items below are A2 and wait.

3. Gates for the exit gate next: 06's permutation test,
   each from its paper with a worked-example test (docs/03 "Statistics"). Then 00, 03, 04, 07, 08.
   Gate 01's second independent build waits for the AI layer (phase 4); decide how it
   applies to hand-written strategies when it comes up.
4. Publishing thresholds with a `threshold_change` ledger event (the ledger is per workspace;
   decide where a global event goes). Needed before the first real run.
5. Free-data adapter (Yahoo/Stooq) into the snapshot format when the owner wants real-data runs:
   check each source's terms first; reverse split adjustment and test on a known split.

## Engine notes

- The LEAN image is ~42 GB. Tests marked `lean` run locally only; CI deselects them.
- The image's sample equity data is AlgoSeek-licensed; our data is mounted over it.

## Open questions for the owner

- None outstanding.

## Owner decisions, 27 Nov

- Pass marks for gates 00 to 08: decision 0010, `thresholds/2.json` (`2-draft` until publishing
  and its `threshold_change` ledger event are built; build that before the first real run).
- Data: free sources (Yahoo, Stooq) while building; Norgate Platinum just before going public
  (decision 0011). Free data is survivorship-biased: pipeline smoke runs only, never verdicts or
  the audit library. Gate correctness is tested on synthetic data.

## A1 (started 1 Dec)

Plan, each step on synthetic data until the owner picks markets and a vendor: (1) futures
snapshot format, done (`pipeline/marketdata/futures.py`, decision 0022); (2) synthetic
multi-contract generator, done (`synthetic_futures.py`, root SYN_ES, true most-active contract
recorded; NQ-shaped since 0023); (3) explicit roll rules, done (`rolls.py`, decision 0024);
(4) LEAN converter for every contract, done (`engine/lean_futures.py`, decision 0025: owner chose
trade bars + stated slippage; quote/OI files written empty; late fills must be reported); (5) futures spec and a
hand-coded textbook strategy with every run logged (A1 exit test): done on synthetic data,
`make sample-nq-trial` (decision 0026; own database `algoverify_sample`). Vendor adapter waits for
the owner's choice.

`make verify` 1 Dec: 642 passed (LEAN included).
A1 real data (1 Dec): owner bought NQ from Databento (2010-06 to 2026-11, ~$27, 0023). Adapter
`pipeline/marketdata/databento.py`, `make snapshot-nq` (0027); snapshot in
`~/algoverify-data/snapshots/`. LEAN matches the reference on real NQ (2012, 2021, 2024).
Owner confirmed A1 done; phase A2 started 1 Dec (gates on futures, research mode, optimiser, viewer).
