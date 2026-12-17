# 0058 — The paper-trading screen and its own server

Date: 2026-12-17. Status: built (A4 step 4b). Owner, 17 Dec: a read-only server inside `live/`, and screens without action buttons for now. Code: `live/viewer.py` (`make live-viewer`, `make live-schema`), `live/openapi.json`, `web/app/app/paper/page.tsx`, `web/lib/live.ts`, `web/lib/paper.ts`, `RangeChart` in `web/components/charts.tsx`.

**Why a second server.** Rule 16 keeps paper trading inside `live/` and out of the customer product. The main viewer API (`api/`) is the one that will serve customers, so it never reads paper-trading data. A small server in `live/` serves it instead, on 127.0.0.1:8001, GET only, no telemetry, no caching, one workspace from config (the owner's database and `local` by default). The web page calls it from the server side only; the browser never talks to it. Its types are generated from `live/openapi.json` into `web/lib/live-schema.ts`, and `make typecheck` and a test refuse a stale copy, as for the main API.

**What it serves.**
- `/live/overview`: each deployment from the ledger (start, stop, reason, fills, config version, risk limits), with its latest reconciliation's counts and mean tick difference (0055); the latest kill switch; each monitoring report (0056).
- `/live/deployments/{id}`: one deployment and its latest reconciliation's trades, matched, missed, extra and unfilled, in time order. Another workspace's deployment is a 404 (rule 10).

**The page.** One owner page, `/app/paper`, from `design/app-live-trading.html`, with the range panel of `design/app-monitoring.html` inside it (docs/05 already put Track A's monitoring inside this page). The rest of the monitoring design (plan slots, a read-only broker link, email alerts) is the customer product's, Track B. Changes from the design:
- Paper only (0057): the title is "Paper trading", the page says AlgoVerify never trades real money, and "Go live", "Override" and the go-live checklist are not built. "Stop all strategies" is not a button: the page names `make kill`.
- The chart is P&L in dollars since the first session, not a return (0056 explains why), against the band between the configured percentiles and the dashed median.
- Figures the server cannot know are left out rather than shown as placeholders: today's P&L by strategy, open positions, orders today, re-authentication due, market data.
- With the server stopped, the page says so and how to start it; with nothing on record, how to start a deployment.

**Checked in a browser** on a throwaway database with a fake paper deployment, reconciled and monitored, at 1440 and 390 wide: no sideways page scroll (tables and the chart scroll inside their panels), no axe violations (WCAG 2 A and AA), no console errors. Also with the server stopped and with an empty workspace. The throwaway database and bucket were dropped.
