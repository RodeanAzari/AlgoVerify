# 0022 — Futures snapshot format: every contract, minute bars, prices in ticks

Date: 2026-12-01. Status: accepted (technical). Code: `pipeline/marketdata/futures.py`.

**Context.** Phase A1 needs a futures intraday data adapter "with every individual contract and explicit roll rules" (`12-owner-first.md`). The owner has not chosen markets or a vendor yet (`10-open-decisions.md`), so the format comes first and must fit any vendor's 1-minute bars.

**Choices.**
- A separate snapshot kind beside the equity one (0006): same rules (Parquet tables, canonical manifest listing every file's SHA-256, `snapshot_id` = SHA-256 of the manifest, written once, every rule checked on write and read, errors carry keys and times only). The manifest adds `"kind": "futures"` so one kind can never be read as the other.
- Tables: `roots` (calendar, tick size, multiplier, currency), `sessions` (per calendar: label date, open and close in UTC), `contracts` (root, `YYYYMM` month, first and last trading session; expired contracts included) and `bars` (one-minute trade bars per contract).
- **Prices are integers in ticks of the root's tick size.** Exact for any tick (ES 0.25, ZN 1/64 = 0.015625), and a vendor price off the tick grid is refused by the adapter instead of rounded. Negative prices are allowed (crude oil, April 2020). Tick size and multiplier are plain decimal strings.
- **A missing minute had no trades and stays missing.** Futures have quiet minutes, especially in back months and overnight, so a gap is not an error and is never filled. Code that needs a price in a quiet minute must state its rule. A bar outside its calendar's sessions (half-open `[open, close)`) or outside its contract's trading life is refused.
- No continuous series is stored. Continuous prices and rolls change with the roll rule, so they are derived from the contracts by an explicit rule, as adjusted equity prices are (0006).
- Sessions are stored per calendar so roots on different exchange hours can share a snapshot.

**Not yet.** Open interest and daily settlement prices: needed only if a roll rule or margin model uses them, and not every vendor supplies them. Adding a table is a format version change.

**Verification.** 32 tests: round trip with dtypes, identical data gives the same id and any change a new one, tamper and extra-file refusal, and each validation rule refused by name. Eleven injected bugs (close made inclusive, wrong search side, first or last trading session check removed or off by one, overlap check, month range, zero tick, midnight dates, minute alignment, prices in error messages) were each caught.
