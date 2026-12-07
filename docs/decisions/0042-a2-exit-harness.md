# 0042 — The A2 exit harness

Date: 2026-12-05. Status: all four parts built and run; every gated trial rejected on edge (7 Dec). Whether this meets A2's exit test is the owner's call. Owner, 4 Dec: synthetic data for every seed, then one check on real NQ development data; 10 random-entry seeds; the overfit strategy is the best of 300 random parameter sets; harness trials in their own database. Code: `pipeline/exit_harness.py`, `engine/algorithms/nq_random_entry`, `make exit-harness`.

**What it proves.** The A2 exit test (docs/12): random-entry and deliberately overfit strategies are rejected every time, including ones found by the optimiser.

**Rules.**
- Synthetic NQ-shaped data (0022), where nothing has an edge by construction. Backtest window 15 Dec 2016 to 20 Jan 2023: six full calendar years, so gate 00 passes on data length.
- Standard mode, as the owner's trials run. The extra runs are made only when a gate is reached (0041).
- A rejection counts only if gate 00 passed and a later gate failed on its mark (`judge_rejection`). A gate 00 failure, a gate error or no failure at all makes the harness fail.
- Trials go to `algoverify_harness` and its bucket `algoverify-harness-outputs`, never the owner's ledger. Every harness run adds trials there.

**Costs (5 Dec).** The fixtures pay costs scaled to the synthetic market: $0.36 commission per contract per side and no slippage. The synthetic market is quiet, with a one-hour move of s.d. $64 (12.8 ticks) against real NQ's $1,275 (development data, 2019 to November 2023). The A1 strategy's real costs (1 tick a side plus $2.25 a side, $14.50 a round trip) are 1.1% of NQ's hour, and $0.73 is the same share of the synthetic hour. At real costs every setting lost (best of three: Sharpe -0.21 per session), so the overfit part would have been rejected by costs alone and never tested gates 05 and 06. The fixtures' LEAN tests still set 1 tick of slippage, so slippage handling stays tested. Changing costs changed the random-entry spec, so part 1 was run again.

**Part 1: random entry (built 5 Dec).** `nq_random_entry`: each session, a direction (even odds) and an entry minute (09:35 to 15:00) drawn from `random.Random("<entry_seed>:<date>")`. One contract, closed after `hold_minutes` (60, range 10 to 120) or at 15:45. Drawing per session means a look-ahead rerun cut short makes the same choices, and `hold_minutes` changes no draw. Each seed is its own strategy on its own synthetic market (data seed = entry seed). The roll is the A1 strategy's.

Verification:
- `tests/engine/test_random_entry_lean.py` (LEAN): fills match a reference written from the header's rule, fill for fill (time, side, price), at hold 30 and 120 and on two seeds. Three planted bugs in the algorithm were each caught: exit one bar late, entry one bar late, direction flipped.
- `tests/pipeline/test_exit_harness.py`: what counts as a rejection, in seven cases. Two planted bugs were each caught: the gate 00 check skipped, an error counted as a rejection.

First result, 5 Dec, at real costs, 10 seeds, 22 minutes: every seed was rejected at gate 02. Gate 00 passed with 1,522 to 1,525 independent trades, and gate 02's p ranged from 0.08 to 0.98 (mark 0.05). No seed reached gates 03 to 08. Gate 02 alone passes a no-edge strategy about 5% of the time (0019), so about 1 seed in 20 is expected to get past it; gates 03 to 08 must then reject it. The overfit and optimiser parts exercise those gates directly. That run's records carry pipeline version `b31ec1f…-dirty`: it ran the part 1 code before its commit (8f65289). They are in the harness database only.

Rerun at the scaled costs, 5 Dec, at 71b1c11: again 10 of 10 rejected at gate 02, with gate 00 passing on 1,522 to 1,525 trades. The p-values barely moved (seed 3: 0.0799 to 0.0796; seed 6: 0.9803 both times), as expected: gate 02's random entries pay the same costs as the strategy and make about as many trades, so costs largely cancel out of the comparison (0028).

**Part 2: overfit (built 5 Dec).** `nq_overfit`: momentum with four knobs, all whole numbers drawn uniformly from their ranges:
- `entry_minute`: 5 to 300 minutes after 09:30.
- `lookback_minutes`: 5 to 120.
- `threshold_tenths`: 0 to 40 tenths of a tick. In whole ticks, the quietest settings would trade too seldom for gate 00, which would reject the strategy for the wrong reason.
- `hold_minutes`: 10 to 120.

At the decision bar it trades one contract with the move over the lookback, if that move is at least the threshold. LEAN delivers only regular-hours bars (ending 09:31 onwards; contracts are added without extended hours), so a lookback reaching before the open never trades. About a fifth of settings do that; their Sharpe is undefined and they are never picked.

300 settings run as research trials of one strategy, each recording the spec with that setting's values (`with_parameter_values`). Research sees development data only: the harness holdout for SYN_NQ starts 1 February 2023, after the window. The best defined in-sample Sharpe (first on a tie; `best_setting`) then runs gated as the next trial, under its own setting's spec. Gate 04 requires the spec's values to be the trial's. Gate 06 counts all 300 research trials (0036).

Verification:
- `tests/engine/test_overfit_lean.py` (LEAN): fills match a reference written from the header, in four settings, one of which never trades. Three planted bugs were each caught: the lookback bar off by one, the threshold scaled wrongly, fading instead of following.
- `tests/pipeline/test_exit_harness.py`: settings are whole numbers covering each range at both ends, seeded and distinct; the best is the highest defined Sharpe, first on a tie, even when all lose, and refused if none is defined.
- `tests/pipeline/spec/test_schema.py`: `with_parameter_values` changes only the values, and refuses a missing parameter, one out of range or one that is not a number.

**First full run (5 Dec).** It stopped at overfit research trial 79 of 300 with "no space left on device". Each research trial wrote its own copy of the market data for LEAN, and the run's folder was in `/tmp`, which under WSL is a 16 GB RAM disk, not the main disk. The 79 research trials stay in the harness ledger, the crashed one included (it counts, as every started trial does). Fix: a research trial's folder is deleted once the trial returns (its output is in the bucket and its Sharpe in the ledger; `test_overfit_search_removes_each_research_folder_and_gates_the_best`, which caught the planted bug of skipping the delete), and `make exit-harness` writes to the git-ignored `runs/` folder instead of `/tmp`.

**Part 2 result (6 Dec, at 9716432, 7 h 50 min).** The run's first 79 settings were the crashed run's, with the same code, data and parameters, so research recorded them as reruns of trials 1 to 79 (0036) rather than new trials; settings 80 to 300 were new. Gate 06 counted 301 trials, 259 with a defined Sharpe. The best in-sample setting (entry_minute 237, lookback 25, threshold 8 tenths, hold 87; Sharpe 0.0368 per session) ran gated as trial 301 and was **rejected at gate 06**: DSR 0.075 against 0.95 (expected best Sharpe of 301 trials by luck: 0.073). It passed every earlier gate: 00 (1,445 trades), 02 (p 0.029), 03, 04 (0.75 of neighbours profitable) and 05 (PBO 0.16; walk-forward efficiency 0.22). That is the case the part was built for: the best of many random settings looks good on single-trial tests and on its own 16-configuration grid, and only the trial count exposes it. Gate 05 sees only the grid around the chosen setting, not the 300 searched, so it is not the gate that catches a wide search.

**Part 3: optimiser (built 6 Dec).** The counted optimiser (0037) sweeps the same four-knob rule on another market (seed 1): 4 values per knob, 256 cells, each a research trial. Two settings count as "found by the optimiser", and both run gated, in that order, as the owner's recorded pick (`choose_setting`), each under its own setting's spec: its single best cell, which it never suggests, so this pick is recorded as against the suggestion; and its suggestion, if it makes one. Gate 06 counts the 256 cells and any earlier gated trial.

Verification:
- `tests/pipeline/test_exit_harness.py`, with the sweep stubbed: the best cell is picked and gated first, then the suggestion, each under its own spec; with no suggestion only the best cell is gated; a sweep with no defined Sharpe is refused. Two planted bugs were each caught: the best cell skipped, the cell gated under the unswept spec.
- Smoke run, 6 Dec, throwaway database, 2 values per knob (16 cells), 10 permutations, 26 minutes: the best cell was recorded as picked not suggested and gated as trial 17 (rejected at gate 02). A 2-value grid has no inner cell, so no suggestion was made; the suggestion path is checked by the unit test only until the full run.

First full run (6 Dec): stopped twice by memory before any cell was recorded, so the ledger was untouched. `run_sweep` checked every cell's data before recording and kept each cell's copy of the market tables, about 75 MB each: 19 GB and climbing at 256 cells (a memory log every minute showed it). Fixed in `pipeline/runs.py`: every cell is still checked, but only the first cell's tables are kept. `test_a_sweep_keeps_one_copy_of_the_market_data_in_memory` fails on the old code (5 copies alive) and passes on the new.

**Part 3 result (7 Dec, at 9883f97, 5 h 30 min).** All 256 cells completed; 176 have a defined Sharpe, 47 of them positive. The 80 without are the settings whose lookback reaches before the open and never trade (all 64 at entry_minute 5, and 103 with lookback 120). Both picks were rejected:
- Best cell, picked as not suggested (entry_minute 300, lookback 120, threshold 40 tenths, hold 47; Sharpe 0.0469 per session), gated as trial 257: **rejected at gate 05**, PBO 0.70 against 0.3. It passed 00 (1,254 trades), 02 (p 0.0097), 03 and 04 (every neighbour profitable). It sits at the top edge of three of its four ranges, and its 2x-cost Sharpe and neighbours looked sound; the grid around it is what showed the choice was luck.
- The suggestion (entry_minute 202, lookback 43, threshold 27 tenths, hold 83; Sharpe 0.0098), gated as trial 258: **rejected at gate 02**, p 0.22.

With part 2, the three gate-reaching rejections fell at gates 02, 05 and 06, so each of the gates the A2 test leans on was seen to reject something on its own.

**Part 4: real NQ (built 7 Dec).** `--part real --snapshot <dir>`: on the owner's NQ data at the A1 strategy's real costs (1 tick and $2.25 a side), the random-entry fixture on one seed (`harness-real-random-entry`), then the best of 30 overfit settings searched as research and gated (`harness-real-overfit`). Same window as the synthetic parts, 15 December 2016 to 20 January 2023. Research uses the owner's holdout windows (version 1, NQ from 1 December 2023).

Gated trials read their whole snapshot: LEAN's data, the gates' tables and gate 06's permuted markets. Only research cuts at the holdout. So the real check runs on a snapshot built to end before the holdout (`make snapshot-nq NQ_DATA_END=2023-12-01`; the end is exclusive, so the last session is 30 November 2023), and `real_market` refuses any snapshot whose last session is on or after the root's holdout start. This exposed a gap in the pipeline itself: `run_trial` did not cut at the holdout, so a gated trial on the full NQ snapshot would have read holdout data. Closed by 0043, after the harness had run.

Verification (`tests/pipeline/test_exit_harness.py`): a snapshot whose last session is the holdout's first is refused, so is a root with no window, and one ending the day before is accepted, with real costs in the run parameters; the real specs pay real costs, keep the fixture parameters and hash differently from the synthetic ones (whose hashes are unchanged); the random-entry trial and then the overfit search are run, the search with the owner's holdout. Three planted bugs were each caught: the holdout comparison off by one, the check removed, the random entry run at synthetic costs.

**Part 4 result (7 Dec, at e1f9fc6, 57 minutes).** Snapshot `790a7df9…`, built 7 Dec from the purchased files with `--data-end 2023-12-01`: sessions 7 June 2010 to 30 November 2023, last bar ending 16:59 New York time on 30 November. Every research run recorded `data_until` 30 November 2023.
- Random entry (`harness-real-random-entry`, trial 1): **rejected at gate 02**, p 0.34; gate 00 passed with 1,525 trades.
- Overfit: 30 research trials, 23 with a defined Sharpe. The best (entry_minute 256, lookback 64, threshold 11 tenths, hold 80; Sharpe 0.0581 per session) gated as trial 31: **rejected at gate 05**, PBO 0.84 against 0.3. It passed 00 (1,501 trades), 02 (p 0.0022), 03 at double costs and 04 (0.875 of neighbours profitable). On real NQ, as on the synthetic market, a searched-for setting looked strong on every single-trial test, and the grid around it showed the luck.

**Summary of the exit test, 7 Dec.** 15 gated trials, all rejected with gate 00 passed, none by error: 10 synthetic random-entry seeds at gate 02; the synthetic overfit best of 300 at 06; the optimiser's best cell at 05 and its suggestion at 02; on real NQ, random entry at 02 and the overfit best of 30 at 05.
