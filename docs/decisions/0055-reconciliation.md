# 0055 — Reconciliation: a deployment's fills against a LEAN rerun on its recorded bars

Date: 2026-12-16. Status: accepted (owner chose "A4 steps 3-4 first" on 16 Dec). A4 step 3, gate 11's reconciliation (`03-validation-pipeline.md`, "Live reconciliation"; `0052-ibkr-direct.md`).

**Why.** Paper and live trading run a Python version of each strategy (0052); the gates ran the LEAN version. Reconciliation reruns the LEAN version over the minute bars the deployment recorded and compares its fills with the broker's, trade by trade. Both saw the same bars, so a difference in decisions means the two versions differ, and a difference in price on the same trade is execution.

**The command.** `make reconcile ID=<deployment id>` (`python -m live.reconcile`), after the deployment has stopped.

1. Refusals, before anything is written: the deployment has no `deployment_started` in the workspace, or no `deployment_stopped` yet; the LEAN algorithm's code hash differs from the one the deployment recorded; or the parameters hash differs. A partly written last line in the record is allowed and reported.
2. Bars: every `minute_bar` and `history_bar` in `runs/live/<id>/events.jsonl`, as a futures snapshot whose sessions and contracts come from the exchange calendar (`live/schedule.py`). Nothing is filled in; a duplicated minute is an error.
3. Sessions rerun: those whose held contract has a recorded bar starting at or before 09:30 New York and one starting at or after 15:45. A late start qualifies, because the rebuilt history begins at 09:30. A session cut short (kill switch, loss limit, an error) does not, and is added to LEAN's skipped sessions with the early closes. It is listed as not rerun.
4. `reconciliation_run` goes to the ledger before LEAN starts. It is not a trial: nothing about the strategy changed. Its payload names the deployment, the SHA-256 of the record, the sessions rerun and not rerun, and the parameters hash; it is also kept readable in `live_events` (migration 0013).
5. LEAN runs the algorithm the deployment recorded, with the same costs as its trials (1 tick slippage, $2.25 commission).
6. The report, `runs/live/<id>/reconciliation/<ledger seq>/report.json`, stays on this machine with the record. The command prints counts and the path, no prices.

**Pairing.** For each order the runner asked for, the rerun's fill should be at the end of the contract's first recorded bar starting at or after the minute of the request (0054's rule, applied to the request time). The 15:45 close is requested at 15:45 and fills on the 15:45 bar; an entry decided on the bar ending at T is requested just after T and fills on the bar starting at T. A rerun fill and a live order are matched when contract, signed quantity filled and that time agree. Everything else is listed:

- matched: with the price difference in ticks, positive when the live fill was worse (bought higher or sold lower). LEAN's price includes its 1 tick of slippage.
- missed, a rerun fill with no live order. Explained when an `order_not_sent` (due before a late start), an `order_refused` or an unfilled live order is due at the same time, or the fill comes after the deployment began stopping.
- extra, a live order with no rerun fill. Explained when its session was not rerun or it was sent while stopping (a flatten).
- unexplained: everything else. This is the number to watch.

**Not decided here.** How many unexplained differences, and how large a price difference, still count as "reconciled" for the 30-day exit test is a threshold, so it goes in versioned config, set by the owner (step 5). This step reports; it passes and fails nothing.

**Tested** against records written by the runner with the fake broker on synthetic data (unit tests, with the independent reference simulator standing in for LEAN) and once through LEAN itself (marked `lean`). Not yet run on a real paper record.
