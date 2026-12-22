# Progress — updated 2026-12-22

State and next steps only. Rewrite it after each completed step; never append. How the project
got here is in git, `docs/decisions/` and `docs/archive/`.

## Current phase

**Track A, phase A4, paper trading** (`docs/phases/A4-paper-trading.md`). The code is built
(0051-0063, 0071). The exit test is thirty days of paper trading that reconcile with a rerun over
the same dates, and it waits on the owner's paper account.

Meanwhile the owner has the later phases built, in this order: CME crypto futures, CME FX futures
(A7), then options (A6) (0074). In progress: **A6 step 6a** (`docs/phases/A6a-index-options.md`).
Build nothing beyond these.

## Active constraints

Numbers are decision records in `docs/decisions/`.

- Paper only: nothing sends an order to a real-money account; the owner trades live outside
  AlgoVerify (0057).
- Personal tool: Track B and the AI layer are cancelled (0072).
- Trial 2 of `nq-opening-range` (MNQ, $100,000) was rejected at gate 02 (p 0.71). No strategy has
  passed gates 00 to 09 yet, and the hand-over requires one that has (0057).
- Do not change the opening-range algorithm: a new code hash stops paper deployments counting
  towards the MNQ trial (0074).
- Development data ends before the holdout: NQ and MNQ from 1 Dec 2023; BTC, ETH, MBT, MET, 6E, 6J
  and SPX from 1 Dec 2024 (0074, 0077).
- No command runs gate 09 on real data yet. Trend trials would also need gate 09's window
  callback, `donchian_window` with the trial's warm-up (0076).
- Every data purchase is quoted to the owner first. Spend nothing until it is necessary.
- CI is off (owner, 22 Dec): the account's GitHub Actions spending limit blocks it. The local hooks
  and `make verify` are the only checks. To turn it on: `gh workflow enable ci.yml`. The rewritten
  workflow has never run, so expect to fix its setup.
- The UI comes first for the owner: show a run, where a strategy fails, live progress (0066-0069).

## Verified state

- Branch `main`. Last product commit `4f961d8`; the doc restructure (docs, checks and CI only) is
  merged on top of it.
- After the restructure, 22 Dec: `scripts/check.sh` passes (1258 tests, lint, types, web tests), as do 286
  integration tests without LEAN, the dependency audit and the secret scan. LEAN and browser tests
  were not run.
- `make verify`, 22 Dec (commit not recorded): 1594 pytest with LEAN (40 min), 93 vitest, e2e 15
  passed and 1 skipped.
- PUT check against Cboe, 2013-2024: 7.71% a year against 7.66%, tracking error 0.39% a year,
  largest level gap 0.76% (0077). A measurement, not a pass, until the owner sets the tolerance.
- Paper trading has never completed a run on IBKR. The first attempt, 20 Dec, stopped on error 354:
  the paper account lacks CME level 1 data.

## Handoff

Next steps:

1. A6 step 6a: the owner sets the tolerance (asked 22 Dec, unanswered). Then the SPX holdout copy
   (the 2025-02-19 file maps one id to two symbols and is refused), LEAN's index-option path, BXM.
2. A4: when CME data reaches the paper account, `make paper MARKET=MNQ` and the checks in the
   phase file.
3. Donchian trend trials (0076): waiting for the owner's choice below.

Open questions for the owner:

- Tolerance for reproducing Cboe's PUT and BXM (6a's exit test).
- Donchian trend: MET was rejected at gate 00 (12 trades against 200). MBT, 6E and 6J errored on
  LEAN's 900 s limit. Raise the limit, trade the four as one portfolio, or stop?
- A4 marks: real risk limits (`live/config/`), exit-check marks (`live/exit_config/`), the
  monitoring alert (`live/monitor_config/`). Version 1 of each is a placeholder.
- Backups: `make backup` writes to this disk; copying them off the machine is the owner's step.
- BXM needs S&P 500 dividends and an index VWAP that have not been bought.
- Home page map (`/app`, 0069) and losing exits drawn in `--fail` (0066): the owner to look at them.
- The ledger chart's pass-mark colour follows the design (grey dashed), not `docs/05` (orange) (0040).
- A phone push alert, to be reconsidered before anything trades live (0052).
- The LEAN guard (`live/lean/`, `live/deploy.py`, `live/simulated.py`) is to be removed once the
  Python guard is in use (0052).

## Known limits

- `exchange_calendars` uses today's CME hours for all years: 0.4% of NQ bars are excluded (0027).
- Gate 02 refuses strategies that scale in or out (an error). Late futures fills, where no trade
  happened that minute, are not shown yet.
- Waiting: heatmap actions and sweep resume in the viewer. The ledger's 5-minute anchor job waits
  for a job queue; erasable content was never built.
- Strategy Lab is a separate project (0053). The NQ holdout split and sealed vault come later.
