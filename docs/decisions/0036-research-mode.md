# 0036 — Research mode: counted research runs on development data

Date: 2026-12-03. Status: accepted (owner, 3 Dec: the holdout date, how gated runs count, and notebooks later; the rest technical). Code: `pipeline/runs.py` (`run_exploration`, `sharpes_by_trial`), `pipeline/research.py`, `pipeline/holdout.py`, `pipeline/holdout_windows/1.json`, `pipeline/stats/deflated_sharpe.py` (`required_sharpe`), migration `0006_exploration_run.py`. Rules: docs/12, "Research mode".

**Owner's choices.**
- **Holdout window (closes the docs/10 question):** the most recent three years. For NQ, from 1 December 2023 (history bought 1 Dec 2026). Stored per root in versioned config `holdout_windows/1.json`; a change is a new version. Research runs and every gate before 09 must never see data from that date on. Gate 09 (phase A3) uses the same date.
- **A gated run is always a new trial,** even with the same code, parameters and data as an earlier research run. Rerun dedupe applies only among research runs. This is the conservative choice: gate 06's bar rises slightly.
- **Notebooks (`notebook_session`) wait** until the owner asks for them.

**Technical choices.**
- A research run is one backtest with the strategy's stated costs, no gates. It is futures only, the owner's market. Its `runs` row has mode `research` (`Mode.RESEARCH`, which `run_gates` refuses). Its opening ledger record is `exploration_run`, written with the `runs` row before the engine starts, in place of `trial_started`. It closes like a trial (`run_finished` with a result hash and a `trial_sharpes` row, `run_finished` with an error, or `run_cancelled`).
- **Development data only.** LEAN's data is the snapshot cut at the close of the root's last session before its holdout start, the same cut as gate 00's look-ahead reruns. That session is recorded as `runs.data_until`. A window whose `end` parameter is after it is refused before anything is recorded. So is a root with no holdout window, or one where every session is holdout.
- **Dedupe.** A research run of the same strategy with the same code hash, parameters (JSON equality, key order ignored), snapshot and `data_until` as an earlier research run is a rerun. It still runs and is recorded, with its own run id and `exploration_run` record. It keeps the original's trial number and names the original in `runs.rerun_of`, never another rerun. The trial count is `trial_started` records plus distinct trial numbers among `exploration_run` records. A retry of a crashed run is therefore a rerun, not a new trial. The seed is not part of the key, since a backtest draws nothing. A changed holdout cut is a new trial.
- **Schema.** Trial numbers stay unique per strategy among runs that are not reruns: a partial unique index replaces the old constraint. A rerun must reference a run in the same workspace and must be a research run. The opening payload carries `data_until` and `rerun_of` only when set, so earlier runs' payload hashes are unchanged.
- **Gate 06 counts research.** A gated trial's N includes research trials. Its V uses one Sharpe per trial: the original run's, or the earliest rerun's if the original has none.
- **Required Sharpe** (`pipeline/research.py`) is the smallest per-period Sharpe at which the strategy's next gated trial, number trials + 1, would reach gate 06's mark. It uses gate 06's V rule (decision 0015, now the shared `sharpe_variance`) over every trial's Sharpe, this run's included. T, skewness and kurtosis come from this run, standing in for the next trial's. `required_sharpe` inverts eq. (2) in closed form: the smallest root above SR₀ of a quadratic. With very short samples and fat tails the mark can be out of reach (None), or reachable only over a bounded range of Sharpe; then the value is where that range starts. It is shown annualised by √252.
- Research statistics: Sharpe, net P&L from the `cash` parameter, maximum drawdown of session-close equity (the cash as first peak, as a share of the peak), fills, the trial count and the required Sharpe. They are computed from the recorded run, after it closes.

**Verification.** `tests/integration/test_research.py`:
- The record is committed before the engine starts. The payload commits to the data cut.
- LEAN's newest bar date is the last development session.
- Windows reaching the holdout, roots without a window, and all-holdout data are refused with nothing recorded.
- Reruns versus changes of parameters, code and holdout cut. A retry after a crash is a rerun.
- Errored and cancelled runs count, and only the type of an unexpected error is recorded.
- Concurrent identical runs make one trial.
- Research and gated trials share one count, and a rerun with a different result adds no Sharpe.
- Statistics are checked by hand. Database constraints are checked, including another workspace.
- A LEAN-marked research run.

`tests/pipeline/stats/test_deflated_sharpe.py`: the required Sharpe is checked by hand for normal returns, inverts the paper's example, and is the smallest Sharpe that reaches the mark (property test). Two edge cases are covered: a mark out of reach, and a mark reached only over a range. Seventeen bugs were injected and all were caught. One mutant first survived. It exposed a real error: the mark is reachable over a range when the quadratic's leading coefficient is negative. That error is fixed, with a test.

**Consequences.** The holdout date now binds every later use of NQ. There is no owner ledger database yet (`make sample-nq-research` uses the sample database), so research on real NQ needs one. That is a question for the owner.
