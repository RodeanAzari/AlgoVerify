---
paths:
  - "live/**"
  - "tests/live/**"
---
# Rules for paper trading (`live/`)

Details: `docs/12-owner-first.md` ("Paper and live trading"), decisions 0051 to 0063 and 0071.

- Paper only (CLAUDE.md rule 16). Nothing sends an order to a real-money account, whatever the config.
- Nothing in `api/`, `pipeline/` or `engine/` imports `live/`; a test enforces it.
- Risk limits and the kill switch are checked in code before every order, never left to the strategy.
- The market is always named (`MARKET=`), never defaulted: NQ is ten times MNQ (0071).
- `deployment_started` is in the ledger before the first call to the broker (rule 1).
- Alerts and logs carry no strategy content and no credentials.
- Risk limits, exit marks and monitoring marks are the owner's, in a new config version. Never edit a version or fill in a value for them.
- Tests use the fake broker. Never connect to IB Gateway from a test.
