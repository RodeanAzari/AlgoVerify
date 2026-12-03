# 0031 — Gate 04: neighbouring parameter values, 10% of the range

Date: 2026-12-02. Status: accepted (owner, 2 Dec: the step; price noise and session shift deferred; the rest technical). Code: `pipeline/gates/neighbours.py`, `pipeline/runs.py` (`neighbours=`), `pipeline/gates/futures.py`. Mark: decision 0010 (profitable neighbours >= 70%).

**Context.** Decision 0010 defined a neighbour as "each parameter one step either way on its declared grid". Gate 05's grid step depends on the number of parameters (0017): 1/49 of the range for one parameter, the whole range for four or five. That makes gate 04 a near-copy test in one case and an extremes test in the other.

**Owner's choices.**
- **Step:** 10% of the parameter's declared range, either way, the others held at their chosen values: up to two neighbours per parameter, the same distance whatever the parameter count. This replaces 0010's "on its declared grid"; the mark is unchanged.
- **Price noise and session shift** (docs/03, no mark) are deferred until the remaining gates are built and the owner has run real strategies.

**Technical choices.**
- An integer parameter (value and both range ends integers) moves a whole number of units: the step rounded half up, at least 1. A neighbour outside the declared range is dropped, not clipped, so a value at a range end has one neighbour. Exact Decimal arithmetic; values formatted as gate 05's grid formats them.
- The neighbour's parameters are the trial's with that one parameter replaced; the trial's value must equal the spec's, or the sets are refused.
- **Profitable:** final session-close equity above the run's `cash` parameter (net of costs, 0010). Breaking even is not profitable.
- **Runs:** each neighbour is a LEAN backtest on the trial's data after the gate 05 grid, equity reduced to session closes, logged as a `robustness_run` with `purpose: gate_04_neighbour` (0017: part of the trial, not a trial). A failed neighbour run makes the run an error after the finished ones are logged. No neighbours (no declared parameter, or none can move) is a gate error.
- **Details:** neighbour and profitable counts and the step fraction. No parameter names or values (strategy content, rule 9).

**Found on the way, not changed.** Gate 05's grid (0017) treats a parameter as integer when both range ends are integers, whatever its value. The spec turns 2.0 into 2, so a decimal parameter declared as [1, 2.0] is gridded as integers {1, 2}. Changing that changes gate 05 verdicts, so it was left for the owner, who chose to fix it (0032).

**Sample strategy.** The A1 opening-range strategy now declares `range_minutes` (30, range 10 to 60), in the LEAN algorithm and the reference, which agree fill for fill at 15 and 30. Its neighbours are 25 and 35.

**Verification.** `tests/pipeline/gates/test_neighbours.py` (steps by hand for integer and decimal parameters, range ends, rounding 2.5 up and 2.4 down, the minimum unit, a value that is not the trial's; the share with break-even not profitable; 7 of 10 passes and 6 of 10 fails the mark; four kinds of unmeasurable input are errors). `tests/integration/test_futures_trial.py`: neighbours run on the same LEAN data, are passed to the gates and logged, and a failed one is an error. Ten injected bugs, each caught: the step at 5%, no minimum unit, half-even rounding, range ends excluded, break-even counted as profit, unsorted names, the value check removed, neighbours run with the trial's own parameters, neighbours missing from the error path, and the wrong purpose in the ledger.
