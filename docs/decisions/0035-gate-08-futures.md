# 0035 — Gate 08 on futures: drawdown range, ruin, sizing, capacity

Date: 2026-12-03. Status: accepted (owner, 3 Dec: the four choices below; the rest technical). Code: `pipeline/gates/risk.py`, `pipeline/gates/risk_config/1.json`, `pipeline/gates/futures.py`. Gate 08 reports; it has no mark (decision 0010, thresholds `drawdown_p05_p95`, op `report`).

**Owner's choices.** Each setting is in versioned config `risk_config/1.json`, recorded with every result; a change is a new version.
- **Drawdown range:** resample the trial's per-session net P&L in dollars (session-close equity from the cash, flat sessions included) i.i.d. with replacement, 10,000 paths of the trial's length. Drawdown is the largest fall from a peak, the cash counting as the first peak. Reported at the 5th, 50th and 95th percentiles, in dollars and as a share of the cash. Sessions are treated as independent, so clustered losses can make the range too narrow (a block bootstrap was the rejected alternative).
- **Risk of ruin:** the share of paths whose equity ever falls to half the cash or below.
- **Position sizing:** the largest whole number of contracts at which the 95th-percentile drawdown stays within 20% of the cash.
- **Capacity:** square-root impact (the docs/10 default, now decided). Each fill of q contracts costs an extra Y·σ·√(q/V) of its notional, Y = 1, σ the market's daily volatility from the 20 sessions before the fill's session (gate 07's measure), V the filled contract's mean session volume over the previous 20 sessions.

**Technical choices.**
- Sizing scales P&L linearly with contracts (per-contract costs included, impact not) from the trial's largest net position (the base). It is null when the 95th-percentile drawdown is zero; zero contracts means even one contract breaks the budget.
- Capacity: scaling every position k times, net P&L N grows as k and impact as k^1.5, so impact uses up N at k = (N / I)², I being the impact at k = 1. Reported in contracts (k times the base) and in dollars of notional at the mean fill notional. Null with no net profit. Fills without σ or with V = 0 are left out of I and counted, which makes the estimate optimistic.
- Gate 08 draws from its own stream of the run's seed, so its paths do not depend on whether gate 02 ran.
- Details: settings, percentiles, ruin share, sizing and capacity; no prices or parameters.

**Verification.** `tests/pipeline/gates/test_risk.py`: drawdowns and lows of three fixed paths by hand (the cash as a peak); P&L from the cash; a two-session case by hand (p95, ruin near 3/4, zero contracts, no capacity without profit); sizing divides by the base position; session volumes against the bars; capacity against an independent calculation; capacity scales by 1/9 when every fill is three times larger; the base is the largest net position, not the largest fill; reported, never judged; seeded; bad configs refused. Nine bugs injected, all caught (two after adding tests: impact without the fill size, and the base taken from single fills). The LEAN sample reports gate 08.
