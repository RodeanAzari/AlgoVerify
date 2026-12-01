# 0015 — Trial history for gate 06: N and the variance of Sharpe across trials

Date: 2026-11-30. Status: accepted (owner chose the variance rule; the rest technical). Code: `pipeline/runs.py` (`TrialHistory`, `trial_sharpe`), migration `0004_trial_sharpes.py`.

**Context.** The Deflated Sharpe (decision 0014) needs N, the number of trials, and V, the variance of Sharpe across them. Rejected trials must count (docs/03, "Rejections are kept"), so V cannot come from gate 06's own past results, which exist only for trials that reached gate 06. A run kept only the hash of its equity curve.

**Choices.**
- N is the trial's own number: every `trial_started` for the strategy before it, crashed and cancelled runs included, plus itself. It is fixed when the trial starts, so the value is stable for the run.
- Every completed backtest gets a `trial_sharpes` row (per-period Sharpe of its session-close equity, decisions 0013 and 0018, and the number of returns), whichever gate it stopped at. Sharpe is null when undefined. The row is written in the `run_finished` transaction. A run that errored or crashed has no row; it still counts in N.
- `run_trial` passes the gate builder a `TrialHistory`: N and the defined Sharpes of the strategy's earlier trials plus this one, in trial order, from this workspace only.
- **V (owner, 30 Nov):** the sample variance of those Sharpes, never below 1/T, where T is this trial's number of returns. 1/T is the sampling variance of a Sharpe estimate when the true Sharpe is zero (Lo, 2002), so variation across zero-skill trials of this length is at least that much by chance. With one trial N = 1 and the bar is zero whatever V is.
- Sharpe is stored as the exact decimal of the float's shortest representation, so it reads back bit for bit.

**Consequences.** Concurrent trials of one strategy see only trials numbered below them that had finished; gate 06's details record N and V used, so each result can be audited. The floor and the variance rule change verdicts, so changing either is a new decision and a new thresholds version, as for decision 0013.
