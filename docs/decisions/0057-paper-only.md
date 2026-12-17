# 0057 — Paper trading only; the owner trades live outside AlgoVerify

Date: 2026-12-17. Status: accepted (owner, 17 Dec).

**Decision (owner).** AlgoVerify does not trade real money. The path for a strategy is:

1. The backtesting engine tests it through the gates (00 to 09).
2. If it passes, it runs in paper trading on the owner's IBKR paper account, with reconciliation (0055) and monitoring (0056) against the backtest.
3. If the paper period succeeds, AlgoVerify hands the strategy's algorithm to the owner, who runs it live on Interactive Brokers themselves, outside AlgoVerify.

Real-money trading from `live/` stays possible as a later extension, and is not built or planned now.

**What changes.**
- Phase A4 is "Paper trading". Its exit test is unchanged: thirty days of paper trading reconcile with a rerun over the same dates.
- A4 step 5 becomes the hand-over: a strategy that passed gates 00 to 09 and the paper period is given to the owner. It contains (owner, 17 Dec) both:
  - a rule sheet: the exact entry and exit rules, parameters, contract roll, costs assumed, the risk limits, the gate results and the paper reconciliation and monitoring;
  - a standalone Python program, the tested live version, that connects to the owner's own IB Gateway. The owner starts it on their live account; AlgoVerify never runs it. Its design (how it is packaged, which checks it keeps, how it refuses to start without the owner's limits) is step 5's, not built yet.
- Nothing in `live/` may send an order to a non-paper account. Until now `make paper` refused a non-paper account only under a config whose limits the owner had not set (0052); it now refuses one whatever the config (`deploy` in `live/run.py`), tested with limits set by the owner too. Deployments record `ibkr-paper` as the broker.
- The "Go live" and "Override" buttons in `design/app-live-trading.html` are not built. The screen is the paper-trading screen.
- `live/` keeps its name: renaming the module would touch every import and decision record for no change in behaviour.

**Unchanged.** Risk limits, the kill switch, the record, reconciliation and monitoring work as built: they apply to paper trading.
