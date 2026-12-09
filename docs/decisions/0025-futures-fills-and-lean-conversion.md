# 0025 — Futures fills from trade bars with stated slippage; LEAN conversion

Date: 2026-12-01. Status: accepted (owner chose the fill basis; conversion is technical). Strategy fills changed 9 Dec: a futures market order now fills at the next traded bar's open (0054); the observations below describe LEAN's default model, which `futures_contracts_check` still uses. Code: `engine/lean_futures.py`, `engine/algorithms/futures_contracts_check/`.

**Context.** One-minute trade bars (Databento OHLCV-1m, 0023) carry no bid or ask. LEAN normally fills futures market orders at the quote.

**Owner's choice.** Buy trade bars only. Fills are priced from trade bars plus a stated slippage in ticks each side and a commission per contract, both set by the owner per strategy and stressed by gate 03's cost multiples. Quote data (BBO-1m) can be added later if wanted.

**Conversion.**
- Every contract of a root is written to LEAN's CME layout: one trade zip per UTC date holding an entry per contract that traded that day (`YYYYMMDD_nq_minute_trade_YYYYMM.csv`), with exact decimal prices from integer ticks.
- LEAN requests quote and open-interest files for every contract it trades, and the runner fails a run on any missing file. They are written empty, which states the truth (there are none), instead of inventing quotes or weakening the runner's check.
- The converter refuses a root whose tick size or multiplier differs from LEAN's own properties for the ticker, and a contract that expires outside its contract month (LEAN names entries by expiry month; crude oil will need its own check).
- Margins are not in the snapshot. The caller states initial and maintenance margin per contract and the run records them.

**Observed in LEAN** (tests/engine/test_lean_futures.py):
- With trade bars only, a market order fills at the close of the contract's last completed minute bar, exactly, on both contracts.
- A contract with no bars when an order is placed is not an error to LEAN: the order waits and fills at the end of the contract's next bar in regular hours. That is what the market allowed, but it moves the fill away from the decision. The strategy template must report every fill that lands later than the minute it was ordered.

**Verification.** 5 tests including one LEAN run trading two NQ contracts, checking every fill price and the one late fill against the snapshot. Seven injected bugs: six caught (entry month, high and low swapped, seconds instead of milliseconds, open-interest days, multiplier check removed, New York instead of UTC dates); writing prices through a float gives identical text for NQ prices and was not caught.
