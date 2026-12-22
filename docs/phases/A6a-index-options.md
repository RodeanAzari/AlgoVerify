# Phase A6, step 6a — index options

Goal: the engine reproduces Cboe's PutWrite (PUT) and BuyWrite (BXM) indices from raw data within a
tolerance the owner has set.

## Implements

`docs/11-options.md`, build order step 6a. Decision 0077.

## Out of scope for this phase

- Single-stock options and earnings trades (6b); same-day options and delta hedging (6c).
- NDX options and options on the NQ future: asked about, to follow once PUT holds (0077).
- Paper trading of options.

## Touches

`pipeline/marketdata/` (`index_options.py`, `opra.py`, `put_inputs.py`), `engine/put_reference.py`,
`pipeline/put_check.py`, and next the LEAN conversion in `engine/`. It relies on the holdout store
and the ledger and must not change them.

## Steps

1. Done: SPX data bought, development snapshot to 29 Nov 2024, PUT calculator and its check against
   Cboe (`make snapshot-spx`, `make put-check`). Final level 1.0048 of Cboe's.
2. Owner sets the tolerance for the exit test. Check: recorded in a decision, and `make put-check`
   judges against it.
3. SPX holdout copy, only into the holdout store. The 2025-02-19 close file maps one instrument id
   to two symbols, which the reader refuses: find out why before building. Check: the copy exists,
   and no job but gate 09 can read it.
4. LEAN's index-option path: SPX snapshot into LEAN's format, with fills, settlement and margin as
   `docs/11-options.md` states. Check: LEAN agrees with the PUT reference on the same data.
5. BXM. It needs the S&P 500's daily dividends and its 11:30-13:30 VWAP, which are not bought: quote
   them to the owner first. Check: the BXM comparison, within the tolerance.

Write acceptance tests for steps 4 and 5 before the code, from Cboe's methodology and hand-worked
cases.

## Done when

- [ ] PUT and BXM are reproduced from raw data within the owner's tolerance.
- [ ] The tests that `docs/11-options.md` lists as "must always pass" pass for what 6a builds.
- [ ] `make verify` passes.

## Open questions

- The tolerance (asked 22 Dec 2026).
- Whether to buy BXM's inputs.
- Steps 3 and 4 leave design choices open (id mapping, LEAN data format, fill model). Settle each
  with the owner before building that step.
- From `docs/10-open-decisions.md`: default fill assumption, margin regimes, options pass marks.
