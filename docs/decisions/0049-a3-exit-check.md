# 0049 — The A3 exit check

Date: 2026-12-08. Status: accepted (owner, 8 Dec: the exit check uses synthetic data only). Test: `tests/integration/test_a3_exit.py` (marked `lean`).

**The exit test** (docs/12): "A second read of the holdout is refused; two strategies show combined drawdown and correlation."

**The check.** One test runs the whole A3 path with the real engine, on a synthetic NQ snapshot from 12 Feb to 22 Mar 2024, with the holdout from 11 Mar.

1. **Marks.** A thresholds version made for the check is published to the ledger (0044). Gate 09 has the owner's mark from version 3. Gates 00 to 08 are stand-ins that report. Run for real, they need about 150 LEAN runs a trial, and gate 01 isn't built (0046). Their verdicts are tested elsewhere; here they only let a trial reach gate 09.
2. **Two trials.** Two opening-range strategies, 30 and 45 minutes, run as gated trials in LEAN. Their data is cut at 8 Mar, the last session before the holdout (0043).
3. **The read.** A copy of the snapshot sits in a holdout store (0045). Gate 09 for the 30-minute strategy records the read (0046), rederives the window parameters for the holdout (0047 fix), and runs LEAN on the holdout's 10 sessions.
4. **Second reads.** Four attempts are refused, and the chain is unchanged by them:
   - the same trial again
   - a new trial of the same strategy
   - the same code under a new strategy id
   - the 45-minute strategy, which shares the template's code
   
   The ledger holds exactly one `holdout_read`.
5. **The portfolio.** `GET /api/portfolio` over the two strategies shows a defined combined drawdown and correlation, and the status of each strategy.

**Result** (one run, 8 Dec; synthetic, hypothetical):
- Gate 09 passed. The holdout Sharpe was -0.247 per session against windows with p05 -0.346, p50 0.253 and p95 0.866. 7.79% of the 10,000 resampled windows were lower, against the mark of 5%.
- The portfolio covered 18 overlapping sessions. Combined Sharpe was 1.23 annualised and combined drawdown 0.04%, with a resampled range of 0.01% to 0.06%. The correlation was 0.56 and peak margin 2% of the stated capital.

The test asserts properties, not these numbers: gate 09 is a pass or a fail, never an error; one holdout return per session after the first; every second read refused; and a defined drawdown and correlation.

**Found while building it.** Gate 09 kept the development window's contracts and skipped sessions for the holdout run. That was fixed before this check (0047 addendum). The portfolio status for a failed gate 09 now reads "failed 09", like other gates.

**What this does not show.** No real strategy can read the real NQ holdout until gate 01 is settled (0046), and no command runs gate 09 on real data yet. Both are left for the owner.
