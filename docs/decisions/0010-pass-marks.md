# 0010 — Pass marks for gates 00 to 08

Date: 2026-11-27. Status: accepted (owner). Config: `pipeline/gates/thresholds/2.json`. Replaces the "Pass marks" default in `10-open-decisions.md` for gates 00 to 08; gates 09 and 10 are set when they are built.

**Principle.** Marks are fixed from reasoning before any real results exist. They are never tuned to make the phase 2 exit tests pass. A later change is a new version with a `threshold_change` ledger event, justified by data.

| Gate | Statistic | Mark | Reason |
|---|---|---|---|
| 00 | Independent trades | >= 200 | A floor for "enough to judge"; gate 06 decides significance. Showing a per-trade edge `s` (mean / standard deviation) at t ≈ 2 needs about (2/s)² trades: 400 at s = 0.10, 178 at 0.15, 100 at 0.20. 300 rejects many long-horizon strategies before any real test; 200 still leaves about 12 trades per fold for gate 05. Not below 100. |
| 00 | Full calendar years of data | >= 5 | With N years the largest year's share of profit is at least 1/N, so gate 07 fails automatically on 2 years and almost always on 3. Added to the config format when gate 00 is built. |
| 01 | Build A/B trade-list match | 100% | Two builds of one spec on the same data and engine are deterministic; any mismatch is a bug. |
| 02 | p-value vs random entries | <= 0.05 | The conventional single-test level; gate 06 handles multiple testing. One-sided, p = (k+1)/(n+1), at least 1,000 random-entry draws. |
| 03 | Sharpe at 2x cost | > 0 | Asks only whether the edge survives costs being underestimated; requiring significance again here would double-count gate 06. |
| 04 | Profitable neighbours | >= 70% | A clear majority of nearby parameter values must work: a plateau, not a peak. Neighbour: each parameter one step either way on its declared grid; profitable: net of costs. |
| 05 | Probability of backtest overfitting | <= 0.3 | At 0.5 a selection no better than a coin flip would pass. 0.3 asks for clear evidence while allowing for estimation noise. |
| 06 | Deflated Sharpe | >= 0.95 | 95% probability that the true Sharpe is above zero given the trial count; the level used by Bailey and López de Prado (2014). |
| 07 | Largest one-year share of profit | <= 50% | One year must not carry the result. Needs the 5-year minimum above. |
| 08 | Drawdown, 5th to 95th percentile | Reported | A sizing input, not a pass or fail. |

**Still open.** The annualisation and risk-free convention (`10-open-decisions.md`, default 252 periods and zero risk-free). Gates 03 and 06 depend on it.

**Consequences.** Version 2 stays unpublished (`2-draft`) until publishing and its ledger event are built; that is done before the first real run.
