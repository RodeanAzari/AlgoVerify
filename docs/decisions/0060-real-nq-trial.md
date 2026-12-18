# 0060 — The owner's real NQ trial, gates 00 to 08

Date: 2026-12-17. Status: accepted (owner, 17 Dec: keep 2010 on and skip the six empty sessions; $100,000 cash; margins 22,000 / 18,000 as placeholders until the owner reads IBKR's; run it while the owner is away). Code: `pipeline/nq_trial.py`, `make nq-trial`.

**Why.** Paper monitoring (0056) needs a trial in the owner's ledger whose gate 08 gives the expected range, and the hand-over (0057) needs the gate results. No real trial of the strategy existed: the A3 exit check used synthetic data and stand-in gates (0049).

**The command.** `make nq-trial STRATEGY=<id> CASH=<dollars> MARGIN="<initial> <maintenance>" [RANGE=30] [CONFIRM=1]`, with `--start` on the module for a later first session. Without `CONFIRM` it prints the plan and writes nothing. With it, it:
- refuses tracked files with uncommitted changes, since the trial records the commit it ran from (`-dirty` otherwise);
- runs `run_trial` in diagnostic mode with thresholds version 3 (published in the owner's ledger), on the development snapshot `nq-databento-20231201`, with gate 00's look-ahead reruns, gate 01's known-answer cases (0050), gate 04's neighbours, gate 05's 50-configuration grid and gate 06's 100 permuted markets: 158 LEAN runs;
- records the trial before it runs (rule 1), counts it as one trial of the strategy (rule 15), never opens the holdout (rule 4), and keeps its results in the owner's results bucket.

Cash and margins have no defaults: they size gate 08's drawdown budget and the margin check, and are the owner's.

**A hole in the history.** A LEAN pass over the whole snapshot with an algorithm that only reads bars (no orders, nothing reported, so not a trial) failed: LEAN could not load six sessions, 12 and 13 June, 23 to 25 September and 31 December 2014. The snapshot has no bars at all on them. Databento's condition file marks the June and September days "degraded"; 31 December 2014 is marked available but has no bars in the purchase, while every other 31 December that was a session has them. A real trial over that window would have failed at once as an engine error and still counted. The plan refuses any window with a session that has no bars, and names them. Filling the days would invent prices; dropping them silently is forbidden.

**The owner's choice: skip them, named.** With `--skip-missing` (`SKIP_MISSING=1`) the trial keeps 2010 on:
- `opening_range_window` names every session of the window with no bar of the root, New York or UTC date, in a new parameter `missing_sessions`, and adds them to `skip`, so the strategy does not trade them, as with early closes. Both are parameters, so the trial's record (ledger and run) names the days.
- `engine/runner.py` accepts LEAN's failed data requests only when every one of them is a file of a declared missing day; any other failure, a missing list or an unreadable line is still an error.
- The same applies wherever the window is derived: gate 09's holdout window, gate 01's cases, the reconciliation rerun (where a session the deployment did not record is now named and skipped instead of failing LEAN).
- Every trial's parameters now carry `missing_sessions`, empty when there are none.

Shown before the real trial: a trial in LEAN on a synthetic six-month history with one session removed, through gates 00 to 08 with fewer grid configurations and permuted markets (`tests/integration/test_missing_sessions_lean.py`), with no gate in error and no fill on the removed day.

**Margins.** 22,000 initial and 18,000 maintenance are the owner's placeholders, recorded with the trial; the owner is reading IBKR's current figure.

**Timing** (measured 17 Dec, one pass from 2 January 2015 with the read-only algorithm): read the snapshot 3 s, convert to LEAN's format 27 s, LEAN 26 s, no failed data requests. 158 passes with the strategy's own logic and the gates' work on top: an estimate of 3 to 4 hours, to be checked against the first runs.

**Verification.** `tests/pipeline/test_nq_trial.py`, 9 tests on a synthetic snapshot: the plan covers the window and counts every LEAN run; data reaching the holdout, a session with no bars, nonsense cash or margins and a range outside 10 to 60 are refused; a later start avoids the hole; uncommitted changes are refused before anything runs. Six planted bugs, each caught. The run itself (`run`) is glue over `run_trial`, which has its own tests; it has not been run end to end on real data.

**The first run, 18 Dec 2026 (hypothetical results on historical data).** Trial 1 of `nq-opening-range`, run `31eff8e9-849c-44f9-9947-127f877f6ff0`, diagnostic, started 00:57 UTC from commit `e6e8a9d`. The six empty sessions loaded as declared. In LEAN the account fell from $100,000 to $21,256.50 by 26 February 2018, below one contract's initial margin of $22,002.25 (with commission); LEAN refused every later order, 1,420 of them, through 30 November 2023. The engine treats orders that never fill as a run that does not follow the strategy's rules, so the trial ended as an error after 80 seconds, with no gate results (rule 5). It is recorded and counts as one trial (rules 1 and 15).

What changed after it, with no further trial:
- The engine names this case: "the account could not cover margin: N orders refused from <date>", instead of listing every order id (the recorded error of trial 1 keeps the long list; the ledger is not edited).
- `make nq-trial` prints that the trial is recorded and ended in error, instead of a traceback.

Not done: a second trial with more stated capital. It would be trial 2 of the strategy and raise gate 06's bar, and choosing the capital after seeing this outcome is the owner's decision.
