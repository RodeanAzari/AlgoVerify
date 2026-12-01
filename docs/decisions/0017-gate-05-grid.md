# 0017 — Gate 05: configuration grid, blocks, and runs that are not trials

Date: 2026-12-01. Status: accepted (owner, 30 Nov–1 Dec). Code: `pipeline/gates/grid.py`, `pipeline/runs.py`, `pipeline/gates/overfitting.py`.

**Context.** PBO (decision 0016) needs N configurations of the strategy over the same dates. The spec declares a range per parameter but no grid.

**Choices (owner).**
- **Source.** The pipeline runs a grid built from each parameter's declared range. It is computable on a user's first trial and the same rule for everyone. It measures the grid, not the user's own search; the user's search is what gate 06 counts.
- **Grid runs are not trials.** Gate 04's neighbour runs and gate 05's grid runs test a trial; they are part of it. Each is logged as a `robustness_run` ledger record tied to the trial, with the hash of its parameters and result. The trial count, and so gate 06's N, stays the user's own attempts. Counting them would add about 50 trials per submission and make gate 06 fail nearly everything.
- **Grid shape.** p = number of parameters; k = floor(50^(1/p)) evenly spaced values per parameter including both ends: 50 values for one parameter, 7 each for two (49), 3 for three (27), 2 for four or five (16 or 32). For six or more, 50 distinct points sampled from the 2^p corners with the run's seed. Integer parameters (integer range ends) use distinct rounded values, so N can be smaller on a narrow range; the gate records N.
- **Blocks.** S = 16, the paper's recommendation. When the number of daily returns is not a multiple of 16, the oldest (at most 15) are left out and the count is recorded in the gate's details.

**Consequences.** Each submission runs about 50 extra backtests, so a full run costs roughly 50 times the compute of one backtest; nothing else in the product depends on that number. Grid runs are recorded in the run's closing transaction with its gate results, all or nothing; if the run errors, the trial still counts through `trial_started`. Changing the grid rule or S changes verdicts, so it is a new decision and a new thresholds version.
