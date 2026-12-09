# 0052 — Paper and live trading connect to IBKR directly, not through LEAN

Date: 2026-12-09. Status: accepted (owner, 9 Dec: "option 2, lets just use ikbr directly"). Phase A4, step 2.

**Context.** docs/12 planned paper and live trading through LEAN's Interactive Brokers plugin, on the understanding that the engine and the plugin are open source (docs/10, first row). The plugin's source is public, but it does not run without a paid QuantConnect licence. Read on 9 Dec 2026 in `QuantConnect.InteractiveBrokersBrokerage/InteractiveBrokersBrokerage.cs` (github.com/QuantConnect/Lean.Brokerages.InteractiveBrokers, master): `Initialize` calls `ValidateSubscription()`, which posts to QuantConnect's `modules/license/read` for product 181 with the API user id and token, the machine name, user name, domain, operating system and the IP and MAC address of every network interface that is up. With no valid, unexpired licence it logs an error and calls `Environment.Exit(1)`. QuantConnect's pricing page, read the same day, shows live trading on the owner's own machine ("On-Premises") only on its Institution tier; the page loads its prices in the browser, so no price was read.

**Options put to the owner.** 1: ask QuantConnect for a price and keep step 2 as planned. 2: connect to IBKR directly from `live/`. 3: paper trade in QuantConnect's cloud on a lower tier. Removing the licence check from the plugin was not offered.

**Choice: 2.**
- LEAN stays the backtest engine for every gate. Paper and live trading do not run in LEAN.
- Each strategy that trades gets a live version in Python in `live/`, fed one bar at a time, like `engine/futures_reference.py` re-implements the NQ opening-range strategy. A test shows it makes the same trades as the LEAN algorithm on the same bars before it is deployed.
- Reconciliation (gate 11, A4 step 3) compares paper fills with a LEAN rerun over the recorded bars, so a difference between the two versions shows up as a failed check.
- The risk guard becomes plain Python between the strategy and the broker, with the same rules as 0051. Ledger records, the config and the kill command stay.
- The connection uses `ib_async` (BSD-2-Clause, 3.1.0 on 9 Dec 2026), behind a small interface so tests run against a fake broker. IB Gateway stays IBKR's own program.

**Consequences.**
- No QuantConnect account, licence or telemetry.
- Two versions of each traded strategy to keep in step; the tests and gate 11 are what keep them honest. The AI layer (A5) builds the LEAN version; a live version is written by hand for now.
- docs/10's first row is corrected: the engine is open source and runs directly; the IBKR plugin needs a paid licence and is not used.

**Owner, 9 Dec, later:** the account has market data ("I think": the runner checks that prices are real-time, not delayed, and refuses to trade on delayed prices); IB Gateway is run on Windows and logged in by hand for now, not in Docker; the LEAN guard (`live/lean/`, `live/deploy.py`, `live/simulated.py`) is removed once the Python guard is in use. The alert when IB Gateway is logged out or the connection drops (the weekly Sunday login included) is a Windows desktop notification, carrying no strategy content; the owner is at the computer every day. A phone push is reconsidered before anything trades real money.

**Built 9 Dec: the guard** (`live/guard.py`, tests `tests/live/test_guard.py`). `Guard.refusal(order, held, open_orders)` and `Guard.check(now, value, kill_at)` carry 0051's rules unchanged, with `Decimal` money and whole-contract orders; `read_kill_time` reads the kill file. It holds no broker connection: the runner sends orders, cancels and flattens. Two gaps 0051 could not test in LEAN are now tested: a loss of exactly the limit stops, and the session turns at 18:00 New York, summer time included. One rule added: an order for no contracts is refused. 17 planted bugs, each caught.

**Built 9 Dec: bars, the record and the IBKR adapter** (piece 3).
- `live/bars.py`: minute bars from IBKR's five-second trade bars in the snapshot's form (UTC minute start, whole ticks, no bar without trades); `parts` counts the five-second bars received, so feed gaps are recorded. 12 planted bugs caught.
- `live/broker.py`: the `Broker` interface (subscribe, events, market orders with a reference, cancel, positions in subscribed contracts) and its events, in `Decimal` and UTC.
- `live/record.py`: every event and minute bar in `events.jsonl`, numbered, fsynced before the runner acts; reading back checks numbering, kinds, fields and types and reports a cut-short end. 9 planted bugs caught.
- `live/ibkr.py` on `ib_async` 3.1.0: only this deployment's orders are reported (order id placed here and its reference; the day's other executions replayed on connecting are ignored); a commission without an amount is a broker message, never zero; 1100 and a closed socket are `Connection(False)`, 1101/1102 `Connection(True)`. A report that cannot be read is kept and raised from `events`, because `ib_async` would drop an exception raised in its callback. Tested with `ib_async`'s own objects and events, network calls replaced; 13 planted bugs caught. Not yet run against IB Gateway: assumed, to check in paper, that real-time bars need a live subscription, that order ids do not repeat across sessions for a client id, and the message codes above.
