# 0074 — CME crypto and FX futures, built while A4's thirty days run

Date: 2026-12-20. Status: accepted (owner, 20 Dec: "lets move on to continuing the buildout for options and forex and the rest now"; chose FX and crypto futures first, then options; forex as CME FX futures; build on synthetic data and quote before buying; bought bitcoin, ether, 6E and 6J, not gold; holdout from 1 December 2024).

**Phase order.** A4's code is built (0051 to 0063, 0071), but its exit test, thirty days of paper trading that reconcile with a rerun, cannot start until the owner's CME data reaches the paper account, and then takes thirty days. The owner chose to build the later phases meanwhile, in this order: CME crypto futures (0065), forex as CME FX futures (A7), then options (A6). A4 stays the phase named in `CLAUDE.md` until its exit test is met.

**Forex is CME FX futures** (owner, 20 Dec), not spot: the same roll rules, cost model, holdout, LEAN path and IBKR connection as NQ. Spot FX (a new data source and overnight swap costs) is not planned.

**Data bought** (Databento GLBX.MDP3, parent symbols, one-minute bars and definitions to 19 December 2026, quoted for free first; approved by the owner): BTC (from December 2017) $12.28, ETH (from February 2021) $7.06, 6E $29.15 and 6J $26.21 (from June 2010); $74.70 in all. Gold (GC, $61.37) was declined for now. Raw files: `~/algoverify-data/databento/GLBX.MDP3/<root>.FUT/`, with `SHA256SUMS`, `REQUEST.txt` and `condition.json`, as for NQ (0027).

**Contracts** (CME's contract specifications; each checked against the pinned LEAN image's `symbol-properties-database.csv`):

| Root | Contract | Tick | Multiplier (dollars per point) | Listed |
|---|---|---|---|---|
| BTC | 5 bitcoin | 5 | 5 | monthly |
| MBT | 0.1 bitcoin, made from BTC's prices | 5 | 0.1 | monthly |
| ETH | 50 ether | 0.50 | 50 | monthly |
| MET | 0.1 ether, made from ETH's prices | 0.50 | 0.1 | monthly |
| 6E | 125,000 euro | 0.00005 | 125,000 | quarterly |
| 6J | 12,500,000 yen | 0.0000005 | 12,500,000 | quarterly |

MBT and MET are derived as MNQ is from NQ (0070): the micros have the full-size ticks and expiries at a tenth of a coin, and began in May and December 2021. M6E cannot be derived: its tick (0.0001) is coarser than 6E's.

**Holdout.** `holdout_windows/3.json`: NQ and MNQ unchanged (1 December 2023); BTC, MBT, ETH, MET, 6E and 6J from 1 December 2024 (the owner's choice: two years of holdout, more development data for the short crypto histories). A micro's window must equal its full-size root's, which `micro.build` enforces. `make snapshot-futures ROOT=<root>` writes the development snapshot ending before the holdout, and the micro for BTC and ETH.

**What the real files showed.**
- **Ether's tick changed.** It was 0.25 until CME made it 0.50 from the session opening Sunday 5 December 2021, the day micro ether began. About 106,000 of the 2021 bars lie off the 0.50 grid. Keeping only the old bars that happen to lie on it would bias the sample, so the importer now cuts every bar from before the current tick took effect whenever an earlier tick is not a multiple of the current one, and records the cut (`before_current_tick`, by date) and the change (`tick_change`) in the manifest. A finer new tick leaves old prices on the grid and cuts nothing. ETH's history starts 6 December 2021. NQ's snapshots are unchanged: a rebuild gives the same id (790a7df9…).
- **Holiday sessions.** As with NQ (0027), bars on CME's shortened US-holiday sessions fall outside `exchange_calendars`' sessions; they are excluded and recorded (BTC about 4,000 bars on 37 dates).
- **Serial months.** 6E lists monthly contracts besides the quarterly ones (65 of its 143 contracts since 2010), but they carry 0.14% of its volume. Both roll rules would hold them: the calendar rule picks the nearest listed month, and the volume rule is forced into the next listed month at expiry. Each rule now takes optional held `months` (`pipeline/marketdata/rolls.py`; in the spec, `roll: {rule: ..., months: [3, 6, 9, 12]}`); contracts of other months are treated as unlisted. Without it every listed month counts, and a spec's JSON and hash are exactly as before: the MNQ trial's spec recomputes to the hash in the ledger (1de520d0…).
- **Root names.** The spec's root pattern refused a root starting with a digit, so no 6E or 6J strategy could be written. It now accepts one.
- **Weekend trading.** From about May 2026, BTC trades on Saturdays. That is inside the holdout; those bars are outside the calendar's sessions and are excluded and recorded when the holdout copy is built.

**Snapshots** (development, to 29 November 2024): BTC `f86e7759…` (1,794 sessions from 18 December 2017, 93 contracts), MBT `2ff07493…`, ETH `1466a0b6…` (772 sessions from 6 December 2021, 45 contracts), MET `5b56a59f…`, 6E `64b20f4c…` (3,739 sessions from 7 June 2010, 143 contracts; no tick change), 6J `7666dd53…` (3,739 sessions from 7 June 2010, 143 contracts, serial months too; no tick change).

**Not done.**
- No strategy trades these markets yet. The opening-range algorithm is NQ and MNQ only: its slippage uses NQ's 0.25 tick, and on 6E or 6J its fill prices would carry float error. A strategy for these markets takes its tick from LEAN's symbol properties and computes fill prices in decimals. Changing the opening-range algorithm would change its code hash, and paper deployments would then stop counting for the MNQ trial (419ff6a5), so it is left as it is.
- Commission per contract for these roots: set from IBKR's published fees in 0075.
- Paper trading these markets: the runner's listings, expiry rules (FX two business days before the third Wednesday, crypto the last Friday) and IBKR contracts come with the first strategy to paper trade.
- Holdout copies (built 21 Dec, to 19 December 2026, in the holdout store): BTC `f5b45a37…`, ETH `324fed69…`, 6E `32decff8…`, 6J `d713ba6c…`. BTC's weekend bars (13,847 bars outside calendar sessions in all) and ETH's (8,795) are excluded and recorded. The micros (MNQ, MBT, MET) have no copy of their own: `micro.build` reads through `read_futures_snapshot`, which refuses the store. So since 21 Dec (owner: fix it first), gate 09 derives a micro from the full-size copy with `micro_tables`, and refuses before the read when the two holdouts start on different days. Tested in `tests/integration/test_gate_09.py`, where an MNQ trial runs on an NQ copy, and three planted bugs were caught.

**Tested.** `tests/pipeline/marketdata/test_databento.py`: each new root's tick, multiplier and exact prices (to seven decimals for 6J); a coarser tick cuts every earlier bar, on the grid or not, and records it; a finer tick cuts nothing; a price off the current tick after the change is refused. `tests/pipeline/marketdata/test_micro.py`: MBT and MET keep every bar and contract at 0.1 coin; their holdout must equal the full size's. `tests/engine/test_lean_futures.py` (LEAN): for each of the six roots, LEAN reads two contracts, every fill equals the bar's close exactly, and the final equity equals cash plus quantity times price change times the exchange's multiplier. `tests/pipeline/marketdata/test_rolls.py`: with a serial month listed, both rules hold it by default and never with quarterly held months, where the schedules equal the quarterly-only ones; bad months refused. `tests/pipeline/spec/test_schema.py`: held months validated and part of the hash; a spec without them keeps the hash the committed schema gave; 6E accepted as a root. `tests/integration/test_research.py`: the current holdout config. On the real data, the same LEAN check over 21 October to 1 November 2024 for BTC, MBT, ETH, MET, 6E and 6J: 40 fills each, no mismatch, equity exact. Eighteen planted bugs (tick rule, multipliers, micros, holdout, LEAN's table, the check algorithm, held months, the root pattern) were each caught.
