# Validation pipeline

AlgoVerify is a full strategy testing engine. The gates are how its tests are organised and judged.

Tests run as ordered gates, cheapest first. A strategy's verdict is the first gate it fails. This saves compute and removes the temptation to excuse one bad score because nine others look fine.

## The test battery, by gate

| Test type | Gate |
|---|---|
| Data integrity: look-ahead, survivorship, point-in-time checks | 00 |
| Known-answer tests on synthetic price series; two independent builds compared | 01 |
| Historical backtest with realistic costs; benchmark and buy-and-hold comparison | 02 |
| Monte Carlo random-entry test; factor regression | 02 |
| Transaction cost, slippage and execution-delay sensitivity; break-even cost | 03 |
| Parameter sensitivity across neighbouring values; Monte Carlo noise injection; session shift | 04 |
| Out-of-sample test; walk-forward analysis; purged and combinatorial cross-validation; probability of overfitting | 05 |
| Deflated and Probabilistic Sharpe; Monte Carlo permutation test; multiple-testing correction | 06 |
| Regime analysis; named crisis-period stress tests; related markets and neighbouring timeframes | 07 |
| Monte Carlo trade resampling for drawdown range; risk of ruin; position sizing; capacity | 08 |
| Final locked holdout | 09 |
| Replication on a second engine; statistics recomputed; correlation with existing strategies | 10 |
| Paper trading and live monitoring against the expected range | 11 |

## Two run modes

- **Standard run.** Stops at the first failed gate. Later gates show `not_run`.
- **Diagnostic run.** Runs every test through gate 08 and reports all of them, so the user sees the whole picture of a failing strategy. The verdict is still the first failed gate. Results after that gate are labelled "diagnostic, after rejection". A diagnostic run never opens the holdout and never produces a verified report. It counts as one trial, the same as a standard run, and uses more of the run allowance.

Both modes use the same code for each gate. The mode only decides whether the runner continues after a failure.

## The gates

Pass marks below are the illustrative values used in the designs. The owner's marks for gates 00 to 08 are in `decisions/0010-pass-marks.md`. They live in the thresholds config, never in code.

| # | Gate | What runs | Statistic | Illustrative mark | Stops if |
|---|---|---|---|---|---|
| 00 | Data and spec audit | Look-ahead, survivorship and point-in-time checks | Independent trades | >= 300 | There are too few trades to judge, or data is missing |
| 01 | Fidelity | Trade log against the approved spec; second independent build | Trade-list match, build A / B | 100% | The build does not trade as the spec says |
| 02 | Baseline | Backtest with realistic costs against random entries with the same holding period. Factor check. | p-value vs random entries | <= 0.05 | It is no better than random entries |
| 03 | Cost stress | Costs at 2x and 3x; entries and exits delayed one bar; break-even cost | Sharpe at 2x cost | > 0 | The edge is gone at double cost |
| 04 | Parameter robustness | Neighbouring parameter values; small noise added to prices | Profitable neighbours | >= 70% | It is profitable only at a narrow peak |
| 05 | Out-of-sample structure | Walk-forward; purged and combinatorial cross-validation | Probability of backtest overfitting | <= 0.50 | Out-of-sample results collapse |
| 06 | Significance | Deflated Sharpe using the ledger's trial count; permutation test | Deflated Sharpe | >= 0.95 | The result is within chance for that many trials |
| 07 | Regimes and stress | Results by regime, in named crisis periods, on related markets | Largest one-year share of profit | <= 50% | One year carries the result |
| 08 | Risk sizing | Bootstrapped drawdown range at a stated size. Capacity estimate. | Drawdown, 5th to 95th percentile | Reported | Never. This gate reports. |
| 09 | Locked holdout | One run on data nothing else has touched | Share of resampled development windows with a lower Sharpe than the holdout's (`decisions/0047-gate-09.md`) | >= 0.05: not below the 5th percentile of the range gate 08's method predicts; above the 95th is reported | The holdout Sharpe is below that range |
| 10 | Second-engine check | Whole run repeated on a second engine; statistics recomputed | Trade-list match across engines | >= 99.5% | The engines disagree |
| 11 | Incubation | Paper trading, then live monitoring, against the expected range | Live result vs expected range | Inside range | Live results leave the range |

Trade-log audits run gates 03, 06 and 08 only.

Gate 00 also checks at least five full calendar years of data and a look-ahead rerun; a gate passes only if its statistic and every check in its config pass (`decisions/0029-gate-00.md`).

Gate 01 for the owner's hand-written strategies runs known-answer tests: the trial's code is run in the engine on short hand-shaped price cases, and its trades must match the trades worked out by hand from the strategy's rules, exactly (`decisions/0050-gate-01-known-answers.md`). The second independent build remains gate 01 for customers' generated code.

Gate 05's PBO combinations are purged with an embargo, and an anchored walk-forward over the same grid is reported beside it with no mark (`decisions/0032-gate-05-futures.md`).

Gate 06 reports a Monte Carlo permutation test beside the Deflated Sharpe for futures trials, with no mark: the trial rerun on 100 permuted markets (`decisions/0033-gate-06-permutation-test.md`).

Gate 07 on futures reports named crisis periods (versioned config `pipeline/gates/crises/`) and volatility-tercile regimes beside the year share; a window that lost money fails with a share of 1. Related markets and neighbouring timeframes are not built yet (`decisions/0034-gate-07-futures.md`).

Gate 08 on futures reports the drawdown range from 10,000 resampled session-P&L paths, the risk of ruin (half the cash), the contracts that keep the 95th-percentile drawdown within 20% of the cash, and a square-root-impact capacity; its settings are versioned config in `pipeline/gates/risk_config/` (`decisions/0035-gate-08-futures.md`).

Options strategies use the same gates with different data, simulator settings and statistics. `11-options.md` lists every difference.

## Two reported statistics added on 10 November

- **Factor check (gate 02).** Regress strategy returns on the market and standard factors. Report the share of return explained and the remaining alpha with its t-statistic. Reported without a pass mark until there is data to calibrate one. Check the licence of any factor dataset before use; if unclear, compute factors from licensed price data.
- **Capacity estimate (gate 08).** Estimate the capital at which market impact removes the edge, from position sizes against traded volume. State the impact model and its assumptions in the result.

## Added on 11 November

- **Futures in trade logs.** The trade-log audit accepts futures trades. Each trade needs the contract, its multiplier and its tick size, from an import preset or from the user. Costs are a commission per contract plus slippage in ticks, and gate 03 multiplies both. Returns need a stated account size or margin basis; print the basis on the report.
- **Prop-firm challenge simulation.** An optional report on a trade-log audit. It is not a gate and has no pass mark. It reuses gate 08's resampling: many reordered trade sequences are run against one firm's published rule set (profit target, daily loss limit, maximum or trailing drawdown, minimum trading days, time limit). It reports the share of sequences that pass, the median days to pass, and the rule that ends most failures.
- **Platform trade list as a fidelity check.** For a strategy translated from Pine Script, NinjaScript or EasyLanguage, gate 01 also compares the build's trades with the trade list the user exported from their platform, over the same dates. Data, fills and session times differ between platforms, so this match rate is reported without a pass mark until there is data to calibrate one. The second independent build remains the pass mark.

- **Parameter count (gate 00).** Report the number of free parameters in the spec and the independent trades per parameter. Reported without a pass mark until there is data to calibrate one. For a trade log the user declares the count, and the report labels it self-declared.
- **Live reconciliation (gate 11).** For a monitored strategy that ran on the full pipeline, rerun the same build over the live dates and compare it with the broker's fills, trade by trade: matched, missed and extra trades, and the price difference on matched ones. Report it beside the expected-range check. A weak rerun means the edge is fading; a sound rerun with different fills means execution differs from the simulation. The rerun writes `reconciliation_run` to the ledger and is not a trial, because nothing about the strategy changed. It is refused if the code hash differs from the monitored run. Trade-log monitors have no code to rerun and skip this.

Rules for the prop-firm simulation:

- Rule sets are versioned config, each with its source page and the date it was read. A run records the version it used.
- Resampling assumes trades are independent. Say so on the report. Resample by trading day, not by trade, when a day holds several trades.
- A trade log holds entries and exits only. A rule that depends on swings inside a trade, such as an intraday trailing drawdown, can only be approximated. Label the result approximate, or decline to model that rule.
- The result describes the uploaded trades under the stated rules. It is not a forecast for the user. Wording is in `09-compliance-and-copy.md`.

## Three rules

1. **Pass marks are set before the run.** Each lives in a versioned config. A run keeps the version it started with.
2. **Not every test fits every strategy.** The spec declares which gates apply and why, before results exist. A gate marked not applicable shows as such; it is never shown as passed.
3. **Rejections are kept.** Failed trials are the denominator for gate 06.

## Thresholds config

```yaml
version: 3
published_at: 2027-01-15
gates:
  "00": {statistic: independent_trades, op: ">=", mark: 300}
  "03": {statistic: sharpe_at_2x_cost, op: ">", mark: 0}
  "06": {statistic: deflated_sharpe, op: ">=", mark: 0.95}
  "08": {statistic: drawdown_p05_p95, op: report}
```

- A gate may list further `checks`, each `{statistic, op, mark}`, judged like the gate's own statistic (decision 0029).
- Published versions are immutable. A change creates a new version and a `threshold_change` ledger event.
- Publishing writes `threshold_change` committing to the version's content, once per workspace; a run on a published version its ledger has not published, or whose file changed since, is refused before it is recorded (`decisions/0044-publishing-thresholds.md`).
- A gate returns a structured result: `value`, `mark`, `op`, `result`, `details`, `thresholds_version`.
- `result` is one of `pass`, `fail`, `error`, `reported`, `not_run`, `not_applicable`. An exception inside a gate becomes `error` and stops the run.

## Trial accounting

- A trial is any spec, variant or parameter set that is run. Changing one parameter is a new trial.
- The count belongs to the strategy (the family). The workspace total is also shown.
- The `trial_started` record is written before the run. Cancelled, crashed and errored runs count.
- Drafts that never run are not trials.
- A research run counts as one trial. Every combination in a parameter sweep counts as one trial. A rerun with the same code hash, parameters and data snapshot does not count again. Rules are in `12-owner-first.md`; dedupe applies among research runs only, and research trials count in gate 06's N and V (`decisions/0036-research-mode.md`). A sweep cell is always a new trial, recorded with the sweep before any cell runs (`decisions/0037-counted-optimiser.md`).
- Runs the pipeline makes to test a trial are not trials: gate 04's neighbouring values and gate 05's configuration grid. Each is logged as a `robustness_run` ledger record tied to the trial (`decisions/0017-gate-05-grid.md`, reconfirmed in 0020). They are made only when their gate is reached, so a standard run that stops earlier never makes them (`decisions/0041-lazy-robustness-runs.md`). A sweep the owner runs to choose parameters is not this: every one of its combinations counts.
- For trade logs the user declares how many versions they tried. The report labels the count "self-declared" everywhere it appears.
- The report states that the count covers runs on AlgoVerify only.

## The ledger

Append-only and hash-chained. It stores hashes and metadata, never strategy content, so content can be erased later without breaking the chain.

| Field | Meaning |
|---|---|
| `seq` | Per-workspace sequence number |
| `kind` | `trial_started`, `gate_result`, `run_finished`, `run_cancelled`, `holdout_read`, `threshold_change`, `report_published`, `content_erased`, `reconciliation_run`, `robustness_run`, `exploration_run`, `sweep_started`, `sweep_choice`, `notebook_session`, `deployment_started`, `deployment_stopped`, `kill_switch`, `live_override` |
| `strategy_id`, `trial_number`, `run_id` | What the event is about |
| `payload_hash` | SHA-256 of the canonical JSON payload |
| `spec_hash`, `code_hash`, `data_snapshot_id`, `thresholds_version`, `engine_version`, `seed` | Reproducibility inputs |
| `created_at` | Server time, UTC |
| `prev_hash` | Hash of the previous record in this workspace |
| `hash` | SHA-256 of `prev_hash` plus the canonical record |

- The application database role has INSERT and SELECT on this table and nothing else.
- A scheduled job re-computes the chain and alerts on any mismatch. The "Check the chain" button runs the same code.
- Canonical JSON means sorted keys, no insignificant whitespace, UTF-8. Write it once and test it with fixed vectors.
- Deleting a strategy erases its content and writes `content_erased`. The trial count and hashes remain.

## The holdout lock

- The holdout is the most recent slice of history, cut by date and stored apart from everything else. Its start per market is versioned config, `pipeline/holdout_windows/` (NQ: 1 December 2023, `decisions/0036-research-mode.md`; MNQ, whose snapshot is NQ prices, from the same day, `decisions/0070-mnq.md`; BTC, MBT, ETH, MET, 6E and 6J from 1 December 2024, `decisions/0074-crypto-and-fx-futures.md`).
- Research runs and gated trials (gates 00 to 08 and every run they make) see only data before it: their data is cut at the close of the root's last session before the start, recorded as `runs.data_until` (`decisions/0043-gated-trials-cut-at-holdout.md`).
- Locally it is one folder, the holdout store (`ALGOVERIFY_HOLDOUT_DIR`, default `~/algoverify-data/holdout`). The snapshot reader refuses anything in it, and data reaching a holdout can be written nowhere else (`decisions/0045-holdout-store.md`). A micro (MNQ, MBT, MET) has no copy of its own: gate 09 derives it from its full-size contract's copy, by the rule its development snapshot was built with, and refuses before the read if the two holdouts start on different days (0074).
- Only `holdout-runner` can mount it, and only for a run whose gates 00 to 08 all show `pass` or `reported`.
- One read per strategy. The read writes `holdout_read` before the data is mounted. A read is refused for a strategy id or code hash that has read before, for anything but a completed standard trial judged by published marks, and unless each of gates 00 to 08 shows `pass` or `reported` (`decisions/0046-one-holdout-read.md`).
- After a read, further trials of that strategy can never claim an unread holdout. The report shows the read date.

## Statistics

Implement from the original papers, not from memory or a blog post, and cite the paper in the docstring.

- Deflated Sharpe Ratio and Probabilistic Sharpe Ratio: Bailey and Lopez de Prado (2014).
- Probability of backtest overfitting and combinatorially symmetric cross-validation: Bailey, Borwein, Lopez de Prado and Zhu (2017).
- Purged and embargoed cross-validation: Lopez de Prado, *Advances in Financial Machine Learning* (2018).
- Multiple-testing thresholds: Harvey, Liu and Zhu (2016).

Each has a test that reproduces a worked example from its source. Where the trade-log path lacks an input a formula needs, such as the variance of Sharpe ratios across trials, use a documented conservative assumption and print it on the report.

## Tests the pipeline must always pass

- A random-entry strategy is rejected on every seed tried.
- A deliberately overfit strategy (best of several hundred random parameter sets) is rejected.
- A strategy with look-ahead planted in it is caught at gate 00 or 01.
- The same run repeated from its recorded inputs gives the same gate values.
- A hand-coded textbook strategy produces the trade list worked out by hand on a small synthetic series.
- A prop-firm simulation on a trade list built so that every sequence passes reports 100%, and on one built so that none can pass reports 0%.
