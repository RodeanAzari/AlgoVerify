# 0007 — Running LEAN, its data files, and the phase 1 known-answer test

Date: 2026-11-26. Status: accepted (technical). Code: `engine/`.

**Context.** Phase 1 needs LEAN in Docker, inside a sandbox, on our snapshot data, and a hand-coded textbook strategy that behaves as expected (`08-roadmap.md`).

**Choices.**
- **Image.** `quantconnect/lean`, pinned by digest in `engine/runner.py`; the digest is the engine version. It is about 42 GB unpacked. It is run directly (`--config`), without the Lean CLI, which needs a QuantConnect account.
- **Licensed sample data.** The image ships equity sample data marked "provided by AlgoSeek, all rights reserved". Our data is mounted over `/Lean/Data/equity/usa`, which hides it; it is never read or copied. LEAN's market-hours and symbol-properties databases (part of LEAN's Apache-2.0 source) are used from the image.
- **Data files** (`engine/lean_data.py`): daily zips with as-traded prices in ten-thousandths; map files whose last row is the last trading session for a delisted security; factor files laid out like LEAN's sample AAPL file (a row on the session before each ex-date, with that close as reference price, carrying the cumulative factors of all later actions). Factors are exact fractions written to 28 digits. Output is byte-for-byte reproducible.
- **Sandbox** (`docs/06`): no network, read-only root, tmpfs `/tmp`, all capabilities dropped, no-new-privileges, non-root user (the host user, so results are writable), CPU, memory, process and wall-clock limits, data and algorithm mounted read-only, one writable results folder.
- **Fail loud.** A run is an `EngineError`, never a result, on: non-zero exit, timeout, missing or oversized result file, run state other than "Completed" or carrying a runtime error, any failed data request, no data read at all, or an unfilled order. LEAN reports a run that read no data as "Completed", and silently continues when data is missing (its default benchmark asks for SPY; a symbol benchmark asks for hourly data), so these checks are needed. Error messages never include stack traces, which can contain strategy code.
- **Behaviour observed and relied on** (in Raw normalisation): a market order placed at a daily close becomes market-on-open and fills at the next session's open; splits and dividends arrive at midnight on the ex-date, before the open; after a delisting warning on the last session, LEAN liquidates at that session's close, dated the next calendar day.
- **Known-answer test.** A 50/200-day moving-average crossover (`engine/algorithms/sma_crossover`), signals on as-traded closes with the window rescaled on splits (no look-ahead), lots of 10, no fees, constant benchmark. `engine/reference.py` simulates the same rules independently. On seed-3 synthetic data, four stocks covering a split, a reverse split, dividends and a delisting while held, every fill (date, quantity, price) and the final equity match exactly.
- **CI.** Hosted runners lack disk for the image, so tests marked `lean` run locally only (`make test`), and CI prints a notice saying so.

**Consequences.** Running the engine tests needs the 42 GB image locally; the first `make test` on a new machine pulls it. Fractional shares after a reverse split are not modelled yet (the strategy trades in lots of 10). Ticker changes are refused by the converter until needed.
