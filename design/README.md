# Design reference

One standalone HTML file per page, plus a full-page screenshot of each in `screenshots/`. Open a file in a browser to see the page; read its source for exact spacing, type and colour. Styles are inline so every value is visible where it is used. `tokens.css` names those values for the real build.

These files are a reference. Do not import them into the app or copy their inline styles. Rebuild each page from components that use the tokens.

## Files

| File | Page | Route | Phase |
|---|---|---|---|
| `landing.html` | Landing | `/` | 3 |
| `strategy.html` | Strategy: the testing method, gate by gate | `/strategy` | 3 |
| `try.html` | No-account trial | `/try` | 3 |
| `security.html` | Security and privacy | `/security` | 3 |
| `pricing.html` | Pricing | `/pricing` | 3 |
| `sign-in.html` | Create account and sign in | `/sign-up`, `/sign-in` | 3 |
| `app-strategies.html` | App: strategies list | `/app/strategies` | 3 |
| `app-new-audit.html` | App: new audit, trade-log upload | `/app/audits/new` | 3 |
| `app-audit-report.html` | App: audit report (a rejection) | `/app/strategies/{id}/trials/{n}` | 3 |
| `app-research-ledger.html` | App: research ledger | `/app/ledger` | 3 |
| `app-settings-billing.html` | App: settings, plan and billing tab | `/app/settings/billing` | 3 |
| `app-monitoring.html` | App: live monitoring | `/app/monitoring` | 3, second half |
| `app-spec-review.html` | App: spec review | `/app/strategies/{id}/spec` | 5 |
| `app-run-in-progress.html` | App: run in progress | `/app/runs/{id}` | 5 |
| `verified-report.html` | Public verified report | `/r/{report_id}` | 5 |
| `request.html` | Request a verification, as the trader sees it | `/request/{token}` | 5 |
| `library.html` | Audit library (every result is a placeholder) | `/library` | 5 |
| `app-research.html` | Owner build: research mode | `/app/research/{strategy}` | A2 |
| `app-optimiser.html` | Owner build: counted optimiser, sweep result | `/app/optimiser/{sweep}` | A2 |
| `app-portfolio.html` | Owner build: portfolio view | `/app/portfolio` | A3 |
| `app-live-trading.html` | Owner build: paper and live trading | `/app/live` | A4 |

Links between the files work, so you can click through the set.

## How to read them

- **Drawn at 1440px wide.** Phone layouts were not drawn. The layouts use flex-wrap and auto-fit grids and should reflow, but check.
- **Checked at 1440px only.** `screenshots/` holds a full-page capture of each file from a desktop browser. Other widths were not checked.
- **The landing, strategy and pricing pages show the test battery with charts.** `docs/05-web-app.md` explains what they must convey.
- **Fonts** load from Google Fonts: IBM Plex Sans, Source Serif 4, IBM Plex Mono. Offline, the pages fall back to system fonts and will look different.
- **Illustrative content:** strategy names, every number, pass marks, hashes and dates.
- **Placeholders:** text in `[BRACKETS]` stands for real data or a decision not yet made.
- **Disclaimers and state styling are deliberate.** Keep the footer wording, the "sample" banner on the public report, and the way pass and fail differ by shape as well as colour.

## Not in this folder

Pages with no design yet are listed in `docs/05-web-app.md`: terms and privacy policy, the thresholds changelog, docs, the other settings tabs, and all empty, loading and error states. Changes agreed after the designs were drawn that they do not show:

- The diagnostic run mode. The audit report needs a way to show results labelled "diagnostic, after rejection".
- The factor check in gate 02 and the capacity estimate in gate 08.
- The sweep planning step, the notebook launcher, the risk-limits editor and the live override confirmation (Track A).
- The forward record on the public verified report.
- The prop-firm challenge simulation, futures cost inputs, platform-source upload, the usage estimate before a build, extra-usage settings and the agent connection. `docs/05-web-app.md` lists each with its route.
- The parameter count on the audit report, alert settings and the reconciliation panel on Monitoring, and the badge for verified reports.
