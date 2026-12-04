# 0040 — The local viewer's pages

Date: 2026-12-04. Status: accepted. Owner, 4 Dec: Next.js and FastAPI, the sample database for now, read-only first (decision 0039).

The rest is technical. Code: `web/` (Next.js App Router, TypeScript strict), `make web`, `make e2e`, `make api-schema`. Rules: docs/05 and docs/12, "Results viewer".

**Pages.**

| Page | Route | Design |
|---|---|---|
| Strategies | `/app/strategies` | `app-strategies.html` |
| Research ledger | `/app/ledger?strategy=` | `app-research-ledger.html` |
| Audit report | `/app/strategies/{id}/trials/{n}` | `app-audit-report.html` |
| Research | `/app/research`, `/app/research/{strategy}?run=` | `app-research.html` |
| Optimiser | `/app/optimiser`, `/app/optimiser/{sweep}` | `app-optimiser.html` |

**Choices.**
- **Server-rendered, the API never reaches the browser.** Pages are server components that call the API on 127.0.0.1:8000 with `no-store`. The web server binds to 127.0.0.1:3000. The one client component is the sidebar (phone drawer and current page). Headers: `no-store`, `X-Frame-Options: DENY`, `nosniff`, no referrer, no `X-Powered-By`.
- **No telemetry.** Every script and the Makefile set `NEXT_TELEMETRY_DISABLED=1`.
- **Types from the schema.** `api/openapi.json` is generated from the app (`make api-schema`) and committed; a test checks it matches the code. `web/lib/api-schema.ts` is generated from it with openapi-typescript, and `make typecheck` fails if it is stale.
- **One copy of the tokens.** The app imports `design/tokens.css` itself; Turbopack's root is the repo so it can. Fonts are self-hosted from @fontsource packages, so no page calls Google.
- **Numbers.** Every number goes through `web/lib/format.ts`. Decimal strings (money, prices, points) are formatted without floating point. Times are UTC and say so.
- **The sweep's recorded bar is per session.** The sweep stored gate 06's bar before and after in per-session units; the API now returns both annualised (`bar_before`, `bar_after`) with the pipeline's `annualised`, so they sit beside `bar_now` in the same units.
- **Research runs never read as passes.** A completed research run shows "completed, no gates". A run whose ending was not kept says so, and its report does not claim that no gate failed.
- **Versions.** Node 26 (any 24 or later), pnpm 12, Next.js 16.5, React 19.3, TypeScript 6.0 (typescript-eslint supports below 6.1; openapi-typescript asks for 5 and works with 6.0).
- **Tests.** Vitest for formatting, gate marks, ending wording, chart scales and the heatmap grid, each with bugs injected and caught. Playwright (`make e2e`) opens every page at 1440 and 390 px against the sample database: status 200, the disclaimer, no sideways scroll, and no serious axe violations (WCAG 2 A and AA). It also checks unknown ids are 404s, the phone menu and the headers.

**Where the pages differ from the designs.**
- No action buttons (owner: read-only first). The research page's parameter form is a read-only list; the "Next step" panels point to the command line.
- No search box and no icons in the sidebar. Portfolio, Live trading and Settings are shown but are not links (A3, A4, later). "Recent" is not built.
- Strategy names are their ids: the ledger has no display name.
- Not shown, because nothing records them yet: holdout status, deflated Sharpe, break-even cost, the "best of N by chance" histogram and the parameter heatmap on the report, buy-and-hold, and in-sample and out-of-sample bands on the equity chart.
- The per-trade chart on the price bars waits (decision 0039). Trades are in points per contract before costs; the run's net P&L is in dollars.
- The trades list shows the latest 20 trades; the ledger shows every trial.
- Narrow screens: below 760 px the sidebar becomes a menu button and drawer, tables and charts scroll inside their panels, and the two-column layouts stack below 900 px.
- The ledger chart draws gate 06's bar as a grey dashed line, as the design does. docs/05 says pass-mark lines are orange. Flagged for the owner; the design was followed.
