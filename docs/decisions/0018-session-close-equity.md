# 0018 — One equity value per exchange session

Date: 2026-12-01. Status: accepted (technical; owner agreed to fix it before gate 02). Code: `engine/runner.py` (`session_closes`), `pipeline/runs.py`.

**Context.** Every return statistic counts periods: Sharpe and its annualisation (0013), gate 06's T and its 1/T floor (0015), gate 05's blocks (0016). LEAN's "daily" equity chart is not one point per session. Observed on 1 Dec 2026 in the pinned image: a sample at midnight New York on every calendar day, weekends and holidays included, which repeats the previous value, plus a sample at 16:00 New York on each session where data arrived. Over about 85 sessions it gave 181 points. Treating each sample as a period added zero returns on weekends and roughly halved every per-period Sharpe. Tests had not caught this because they built equity by hand with one point per day.

**Observations behind the rule.** Each sample is the state after everything before it. The 16:00 sample equals the session's close marked by hand. The next midnight sample equals it on every session checked (1,962 in two runs). A cash dividend appears in the ex-date's 16:00 sample, not at midnight. On a delisted stock's last session there is no 16:00 sample. The sale at the last close appears in the next midnight sample, and a single-stock backtest ends there.

**Choice.**
- `run_trial` passes every backtest's output, grid runs included, through `session_closes` before anything reads it. A session's close is the latest sample after its own midnight, up to and including the next midnight (New York time). Each close is stamped 16:00 New York on its session.
- The series runs from the first exchange session that has a sample to the last. The first sample, at the start's midnight, gives the previous session's close the starting cash; that is the base of the first return. Samples on non-session days are ignored, since they repeat the last close.
- A session inside that range with no sample is an `EngineError`, never filled: a gap would become a two-session return.
- `parse_results` still returns LEAN's raw samples. The conversion needs the snapshot's calendar, which the parser does not have.

**Consequences.** `RunOutput.equity` after `run_trial` holds one value per session, and `result_hash` covers that series. Nothing real has been run yet, so no stored verdict changes. The LEAN known-answer test now checks every session's close against `engine/reference.py`, not just the final equity. If a LEAN upgrade changes how it samples, those tests fail.

**Futures (1 December 2026, phase A1).** CME sessions run 18:00 to 17:00 New York, so a midnight sample can already belong to the next session. `engine.runner.futures_session_closes` takes each session's close from the snapshot and uses the last sample after the previous session's close and at or before its own, stamped at that close. Observed in LEAN for a minute-data NQ run: a sample every 14 minutes from 09:31 to 16:59, one at midnight each calendar day, and a 17:00 sample on the last day. Checked on that run (one close per session, the last equal to final equity) and by five tests; five injected bugs were caught.

