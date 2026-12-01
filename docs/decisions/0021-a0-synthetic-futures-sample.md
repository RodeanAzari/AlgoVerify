# 0021 — Phase A0: a synthetic futures sample in the LEAN sandbox

Date: 2026-12-01. Status: accepted (technical). Code: `engine/futures_sample.py`, `engine/algorithms/futures_sample/`, `engine/runner.py`. Command: `make sample-futures`.

**Context.** A0's exit test is "a sample futures backtest runs from one command" (`12-owner-first.md`). The owner has not chosen futures markets or a data source yet (`10-open-decisions.md`) and spends nothing until a cost is unavoidable (0020). The LEAN image's futures data is AlgoSeek-licensed and is never read (0007).

**Choices.**
- **Synthetic data, as in phase 1 (0004).** A seeded random walk on ES's 0.25 tick, one minute bar for every minute of the CME equity futures sessions from `exchange_calendars` (`CMES`: 18:00 to 17:00 New York, early closes included). ES is used only because LEAN's symbol database knows its $50 multiplier and tick; it implies no market choice.
- **One fixed contract**, ES March 2024, added with `add_future_contract`. No continuous contract and no roll; rolls are A1.
- **Layout from LEAN's futures readme.** `minute/es/YYYYMMDD_{trade,quote,openinterest}.zip`, entries named `YYYYMMDD_es_minute_<type>_202403.csv`, times in milliseconds after midnight UTC on the file's UTC date (LEAN's CME data time zone is UTC). The folder is mounted read-only over `/Lean/Data/future/cme`, which hides the licensed files and LEAN's own margin files, so the sample writes `margins/ES.csv` with synthetic values.
- **LEAN asks for more than trades.** Quote files for each session date, and open interest for every calendar day of the backtest plus one either side. A missing file fails the run (the runner's existing rule), so all three are written. Quotes: bid at the trade price and ask one tick above, so a market buy pays one tick.
- **Observed fills.** A market order fills against the quote bar of the minute before: buys at that minute's ask close, sells at its bid close. A scheduled exit at 15:45 on an early-close day (15 Jan, 19 Feb 2024) fills at the next regular open. The LEAN test checks every fill against the synthetic quotes and the final equity against the fills.

**Consequences.** Nothing here is the A1 adapter: real data, every contract, roll rules and the futures spec come next. Sunday-evening bars sit in files LEAN does not request when extended hours are off; the A1 adapter must decide which file date holds which bar, tested against LEAN. The session-close equity rule (0018) was observed on stocks; futures sessions close at 17:00 New York and need their own check before gates use futures equity.
