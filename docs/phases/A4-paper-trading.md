# Phase A4 — paper trading

Goal: a strategy trades on the owner's IBKR paper account and its fills reconcile with a rerun, so
the owner can decide what to trade live outside AlgoVerify.

## Implements

`docs/12-owner-first.md`, "Paper and live trading", and gate 11 of `docs/03-validation-pipeline.md`.
Decisions 0051, 0052, 0055 to 0058, 0061 to 0063, 0071.

## Out of scope for this phase

- Real-money orders (0057).
- Paper trading of crypto, FX or options roots. The runner lists NQ and MNQ only (0071, 0074).
- Changing the opening-range algorithm: its code hash ties deployments to the MNQ trial (0074).

## Touches

`live/` only. It relies on `pipeline/` for trials and the ledger, and on LEAN for the rerun. The
code for steps 1 to 5 of the original plan is built and tested against a fake broker; nothing has
completed a run on IBKR.

## Steps

Acceptance tests are not written first here: the code exists, and what remains is running it.

1. Owner: CME level 1 data on the paper account (error 354 on 20 Dec) and IB Gateway in paper mode
   on port 4002, logged in by hand. Check: `make paper MARKET=MNQ` receives real-time bars.
2. On the first run, check each item 0052 lists as assumed: IB Gateway reachable from WSL; order
   ids; message codes 1100, 1101, 1102, 354 and 10167; the late-start rebuild on a real day;
   `make kill` closes a real paper position and stops the runner; the Windows notification shows.
   Check: what was seen for each one is in a new decision record.
3. Reconcile the first stopped deployment. Check: `make reconcile ID=<id>` finishes and every
   difference is explained.
4. Owner sets the marks, each as a new config version. Check: `set_by_owner` is true (in
   `live/config/`, `risk_set_by_owner`).
5. Run the paper period, reconciling every deployment. Check: `make monitor TRIAL=<id>` after each.
6. Judge it. Check: `make paper-exit TRIAL=<id>` exits 0.
7. Once the Python guard has been used in paper, remove the LEAN guard (`live/lean/`,
   `live/deploy.py`, `live/simulated.py`) and its tests (0052). Check: `make verify`.

## Done when

- [ ] `make paper-exit` passes for a trial under marks the owner set: thirty sessions, reconciled.
- [ ] The kill switch has been shown to work on a real paper position.
- [ ] `make verify` passes.

The hand-over (`make rule-sheet`, `make handover`) is for a strategy that has also passed gates 00
to 09 (0057). No strategy has.

## Open questions

- The risk limits, exit-check marks and monitoring alert (the owner's; `docs/10-open-decisions.md`).
