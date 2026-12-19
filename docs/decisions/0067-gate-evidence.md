# 0067 — Each gate's evidence on the trial page, in plain words and a chart

Date: 2026-12-19. Status: accepted (owner, 18 Dec: step 3 of the UI plan; "go for it", 19 Dec).

**Why.** The gates table gave a statistic, a value and a mark. The owner could not tell from it what a gate tested or why it failed.

**What is shown.** Under the gates table, one panel per gate that ran, in gate order, each linked from its row in the table. Each panel says what the gate tests and what it found, using the numbers the gate recorded, with one small hand-built SVG chart (`05-web-app.md`):

- 00: independent trades against the mark; each check (full years, look-ahead match) and each look-ahead rerun's agreeing fills.
- 01: fills matched on the known-answer cases, case by case.
- 02: the random-entry draws, how many did as well or better, and the p-value against the mark.
- 03: Sharpe at the stated costs (the run's own), at 2x and 3x, and one bar late, against the mark; break-even cost multiple, and "lost money at the stated costs" only when it is below 1.
- 04: profitable neighbours against the mark.
- 05: overfit probability, with walk-forward Sharpe in sample (blue) beside out of sample (aqua).
- 06: deflated Sharpe, with the run's Sharpe per session beside the best expected by chance over the trial count (grey), and the permutation test.
- 07: the largest year's share; P&L by year and by volatility tercile; crisis periods, those outside the window in one line.
- 08: the drawdown range across resampled paths (violet), the ruin share and the sizing figure, with "market impact not included".
- 09: the holdout Sharpe (aqua) on the development range.

An error shows its recorded reason and says an error is never a pass. A gate or a details shape the page does not know is shown as the list of values it recorded, never hidden. Marks and operators always come from the stored row.

**API.** `GateRow.details`: the gate's stored details, unchanged. Nothing is recomputed and nothing new is stored. The page reads only the keys it knows (`web/lib/gate-evidence.ts`).

**Words.** They describe the test and its result. A test fails the build if any gate's words contain buy, sell, hold, good, bad, should, recommend, safe or risky (CLAUDE.md rule 11).

**Tested.** `web/lib/gate-evidence.test.ts`: each gate's words and chart from details shaped as the futures gates record them; marks taken from the row; errors; the fallback; formats; no advice words. Planted bugs: 11 of 12 caught at first. The miss was a break-even of exactly 1 called a loss; it is now tested and caught. `tests/integration/test_viewer_api.py`: details reach the page whole. Browser tests (axe on every page) pass. Seen in a browser on the sample trial at 1440px and 390px: the charts scroll inside their panels on a phone, as the other charts do, and the page does not overflow.

**Also.** `infra/ui.sh` checked its ports by connecting to them, and on this WSL setup a connect to a closed local port hung for about two minutes per port. It now asks `ss` which ports are listening.
