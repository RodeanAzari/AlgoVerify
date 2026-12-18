# 0061 — The A4 exit check: reconciled paper sessions against versioned marks

Date: 2026-12-18. Status: accepted, with draft marks the owner has not set. A4 step 5 (`0057-paper-only.md`); A4's exit test is "thirty days of paper trading reconcile with a rerun over the same dates" (`docs/12-owner-first.md`).

**The command.** `make paper-exit TRIAL=<run id>` (`python -m live.exit_check`). It runs no backtest and writes nothing to the ledger: it reads what `make reconcile` (0055) already recorded and judges it.

1. Counted: the strategy's deployments on `ibkr-paper` that ran the trial's code and parameters, chosen as monitoring chooses them (0056). Others are listed as not counted, with the reason.
2. Each stopped deployment is judged by its latest `reconciliation_run` in the ledger and that run's report. A deployment still running is listed and not yet due. A stopped one never reconciled, or whose latest rerun did not finish, keeps the check from passing: otherwise a deployment that went badly could be left out.
3. Refused: a record whose SHA-256 differs from the one its reconciliation recorded, a report whose sessions differ from its ledger entry, or two deployments that reran the same session.
4. Marks, from `live/exit_config/<version>.json`: at least `min_sessions` sessions rerun in full; at most `max_unexplained` unexplained differences in all; live fills at most `max_mean_ticks` worse than the rerun on average over matched trades; no single matched trade more than `max_trade_ticks` from the rerun, either way.
5. Outcome: fail if any mark is broken; otherwise incomplete while sessions are too few or a stopped deployment lacks a finished reconciliation; otherwise pass. The report, `runs/live/exit_check/<trial>/report.json`, stays on this machine; the command prints counts, the outcome and the reasons. Exit code 0 on pass, 1 on fail or incomplete, 2 on refusal.

**Draft marks (version 1, `set_by_owner: false`).** 30 sessions ("thirty days" read as thirty sessions rerun in full; sessions cut short are not counted), 0 unexplained, 1 tick mean, 4 ticks on any trade. LEAN's rerun includes 1 tick of slippage, so a live market order filled at the touch shows as about 1 tick better. These are placeholders: the owner sets the marks in a new version before the exit test counts.

**Tested** by unit tests on the judgement and on reading reports (each mark exactly at and past its limit, a better fill past the per-trade mark, a broken mark with too few sessions, an unreconciled or unfinished deployment, a running one, a session twice, a superseded reconciliation, a changed record or report), and through the ledger with a deployment from the fake broker reconciled by the reference simulator. Thirteen planted bugs were each caught. Not run on a real paper record: none exists yet.
