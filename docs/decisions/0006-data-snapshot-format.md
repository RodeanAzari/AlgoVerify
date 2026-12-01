# 0006 — Data snapshot format and synthetic data

Date: 2026-11-26. Status: accepted (technical). Code: `pipeline/marketdata/`.

**Context.** A run pins one data snapshot (`02-architecture.md`). Phase 1 runs on synthetic data and vendor data arrives in phase 2 (0004), so the format must fit both, keep as-traded and adjusted prices apart, and carry delisted names and point-in-time index membership.

**Choice.**
- A snapshot is a directory of Parquet tables plus `manifest.json`: `sessions`, `securities` (with `listed_on` and `delisted_on`), as-traded `prices` (OHLCV), `splits`, `dividends` and `membership` (`[from_date, to_date)`). Column rules are in `pipeline/marketdata/snapshot.py`.
- Prices and dividends are integers in ten-thousandths of a dollar; split ratios are two integers. Nothing is lost to floating point.
- Dates are exchange session labels: tz-naive `datetime64[ns]` at midnight. They are not instants, so the UTC rule for timestamps does not apply. The unit is fixed so the same data always gives the same bytes.
- Sessions come from `exchange_calendars` (XNYS) and are stored in the snapshot, which makes it self-contained.
- `snapshot_id` is the SHA-256 of the canonical manifest, which lists the SHA-256 of every file. The id identifies those bytes: rewriting identical data with another Parquet library version may give a new id. Snapshots are written once and never overwritten.
- Adjusted prices are never stored. They are derived by backward adjustment (CRSP convention), because they change when a new action appears and must not reach signals.
- Every rule is checked on write and on read. A gap in a security's sessions is an error, not something to fill. Real data with trading halts will need an explicit, recorded way to handle them when the vendor adapter is built.
- Error messages carry keys and dates, never prices, so vendor data cannot leak into logs.
- Synthetic data: a seeded `numpy.random.Generator`, with late listings, bankruptcies, takeovers, splits, reverse splits, quarterly dividends, and a top-N market-cap index rebalanced monthly on the previous session's close. The manifest records seed, parameters, generator version and the numpy and exchange_calendars versions.
- The package is `pipeline/marketdata`, not `pipeline/data`: `.gitignore` excludes every `data/` folder so data files never enter the repo, and that guard stays.

**Consequences.** Generated snapshots are reproducible from the manifest, given the same library versions. Converting a snapshot to LEAN's own data format is the next step. Full size (1990 to 2025, 200 securities, 1.4 million price rows) builds in about 3 seconds and reads with every check in under 1 second.
