# 0056 — Monitoring a strategy's paper or live results against the expected range

Date: 2026-12-17. Status: built (A4 step 4a). Code: `live/monitor.py`, `live/monitor_config/1.json`, `deployments_of` in `live/ledger.py`, `make monitor`.

Gate 11 compares live results with the range the audit predicted (docs/03). This step measures that, for the owner's deployments, and alerts. It passes and fails nothing: what counts as leaving the range, and for how long, is a threshold, so it lives in versioned config and is the owner's to set (step 5).

**What is compared.**
- The trial the owner names (`TRIAL=<run id>`) gives the range. It must have a gate 08 result of `reported` (or `pass`, should gate 08 ever get a mark), not `error` or `not_run`, and its development equity must be in the results store (0038).
- The live side is every deployment of that trial's strategy with the same code hash, the same strategy parameters and the same broker (`ibkr-paper` by default). Deployments that differ are listed in the report as not counted. Two deployments that cover the same session are refused.
- Live session P&L is computed from the record alone (0052): for each New York trading date, the sum over the broker's executions of minus quantity times price times the multiplier, less their commissions. The strategy is flat at 15:45, so each session stands alone. An execution with no commission report, or a conflicting duplicate execution, is an error, never counted as zero. A position still open at the end of a session is an error, except for the latest session of a deployment that is still running, which is left out as in progress.
- A session counts if its record has bars from 09:30 to 15:45 on the held contract (0055's full session), or if it has executions. Full sessions with no trade count as zero, as the development equity's flat sessions do. Early closes are not full sessions, so live has a few fewer zero sessions than development: a small bias, accepted.
- The expected range is gate 08's method (0035): the trial's development session P&L, resampled with replacement into `n_paths` paths as long as the live series, seeded from the trial's seed on its own stream (`[seed, 11]`). On each live session k the range is the configured lower and upper percentiles of the paths' cumulative P&L at k, with the median. The live position is the share of paths strictly below the live cumulative P&L at k.
- Dollars, not returns: the trial and the deployment both trade one contract, but the account's cash is not the trial's, so a return on the trial's cash would be a made-up number.

**Alert.** A session is outside when the live cumulative P&L is below the lower or above the upper bound. When the latest `alert_after_sessions` sessions in a row are outside, the command sends the desktop alert (the runner's), naming the strategy id and the count only (rule 9). Above the range alerts too: a live result far better than the backtest also means the two disagree.

**Config version 1** (`live/monitor_config/1.json`): 10,000 paths, 5th and 95th percentiles, alert after 5 sessions: the design's illustrative values, with `set_by_owner: false`. Every report records the config version and hash.

**Output.** `runs/live/monitoring/<trial>/report.json`, on this machine only (it holds P&L). The command prints counts, the status and the report's path. Exit 0 inside or too few sessions, 1 on an alert, 2 refused. Monitoring writes nothing to the ledger: it reads, and changes no trial count.

**Limits.** Sessions are resampled as independent, so the range can be too narrow when results cluster (as in 0035 and 0047). Sizing is assumed equal: a deployment trading more contracts than the trial would read as out of range. The command is run by hand (say, once a day); the runner does not call it.
