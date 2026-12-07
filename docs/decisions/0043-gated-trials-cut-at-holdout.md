# 0043 — Gated futures trials are cut at the holdout

Date: 2026-12-07. Status: accepted (owner, 7 Dec: "yes go for it" to closing the gap before A3). Code: `pipeline/runs.py` (`_futures_data`, `run_trial`), callers in `pipeline/futures_trial.py` and `pipeline/exit_harness.py`.

**The gap.** Research runs cut their LEAN data at the holdout (0036). Gated trials did not: `run_trial` gave LEAN the whole snapshot, and the gates' tables, gate 00's look-ahead reruns and gate 06's permuted markets were all built from the whole snapshot. A gated trial on the full NQ snapshot would have read data from 1 December 2023 on, breaking CLAUDE.md rule 6 even with a backtest window that ended earlier. Found 7 Dec while building the exit harness's real-data check (0042, part 4); no gated trial had yet run on real data after the holdout was set, so nothing in any ledger read it.

**Decision.**
- `_futures_data` takes the holdout windows. It cuts the snapshot's tables once, before anything is built from them: bars that start at or after the close of the root's last session before its holdout are dropped, and so are the sessions after it. Every run of the trial and every gate then sees development data only.
- `run_trial` needs the holdout windows for every futures trial and refuses one without them, before anything is recorded. A window whose `end` is after the last development session is refused the same way.
- The last session kept is recorded as `runs.data_until`, as research runs record it. It enters the opening record's payload only when set, so earlier records keep their hashes. Research's rerun lookup matches research runs only, so a gated trial is never taken for one.
- Equity trials are unchanged: no equity root has a holdout window (Track B).
- Gate 09 (phase A3) will be the only code that reads the holdout, through its own path.

**Verification** (`tests/integration/test_futures_trial.py`): with a holdout two sessions before the end of the data, the latest bar given to LEAN in every run (the trial, both look-ahead reruns, a neighbour, a grid run and two permuted markets) starts before the cut, while the main run still gets every development bar; the gates' tables end at the last development session; `data_until` is recorded. A window reaching the holdout, and a futures trial with no holdout windows, are refused with nothing recorded. Planted bugs each caught: no cut, the sessions table left uncut, a cut that lets the next session in, and a loosened window check.
