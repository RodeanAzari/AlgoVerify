# 0023 — First futures market NQ; history from Databento

Date: 2026-12-01. Status: accepted (owner).

**Context.** A0 left two choices to the owner (`10-open-decisions.md`): which futures markets first, and the source of intraday futures history (Databento pay-as-you-go or a one-time FirstRate bundle, `12-owner-first.md`).

**Decision.**
- **NQ first**, the E-mini Nasdaq-100 future on CME: the market the owner trades most. Contract terms used by the code: quarterly months (March, June, September, December), last trade at 09:30 New York on the third Friday of the contract month, $20 per index point, 0.25 tick, CME equity futures hours. Other markets come later. NQ history also covers MNQ, which tracks the same index at a tenth of the size.
- **Databento** for history. It sells every individual contract, expired ones included, with contract definitions, which fits the futures snapshot format (0022).

**Spending.** Nothing is bought yet. Before any download, Databento's free cost estimate for the exact request is shown to the owner, who approves it (owner's rule: spend nothing until it is unavoidable). The estimate needs a free Databento account; the API key lives only in the owner's environment, never in the repo or logs.

**Consequences.** The synthetic data used until then is shaped like NQ (root `SYN_NQ`). The Databento adapter is written when the A1 exit test is near, so the purchase happens as late as possible.
