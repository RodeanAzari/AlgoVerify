# 0048 — The portfolio view

Date: 2026-12-08. Status: accepted (owner, 8 Dec: A3 plan step 5). Code: `pipeline/portfolio.py` (5a); the API and the page follow (5b, 5c).

**What it is.** docs/12, "Portfolio view": how the owner's strategies behave together. Every figure is reported with no pass mark. Nothing says to add, remove or size a strategy (rule 11).

**Members.** Each member is one completed run of a strategy (its session-close equity, fills, cash and initial margin per contract) with a weight. Weights are shares of a stated capital, normalised to sum to one. The combination is rebalanced to its weights every session, so its return is the weighted sum of the members' returns.

**Rules** (all in `pipeline/portfolio.py`):
- **Dates.** Only sessions every member has. A member's first return is counted from its starting cash, as gate 08 counts P&L.
- **Sharpe.** Annualised: 252 sessions, zero risk-free (0013).
- **Drawdown.** The largest fall from a peak, as a share of it; the start counts as the first peak.
- **Drawdown range.** Gate 08's method (0035) on the combined returns: i.i.d. resampling, compounded paths, 5th and 95th percentiles. Sessions are treated as independent. The API seeds the generator and takes the path count from gate 08's config.
- **Correlation.** Pearson, of session returns, on the overlapping dates.
- **Share of risk.** Each member's contribution to the combined variance: `w_i cov(r_i, R) / var(R)`.
- **Margin.** Each session, the largest number of contracts held at any time in it (positions carried in count, and every contract counts whatever its side), times the initial margin, as a share of the member's cash. The combination's figure is the weighted sum, and the view reports its peak. Initial margin is used for overnight and intraday alike, so margin is overstated, never understated.
- **What a member adds.** The combination's Sharpe, drawdown and peak margin without it (the others renormalised) and with it, and its highest correlation.
- **Undefined values.** A statistic of returns whose standard deviation is under 1e-12 is undefined (None), not a number. Two opposite strategies cancel to rounding noise of about 1e-18, which would otherwise show as a Sharpe near 8.

**Not built.** Correlation in crises (the design's note) waits for real members over the crisis periods (`crises/1.json`). Weights are read-only in the viewer until a job worker exists (owner, 4 Dec).

**Verification** (`tests/pipeline/test_portfolio.py`, 15 tests, values by hand):
- Orthogonal ±1% strategies have correlation 0 and half the risk each; their combined equity is 1.01, 1.01, 1.01, 0.9999, a 1% drawdown.
- Opposite strategies give a flat combination with no Sharpe, no risk shares and a zero range. Identical ones correlate at 1.
- +10%, -20%, +10% has a 20% drawdown. -10% then +5% has a 10% drawdown from the start.
- Mean 1% with standard deviation 2% gives a Sharpe of 0.5 × √252.
- Only overlapping sessions count, and a first return is from the cash.
- Weights of 3 and 1 are 75% and 25%.
- Contracts carried in, and long and short together, count toward margin. Combined peak margin 0.125 by hand.
- "What it adds" equals the portfolio built without the member.
- The drawdown range is seeded and brackets the observed drawdown.
- Bad portfolios are refused.
- Ten planted bugs were each caught: union of dates, first return from the first close, risk share unweighted, weights not normalised, carried positions dropped, long and short netted, no starting peak, the rounding tolerance removed, Sharpe not annualised, and the others not renormalised.
