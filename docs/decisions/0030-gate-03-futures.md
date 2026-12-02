# 0030 — Gate 03 on futures: costs stressed by repricing the trial's own trades

Date: 2026-12-02. Status: accepted (owner, 2 Dec: repricing instead of engine reruns; the one-bar delay is the next traded bar, reported without a mark; the rest technical). Code: `pipeline/gates/costs.py`, wired into `pipeline/gates/futures.py`. Mark: decision 0010 (Sharpe at 2x cost > 0).

**Owner's choices.**
- **Repricing.** The trial's trades are kept. A stressed run differs from the trial only by amounts paid at known times, so its equity at each session close is the trial's equity less the running total of those amounts. No extra engine runs. This is exact only if the trades do not depend on costs or equity, so the spec's weighting must be `fixed_contracts`; any other sizing is a gate error until engine reruns are built.
- **One bar late.** Each fill moves to the close of the same contract's next traded bar in the same session, plus or minus slippage, at the stated costs. A quiet minute is skipped rather than priced again, so it is no free delay. A fill with no later bar in its session stays and is counted (`fills_not_delayed`). Reported, with no mark.

**Technical choices.**
- **k times the costs** (docs/03: both parts for futures): each fill of q contracts pays (k - 1) × q × (slippage ticks × tick × multiplier + commission) more, at its time. A fill at a session's close is in that close's equity.
- **Statistic:** annualised Sharpe of the session-close equity at 2x (0013: simple daily returns, 252, zero risk-free).
- **Reported:** Sharpe at 3x; Sharpe one bar late; break-even cost multiple = 1 + (net P&L over the window, last minus first session-close equity) / (stated costs of fills after the first close), the multiple of the stated costs at which the window's net P&L is zero (none when no fill falls in the window); fill counts and the stated costs.
- Fills must match the gate 02 rule (0028): a bar close plus the stated slippage. Anything else is an error, as are fewer than three session closes.

**Verification.** `tests/pipeline/gates/test_costs.py`. Hand arithmetic for 2x and 3x (two fills of two contracts, $7.25 per contract per fill), one bar late ($20 and $10 worse), a quiet minute (the next traded bar, eight ticks away), a fill at 17:00 charged in that close, and the break-even multiple (63.07). The weighting refusal, fills at the wrong slippage and too few closes are each errors. Against the mark: a rising curve passes, and one that beats 1x costs by less than the extra cost fails. In LEAN: the opening-range strategy run at 2 ticks and $4.50 gives the same Sharpe as its 1x run repriced. Nine injected bugs (3x as 4x, commission dropped, a fill at the close charged a session late, slippage sign on the delayed fill, the delay's side, window costs counting the first session, the weighting check removed, contracts ignored, charges added instead of subtracted) were each caught; the close-time one only after the 17:00 test was added.
