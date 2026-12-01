# 0019 — Gate 02: random entries with the same holding periods

Date: 2026-12-01. Status: accepted (owner, 1 Dec: simulator, what is kept, statistic; the rest technical). Code: `pipeline/gates/baseline.py`. Mark: decision 0010 (one-sided p <= 0.05, p = (k+1)/(n+1), at least 1,000 draws).

**Context.** docs/03 asks whether the strategy beats random entries with the same holding period. Hundreds of LEAN backtests per trial would take hours.

**Choices (owner).**
- **Simulator.** Draws are not LEAN runs. Each trade is repriced in Python from the data snapshot, and the strategy's own trades go through the same code, so both sides are priced alike. A test checks the repricer against the reference simulator, which matches LEAN exactly.
- **What a draw keeps.** Each trade keeps its symbol, direction, position value and holding period, and when in the session it entered and exited (open or close). Only the entry date moves, uniformly over the sessions where the whole holding period fits inside the backtest window and the security's listed life.
- **Statistic.** Total net P&L: the sum over trades of position value times net return, after costs. With trade count and sizes fixed, this is the same test as mean P&L per trade. Positions are not limited by capital, so overlapping draws need no capital model.

**Technical choices.**
- **Trades from fills.** Per security, a trade runs from flat to flat. A fill that goes through zero closes one trade and opens the next at the same price. Adding to or reducing an open position is not supported yet and makes the gate an error. A position still open at the backtest's last session is valued at that session's close and counted in the details.
- **Matching a fill to the data.** A fill must be at the as-traded open of the session on its New York date, or at the close of the latest session on or before that date (a delisting sale is dated the next day). Anything else is an error. LEAN's fill time is not used; it reports 16:00 for fills at the open.
- **Pricing.** Value V = shares × entry price. Shares change on each split with an ex-date after the entry session, up to and including the exit session. A cash dividend with an ex-date in that interval is received on a long position and paid on a short. Cost is `per_side_bps` (the spec's) on the entry value and on the exit value.
- **Draws.** 10,000, from a generator the gate builder seeds from the run's seed. p = (k+1)/(n+1), where k counts draws whose P&L is at or above the strategy's: ties count against the strategy.
- **Details.** Counts only (trades, draws, k, positions open at the end) and the cost used. No P&L or prices, since they are strategy content and vendor data.

**Not built.** The factor check and the benchmark and buy-and-hold comparison (docs/03, reported without marks). Scaling into and out of positions.

**Consequences.** Alone, gate 02 passes a strategy with no edge at most about 5% of the time; gate 06 handles multiple testing. Measured on synthetic data (1,000 random-entry strategies, 1 Dec 2026): 2.2% passed and the mean p was 0.496, with both tails thin. A strategy's trades on one security never overlap, but draws may, since there is no capital model, so draw totals spread wider. The gate is therefore conservative against false passes and loses some power against real edges. Changing what a draw keeps or the statistic changes verdicts, so it would be a new decision and a new thresholds version.
