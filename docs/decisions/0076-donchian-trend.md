# 0076 — Donchian trend following on MBT, MET, 6E and 6J

Date: 2026-12-21. Status: accepted (owner, 21 Dec: "Trend following"; "Donchian breakout", "Long and short", "MBT, MET, 6E, 6J, $100k", one contract per position). Phase: the 0074 order, crypto and FX futures.

**Why.** 0074 gave these markets data but no strategy. The opening-range algorithm stays NQ/MNQ only (its code hash keeps MNQ's paper link), so this is a new algorithm.

**Rules** (`engine/algorithms/donchian_trend`; `engine/donchian_reference.py` simulates the same rules from the snapshot, sharing no code, and the two must agree fill for fill):
- **Trade date.** A bar belongs to the CME trade date of its end time in New York: the same date up to 17:00, the next date after 17:00 (Globex reopens at 18:00 for the next day). The reference takes dates from the snapshot's session table; a test checks the two agree.
- **Daily close.** A contract's close on a trade date is the close of its last traded minute bar that date.
- **Decision.** At the first traded bar of each session of the contract the roll schedule holds on that session, from that contract's closes on earlier trade dates only: `c` the latest close; `H(n)` and `L(n)` the highest and lowest of the `n` closes before it.
  - flat: `c > H(entry_days)` buys one; `c < L(entry_days)` sells one;
  - long: `c < L(entry_days)` reverses to short; otherwise `c < L(exit_days)` goes flat;
  - short: `c > H(entry_days)` reverses to long; otherwise `c > H(exit_days)` goes flat.
  An entry needs `entry_days + 1` closes and an exit `exit_days + 1`; with fewer, nothing changes. A reversal or a roll is one order per contract (the change in position), never two.
- **Window.** Closes count from trade dates on or after `start - warmup_days` calendar days (`warmup_days` = 2 x `entry_days`); the algorithm reads the ones before `start` with a LEAN history request, so the equity curve starts at `start` with no flat warm-up. The first session, `start`, is observed and not traded: its 18:00 open comes before LEAN's midnight start, so no decision depends on that boundary. Decisions run from the second session to `end`.
- **Roll.** On the first session of a new contract, an open position is closed on the old contract and the same position opened on the new one, before the decision.
- **Fills.** A market order fills at the open of the contract's next traded bar after the one it was placed on, plus or minus `slippage_ticks` ticks (decision 0054), the tick from LEAN's symbol properties, priced in exact decimals. Each contract pays the commission (0075). A position open at the end is valued, not closed.
- **Parameters.** `entry_days` 55 (range 40 to 100) and `exit_days` 20 (range 10 to 30), the classic long-system values; the ranges keep `exit_days < entry_days` for every neighbour and grid point.
- **Sizing.** One contract; cash $100,000.
- **Rolls.** 6E and 6J: quarterly months only, 5 sessions before the last trade. They are physically delivered, and IBKR closes delivery positions before expiry. In the 2024 data the next quarter's volume overtakes the expiring one about two sessions before the last trade (6E September 2024: 13 September, last trade 16 September), so the volume rule would roll on the last trading day itself. MBT and MET: every month, 3 sessions before the last trade. They are cash settled, and over 85 MBT rolls this came from 3 sessions before to 4 after the volume rule's roll (MET, 37 rolls: up to 3 before).
- **Trade-date check.** On every bar of the 6E, BTC and ETH development snapshots (6.2M, 2.0M and 0.7M bars), the 17:00 rule gives the session the snapshot's session table gives.
- **LEAN's schedule.** The subscription and the history request use extended market hours: without them LEAN delivers only day-hours bars (the first fill came at 09:32 New York, not at the 18:02 open). With them, LEAN asks for data on dates where the exchange was closed that day and the next (24 December 2021, Good Fridays, Sundays before a Monday holiday). A run declares those as `closed_dates` (`pipeline.futures_trial.closed_dates`, from the root's calendar), and the engine accepts failed requests for them, as it does for missing sessions (0060). Any other failed request is still an error. LEAN also runs to midnight New York on the end date, which is in the next UTC date's file; a run declares that one day after its `end` too (nothing after the end session's close counts). Gate 00's look-ahead reruns end early, so without this every trend trial would error there. The trial refuses a window whose warm-up starts before the data, rather than run it with fewer closes.
- **Valuation.** LEAN values an open position at its contract's last price, less the commission it would pay to close it. The trial's session-close equity is LEAN's last sample (every 12 minutes) at or before each close.

**Checked.**
- `tests/engine/test_donchian_reference.py`:
  - the rule's cases (ties, too few closes, reversals);
  - two hand-worked sequences of days in the reference and in LEAN, exactly;
  - a roll carrying a position, with each fill at its own contract's next bar;
  - the warm-up boundary and the closed dates;
  - LEAN against the reference fill for fill on synthetic data across the March roll, with session-close equity exact.
- Nine planted bugs were each caught:
  - in the reference: `>=` for `>`, today's close in its own channel, no roll carry, slippage reversed;
  - in the algorithm: `>=` on entry, `<=` on the long exit, `>=` on the short cover, exit before reversal, no roll carry.
  - Two of them first got through, because on random data a tie never happens; that is why the second hand-worked sequence exists.
- On real development data, LEAN and the reference agree fill for fill:
  - 6E: June to October 2024 with 10/5-day channels, 17 fills; 2022 to November 2024 with 55/20, 41 fills over 12 contracts.
  - 6J: 2024, 36 fills.
  - MBT: 2024, 53 fills over 11 contracts.
  - MET: 2024, 49 fills.

**Trial.** `pipeline/trend_trial.py`, `make trend-trial ROOT=6E STRATEGY=<id> CASH=100000 MARGIN="<initial> <maintenance>"` (plan only; `CONFIRM=1` runs it).
- **Window.** It starts at the first session whose 200-day warm-up lies inside the data and runs to the development snapshot's last session (29 November 2024): 6E and 6J from 27 December 2010, MBT from 9 July 2018, MET from 27 June 2022.
- **Missing sessions.** 6E and 6J each have six sessions with no bars in 2014, which the vendor lost; the trial runs only with `SKIP_MISSING=1`, which names them in the trial, and such a session gets no decision.
- **Warm-up.** `warmup_days` is 200 for every grid point and neighbour.
- **Gate 01.** Its cases are `engine/known_answers/donchian_<root>.json`, the two hand-worked sequences on each contract's tick grid; `tests/pipeline/test_trend_trial.py` checks that LEAN makes exactly their trades.
- **Size.** A trial is 158 LEAN runs.

**Margins** (owner, 21 Dec: "just use the public info"). From IBKR's public US futures margin table, read 21 December 2026. Each figure is the higher of the long and short overnight figures, rounded up to whole dollars, because the strategy holds overnight and goes short:

| Contract | Initial | Maintenance |
|---|---|---|
| MBT | 1657 | 1372 |
| MET | 89 | 76 |
| 6E | 4497 | 3737 |
| 6J | 3227 | 2800 |

These are IBKR's standard US rates, which change often; the owner's own account may differ.

**Trials, 21-22 Dec 2026** (owner: "yes run all four"; $100,000, margins above, diagnostic mode, thresholds v3):

- donchian-met trial 1 (run 2bb97b5f): rejected at gate 00, 12 independent trades against 200, and 1 full calendar year against 5; look-ahead reruns agreed. In diagnostics gate 01 passed (both known answers), 02 failed (p 0.76), 03 failed (Sharpe at 2x cost -0.63), 04 failed (0 of 4 neighbours profitable), 05 failed (PBO 0.85), and 06 was an error: permuted market 29 of 100 reached a price at or below zero, which `permute_futures` refuses (0033). Replaying the trial's seed reproduces it. Gates 07 and 08 did not run.
- donchian-mbt, donchian-6e and donchian-6j trial 1 (runs 84680880, 3bc5f1fb, 2ebe2454): errors, because the first LEAN run went past the engine's 900 s limit (`engine/runner.py` `Limits`). The windows are 6.4 years (MBT) and 14 years (6E, 6J) of minute bars. Each one counts as a trial.

One market of a 55/20 channel trades about five times a year (12 trades in MET's 2.4 years), so gate 00's 200 independent trades are out of reach on any single market here. Whether to raise the run limit, trade the four as one portfolio, or stop here is the owner's call. Gate 09 for this strategy would need its window callback (`donchian_window` with the trial's warm-up).

