# 0054 — Futures market orders fill at the next bar's open

Date: 2026-12-09. Status: accepted (owner, 9 Dec, point 2 of `0053-strategy-lab-brief.md`). Replaces, for futures market orders, the fill rule of 0025 ("the close of the contract's last completed minute bar") and the pricing rule of gates 02 and 03 (0028, 0030). Stock runs are unchanged.

**Why.** A strategy decides on a bar's close and can only send its order after that bar ends. Filling at that close gives it a price it used to decide, one no real order gets. In paper and live trading the order fills near the next trade, so every fill would differ from the rerun that reconciliation (A4 step 3) compares it with.

**The rule.** A market order fills at the open of the contract's next one-minute bar that traded, the first one ending after the bar the order was sent on, plus the stated slippage in ticks against the order. The fill is timed at that bar's end. A minute without trades is skipped, never priced. Commission is unchanged.

**In LEAN** (`engine/algorithms/nq_opening_range` and the three futures fixtures built on it):
- A fill model, `NextOpenFill`, replaces the slippage model. It declines to fill on the time step the order was placed and on a bar not from this time step. A minute without trades is caught by the second check: LEAN keeps fill-forward bars out of the security's cache, so the cached bar is an older one. A separate fill-forward check was tried, and no test could tell it was missing, so it was removed. At the next real bar it fills at that bar's open, plus or minus the slippage. LEAN tries an unfilled market order again at every time step, so no other machinery is needed. Orders are sent asynchronously.
- The 15:45 close first cancels any entry not yet filled, then sends the closing order. Observed in LEAN: an entry whose next bar ends at 15:45 itself fills before the 15:45 close runs, and is then closed at 15:46. The reference does the same. An entry whose next bar ends after 15:45 is cancelled and never fills.
- The runner treats any unfilled order as an error (0007). It now accepts exactly one exception: an order cancelled with the tag `cancelled by the strategy` (`engine/runner.py`, `STRATEGY_CANCEL`) and with nothing filled. LEAN's own cancels, for example on an expired contract, carry no such tag and stay errors, as do partly filled, invalid and still-waiting orders.

**In the gates.**
- Gate 01: the known answers in `engine/known_answers/nq_opening_range.json` were worked out again by hand. Every fill moves one minute later. Case 1 now gives the bar after the signal, and the bar after 15:45, an open different from the close before them, so a fill at the signal's close or at the next bar's close fails the case.
- Gate 02: a fill must be at the end of one of its contract's bars and equal that bar's open plus or minus the slippage. A draw at a given minute is priced at the open of the contract's first bar ending at or after that minute, in the same session. A position open at the window's end is still valued at the last bar's close: a valuation, not a fill.
- Gate 03: "one bar late" moves each fill to the open of the contract's next traded bar in the session.
- Gate 07 checks fills through gate 02's `fill_point` and follows it unchanged.

**Ledger.** New kind `engine_change` (migration 0012), written once per workspace by `make engine-change CHANGE=futures-fills-2`. It names the change in `engine_version`, and its payload hash commits to the description in `pipeline/engine_changes.py`. Trials before it in a workspace's chain ran on the old rule. Every trial also records its code hash, which changes with this rule.

**Verification, 9 Dec.**
- LEAN agrees with the reference fill for fill on synthetic data at range 30 and 15, across the March roll and Presidents' Day. It also agrees on designed days with minutes without trades, an entry whose next bar ends at 15:45 and one whose next bar ends after it.
- On the owner's real NQ development data (snapshot `nq-databento-20231201`, nothing after 30 Nov 2023 read), LEAN and the reference agree on all 400 fills: 22 Mar to 16 Apr 2021 (36 fills), Jan to Mar 2012 (124, old 17:15 hours, a roll) and Jan to Jun 2023 (240, two rolls). Equity reconciles in each window. 0027's January to June 2024 window now lies in the holdout and was not rerun.
- Effect on the A1 strategy over those 400 fills: 23.75 index points less P&L, 0.06 points (a quarter tick, $1.19) per fill. One fill came more than a minute later than under the old rule.
- Gate 01 passes on the new answers, and its planted slip still fails.
- The LEAN guard's tests (`tests/integration/test_live_simulated.py`) move one minute later. The guard's own closing orders go through the same fill model.
- Full suite, 9 Dec: 1,191 passed and 3 failed, the guard tests above, which then passed after their update. ruff, mypy and pip-audit are clean.
- The random-entry and overfit fixtures match their header rules, as references rewritten from those headers, in LEAN (8 runs).
- Twelve planted bugs, each caught, then reverted:
  - fill at the bar's close (template, random entry, gate 01);
  - fill on the order's own bar;
  - runner: accept any cancel, ignore the tag, or ignore a part fill;
  - gate 02: price at closes, open-at-end at an open, a fill not at its bar's end, next-bar lookup on the same bar, and no session bound.
