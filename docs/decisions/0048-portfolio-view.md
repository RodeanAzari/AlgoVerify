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

**5b, the API** (`api/reads.py` `Reader.portfolio`, `GET /api/portfolio`):
- Members are given as `member=<run_id>&weight=<w>`, repeated in order. Weights are optional and default to equal; there are at most 20 members.
- With no members, the view takes each strategy's latest trial (highest number) that completed and whose result can be read from the results store.
- A member must be a completed run whose kept result hashes to its ledger record (0038), with a `cash` parameter. Margin per contract is its `margin_initial` parameter.
- Each member's status is `research`, `failed NN` (its first failed gate), `cleared 00-08`, or gate 09's result.
- The drawdown range is seeded (`PORTFOLIO_SEED = 0`) and uses gate 08's path count (`risk_config/1.json`).
- A run in another workspace, or none, is a 404. A portfolio that can't be built is a 422 with a reason that carries no strategy content.
- Verified (`tests/integration/test_viewer_api.py`, 3 tests):
  - The default members skip a later run whose result wasn't kept. The numbers equal `pipeline.portfolio` on the stored results.
  - Stated weights of 3 and 1 show 75% and 25%, and "what it adds" equals the portfolio without the member.
  - Unkept, errored, zero, negative, exponent, mismatched, duplicate, oddly named and too many members are refused with their reasons. Another workspace finds nothing.
  - Six planted bugs were each caught. A seventh exposed a check that couldn't fail on its own: only a completed run has a result hash. It was removed.

**5c, the page** (`web/app/app/portfolio/page.tsx`, from `design/app-portfolio.html`):
- The sidebar's Portfolio item now links to the page.
- **Summary row:** strategies, combined Sharpe, combined drawdown, drawdown range, average correlation, peak margin.
- **Combined equity chart:** the combination in white over each member in grey, from 1.0x. The y-axis prints enough decimals that its ticks differ (`tickDigits`).
- **Strategies table:** weight, Sharpe, drawdown, risk share and status. The trial number and count sit under the name, and research members carry the design's planning-only note.
- **Correlation matrix.**
- **"What it adds":** for the member named in `?adds=`, else the last, with links to the others, and the note "Reported for your decision".
- **Margin together:** the combined peak and each member's, with the initial-margin note.
- **Weights:** read from the address. The design's "Change weights" and "Add a strategy" buttons wait for a job worker (owner, 4 Dec).
- A portfolio that can't be built shows the API's reason. An unknown run is the 404 page.
- **Changes from the design:**
  - Per-member peak margin moved from the table to the margin panel.
  - The table headers are shortened to "Drawdown" and "Risk share", and the trials count shares the name cell, so the status column fits at 1440 px.
  - There's no dollar margin, because no capital amount is stated: every figure is a share.
  - There's no crisis correlation yet.
- **Verified:**
  - Vitest: 7 new tests (query building, status shapes, the chosen addition, date span, tick digits).
  - Playwright: the page renders, fits and passes axe at 1440 and 390 px. The refused page shows its reason. The sidebar link opens it, on phones through the menu. An unknown member is a 404.
  - Checked by eye in screenshots at both widths on the sample database.
