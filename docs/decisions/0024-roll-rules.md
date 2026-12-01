# 0024 — Explicit futures roll rules

Date: 2026-12-01. Status: accepted (technical). Code: `pipeline/marketdata/rolls.py`.

**Context.** A1 requires "explicit roll rules" (`12-owner-first.md`). Futures snapshots keep every contract (0022); a strategy on a root must say which contract it holds each session.

**Choices.**
- **The strategy states its rule; there is no default.** Two rules exist:
  - `SessionsBeforeLastTrade(n)`: hold the nearest listed contract with more than `n` sessions left up to and including its last trading session. It uses only the calendar. With `n = 8`, NQ March 2024 rolls on 5 March.
  - `VolumeCrossover()`: roll to the next contract month once it traded more volume than the held one in the previous completed session. Equal volume is not a crossover. The first session holds the nearest listed contract by the calendar alone. It never rolls back.
- **No look-ahead.** A decision for a session never uses that session's bars. A test recomputes each schedule on the data as it stood on earlier dates and requires the same past.
- **Never hold a contract on its last trading session.** NQ stops at 09:30 New York that day, so both rules have left it by then; the volume rule is forced (`reason: expiry`) if volume has not moved.
- **Sessions after the snapshot** (an expiry beyond the data) are counted on `exchange_calendars` for the root's calendar. Exchange calendars are published in advance, so this is not market data; if the library cannot answer, the schedule raises.
- The schedule records why each session's contract was chosen (`start`, `rule`, `expiry`, `hold`) so every roll can be audited.

**Consequences.** On thin data the volume rule does what it says and can roll on past a contract that barely trades; a schedule is printed with its reasons so this is visible. How the schedule reaches LEAN, and the cost of each roll as two trades, is the next step.

**Verification.** 21 tests from the contract calendar and the generator's recorded most active contract, including look-ahead checks at four cut-off dates per rule. Ten injected bugs (off by one in `n`, same-session volume, ties rolling, holding on the last session, rolling back, two off-by-ones in counting sessions after the snapshot, starting on an expiring contract, holding an unlisted contract, an extra roll row) were each caught.
