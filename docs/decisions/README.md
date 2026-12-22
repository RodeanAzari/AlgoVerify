# Decision records

One short file per decision that is costly to reverse: `NNNN-title.md` with context, options, the choice and its consequences.

To change a decision, write a new record. In the old one, only the Status line changes.

## Index by area

What is built, and the record that explains it.

- **Ledger:** canonical JSON and hash chain (0001), append-only Postgres table with row-level security (0003), anchors in a MinIO object-lock bucket (0005), backups (0059).
- **Spec:** `pipeline/spec/schema.py` (0002). Stock or futures; one root, a stated roll rule, slippage in ticks, commission per contract. JSON only.
- **Runs:** `run_trial` records before running (0008); one equity value per exchange session (0018); a trial's extra runs are made when their gate is reached (0041); gated trials are cut at the holdout (0043); a quicker LEAN conversion and side-by-side runs (0064).
- **Gates, common:** runner and thresholds (0009, 0010), results recorded with the run (0012), publishing a thresholds version (0044; version 3 is published in `algoverify_owner`), gate 01 by known answers (0050), statistics conventions (0013).
- **Gates, statistics:** deflated Sharpe and trial history (0014, 0015), PBO and its grid (0016, 0017), random entries on stocks (0019).
- **Gates on futures** (`pipeline/gates/futures.py`): 00 (0029), 02 (0028), 03 (0030), 04 (0031), 05 (0032), 06 (0033), 07 (0034), 08 (0035).
- **Holdout:** store (0045), one read per strategy (0046), gate 09 (0047), A3 exit check (0049).
- **Stock data:** snapshot format (0006), synthetic data (0004), LEAN conversion (0007). Reference simulator: `engine/reference.py`.
- **Futures data:** snapshot format (0022), roll rules (0024), fills and LEAN conversion (0025, 0054), Databento adapter (0027), micros (0070), crypto and FX roots (0074), costs (0075), volatility indices (0073).
- **Options data:** SPX snapshot and the PUT check (0077).
- **Strategies:** NQ opening-range breakout with an independent reference (0026) and its real trial (0060); Donchian trend (0076).
- **Research:** research mode (0036), counted optimiser (0037), A2 exit harness, 15 of 15 rejected (0042).
- **Viewer:** results store (0038), read API (0039), pages (0040), portfolio (0048), trial chart and `make ui` (0066), gate evidence (0067), live run page (0068), home page (0069).
- **Paper trading:** controls and kill switch (0051), IBKR runner (0052), reconciliation (0055), monitoring (0056), paper only (0057), screen (0058), exit check (0061), rule sheet (0062), hand-over program (0063), MNQ (0071).
- **Direction:** owner-first build (0020), Strategy Lab (0053), later phases (0065, 0074), personal tool (0072).
