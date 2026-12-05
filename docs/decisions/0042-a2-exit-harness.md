# 0042 — The A2 exit harness

Date: 2026-12-05. Status: in progress (part 1 of 4 built). Owner, 4 Dec: synthetic data for every seed, then one check on real NQ development data; 10 random-entry seeds; the overfit strategy is the best of 300 random parameter sets; harness trials in their own database. Code: `pipeline/exit_harness.py`, `engine/algorithms/nq_random_entry`, `make exit-harness`.

**What it proves.** The A2 exit test (docs/12): random-entry and deliberately overfit strategies are rejected every time, including ones found by the optimiser.

**Rules.**
- Synthetic NQ-shaped data (0022), where nothing has an edge by construction. Backtest window 15 Dec 2016 to 20 Jan 2023: six full calendar years, so gate 00 passes on data length.
- Standard mode, as the owner's trials run. The extra runs are made only when a gate is reached (0041).
- A rejection counts only if gate 00 passed and a later gate failed on its mark (`judge_rejection`). A gate 00 failure, a gate error or no failure at all makes the harness fail.
- Trials go to `algoverify_harness` and its bucket `algoverify-harness-outputs`, never the owner's ledger. Every harness run adds trials there.

**Part 1: random entry (built 5 Dec).** `nq_random_entry`: each session, a direction (even odds) and an entry minute (09:35 to 15:00) drawn from `random.Random("<entry_seed>:<date>")`. One contract, closed after `hold_minutes` (60, range 10 to 120) or at 15:45. Drawing per session means a look-ahead rerun cut short makes the same choices, and `hold_minutes` changes no draw. Each seed is its own strategy on its own synthetic market (data seed = entry seed). Costs and roll are the A1 strategy's.

Verification:
- `tests/engine/test_random_entry_lean.py` (LEAN): fills match a reference written from the header's rule, fill for fill (time, side, price), at hold 30 and 120 and on two seeds. Three planted bugs in the algorithm were each caught: exit one bar late, entry one bar late, direction flipped.
- `tests/pipeline/test_exit_harness.py`: what counts as a rejection, in seven cases. Two planted bugs were each caught: the gate 00 check skipped, an error counted as a rejection.

Result, 5 Dec, 10 seeds, 22 minutes: every seed was rejected at gate 02. Gate 00 passed with 1,522 to 1,525 independent trades, and gate 02's p ranged from 0.08 to 0.98 (mark 0.05). No seed reached gates 03 to 08. Gate 02 alone passes a no-edge strategy about 5% of the time (0019), so about 1 seed in 20 is expected to get past it; gates 03 to 08 must then reject it. The overfit and optimiser parts exercise those gates directly.

**Still to build.** Part 2, overfit: best in-sample of 300 random parameter sets, each a counted research trial, then gated. Part 3: the optimiser's best cell, picked against its suggestion, then gated. Part 4: one confirmation on real NQ development data.
