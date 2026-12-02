# 0027 — Databento NQ adapter and the first real futures snapshot

Date: 2026-12-01. Status: accepted (technical; the purchase was the owner's, 0023). Code: `pipeline/marketdata/databento.py`. Command: `make snapshot-nq`.

**Purchase.** Owner approved all available NQ history and the contract lists. Bought from Databento, GLBX.MDP3, parent `NQ.FUT`: one-minute bars (ohlcv-1m) 6 June 2010 to 30 November 2026 and definitions over the same range, quoted at $27.06 + $0.12. Downloads returned HTTP 206 with complete data; the first script treated 206 as failure and fetched the 2010 half-year three times ($0.78 each quoted), so up to $1.55 extra may have been billed. The script was changed to accept 206, check each file ends cleanly, and never re-request a download that returned data. Raw files live outside the repo in `~/algoverify-data/databento/GLBX.MDP3/NQ.FUT/` with `SHA256SUMS`, `REQUEST.txt` and Databento's per-date `condition.json`. Licence: the owner's personal use; never shown to anyone else (CLAUDE.md rule 14).

**What the real files showed, and the rules that follow.**
- **Instrument ids are reused.** An id that was a calendar spread in 2014 names an outright later, and an outright id can be reused for another contract a decade later (NQM0 in 2010 and 2020). Bars are matched on (instrument id, symbol at that time), never the id alone. Matching on id alone produced 9,627 "off-grid" prices and 3,105 "bars before listing", all of them spread bars. With the pair, none.
- **Prices** are integers in 1e-9 dollars and all outright prices lie on the 0.25 grid; an off-grid price is refused, never rounded.
- **Contract terms.** 78 outright contracts, each with a 0.25 tick, listed about 15 months ahead and expiring 09:30 New York on the third Friday. The latest definition is used (five activations were revised). Databento's `min_price_increment_amount` reads as 0.05 dollars a tick for NQ, not 5, so the multiplier ($20) comes from the exchange's terms in the adapter, checked again against LEAN by the converter (0025).
- **Calendar.** exchange_calendars applies today's CME hours to every year. 27,426 real bars (0.4%) on 1,267 dates fall outside its sessions: CME's older close at 17:15 New York (until about 2015), a few minutes after early closes, and shortened sessions it treats as holidays (Good Fridays with a jobs report in 2015, 2021, 2023 and 2026; days of mourning on 5 December 2018 and 9 January 2025). They are excluded and recorded in the manifest by reason and New York date. A strategy trading 09:30 to 15:45 loses only those special sessions. Building CME's exact historical hours is a possible later improvement.
- Also excluded and recorded: one bar at NQM8's expiry minute, and 114 bars of the session cut by the data end. 553,871 calendar-spread bars are not stored; the count is recorded.
- Databento marks 36 dates since 2014 as degraded; they are listed in the manifest.

**Result.** Snapshot `04d9e3b6…`, at `~/algoverify-data/snapshots/nq-databento-20261130`: 6,830,340 bars, 78 contracts, 4,252 sessions from 7 June 2010 to 27 November 2026, 101 MB; built in 16 seconds and re-validated on read.

**Checked in LEAN on real data.** The opening-range breakout (0026) agrees with the reference fill for fill and its equity reconciles: January to June 2024 (248 fills, the March and June rolls), 22 March to 16 April 2021 (Good Friday) and January to March 2012 (the old 17:15 hours, a roll). Writing the whole root for LEAN takes about 90 seconds per run; restricting it to the backtest window can wait until it matters.

**Verification.** 11 tests on made-up files in Databento's layout (vendor data never enters the repo); 12 injected bugs each caught, two after adding cases for an id naming two outrights and a session cut by the data end.
