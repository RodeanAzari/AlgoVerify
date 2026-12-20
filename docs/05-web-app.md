# Web app

In Track A the web app is a local results viewer: the audit report, strategies list and ledger pages, plus research-run and portfolio pages, with no sign-in and no public pages. Four Track A screens have reference designs, added on 1 December 2026:

| Page | Route | Design file | Phase |
|---|---|---|---|
| Research mode | `/app/research/{strategy}` | `design/app-research.html` | A2 |
| Optimiser | `/app/optimiser/{sweep}` | `design/app-optimiser.html` | A2 |
| Portfolio | `/app/portfolio` | `design/app-portfolio.html` | A3 |
| Paper trading (paper only, decision 0057) | `/app/paper` | `design/app-live-trading.html` | A4 |

These four carry the Track A sidebar: Strategies, Research, Optimiser, Research ledger, Portfolio, Paper trading, Settings. Use that sidebar on every page of the local build. The older app designs still show the product sidebar (New audit, Monitoring, Verified reports); in Track A, monitoring lives inside Paper trading and New audit becomes "Send to full audit" from Research.

On the audit report, each gate that ran has an evidence panel under the gates table: what it tested and found, in plain words, with its own chart (`decisions/0067-gate-evidence.md`). The run-in-progress page (`/app/runs/{id}`) is built for Track A from its design, minus the cancel button (`decisions/0068-live-run-page.md`). The home page (`/app`) is the system map with live facts; it has no design file (`decisions/0069-home-system-map.md`).

Not designed: the sweep planning step before a sweep runs (ranges and the cost preview), the notebook launcher, the risk-limits editor and the override confirmation.

For Track B the first web work is phase 3.

## Pages

`design/` has one reference HTML file for each designed page. Open it in a browser and read its source for exact spacing, type and colour.

| Page | Route | Design file | Phase |
|---|---|---|---|
| Landing | `/` | `design/landing.html` | 3 |
| Strategy (explains the testing method) | `/strategy` | `design/strategy.html` | 3 |
| No-account trial | `/try` | `design/try.html` | 3 |
| Security and privacy | `/security` | `design/security.html` | 3 |
| Pricing | `/pricing` | `design/pricing.html` | 3 |
| Create account, sign in | `/sign-up`, `/sign-in` | `design/sign-in.html` | 3 |
| Strategies | `/app/strategies` | `design/app-strategies.html` | 3 |
| New audit | `/app/audits/new` | `design/app-new-audit.html` | 3 for trade logs, 5 for the rest |
| Audit report | `/app/strategies/{id}/trials/{n}` | `design/app-audit-report.html` | 3 |
| Research ledger | `/app/ledger` | `design/app-research-ledger.html` | 3 |
| Settings and billing | `/app/settings/billing` | `design/app-settings-billing.html` | 3 |
| Spec review | `/app/strategies/{id}/spec` | `design/app-spec-review.html` | 5 |
| Run in progress | `/app/runs/{id}` | `design/app-run-in-progress.html` | 5 |
| Monitoring | `/app/monitoring` | `design/app-monitoring.html` | 3, second half |
| Public verified report | `/r/{report_id}` | `design/verified-report.html` | 5 |
| Request a verification | `/request/{token}` | `design/request.html` | 5 |
| Audit library | `/library` | `design/library.html` | 5 |

The page that explains the testing method is called **Strategy** in the navigation, at the owner's request. Do not confuse it with **Strategies**, the list inside the app. The app sidebar has six items: Strategies, New audit, Research ledger, Monitoring, Verified reports, Settings.

Pages with no design yet. Build each from the same components and tokens, and show the owner before it ships.

| Page | Route | Phase |
|---|---|---|
| Terms, privacy policy | `/terms`, `/privacy` | 3 (text from the lawyer) |
| Thresholds changelog | `/strategy/thresholds` | 3 |
| Other settings tabs: data, thresholds, team, API keys, account | `/app/settings/*` | as needed |
| Password reset, email messages | | 3 |
| Docs | `/docs` | 5 |
| Prop-firm challenge simulation: firm and rule-set picker on New audit, result panel on the trade-log report | `/app/audits/new`, `/app/strategies/{id}/trials/{n}` | 3 |
| Platform-source upload with the platform trade list | `/app/audits/new` | 5 |
| Usage estimate before a build, on spec review | `/app/strategies/{id}/spec` | 5 |
| Extra-usage settings: the switch and the monthly cap | `/app/settings/billing` | 5 |
| Agent connection: connect, revoke, recent submissions | `/app/settings/agents` | 5 |
| Parameter count line on the audit report | `/app/strategies/{id}/trials/{n}` | 3 |
| Alert settings: email now, webhook later | `/app/monitoring` | 3 |
| Reconciliation panel on Monitoring: matched, missed and extra trades | `/app/monitoring` | 5 |
| Badge for a verified report, and the snippet a publisher copies | `/r/{report_id}/badge.svg`, shown on the publisher's report view | 5 |

The New audit and no-account trial designs ask for cost in basis points only. Options trades need cost per contract or as a share of the spread, and that variant is not designed. Futures trades need a commission per contract, slippage in ticks and the contract multiplier; that variant is not designed either. Options reports also need places for the fill-assumption range, margin figures and the crash-coverage line; see `11-options.md`.

Empty, loading and error states are not designed for any page. Every list needs an empty state, every async action a pending and a failed state.

## Pages before sign-up

The landing, strategy and pricing pages must show that a full testing engine sits under the verdict. A visitor should see charts and numbers, not only claims.

- **Landing:** the headline is "Stress-test your strategy before the market does." Below it, a nine-panel section, one chart per test family (random-entry baseline, cost stress, parameter heatmap, walk-forward folds, significance, regimes, Monte Carlo fan, holdout, second engine), each with three figures. Charts come from the sample verified report and are labelled illustrative.
- **Strategy:** the twelve gates drawn as a rail with a sample run stopping at gate 06, then four stages (built right, under pressure, real or luck, unseen data). Each gate is one row: what runs, its chart, its statistic and pass mark, and what stops the strategy.
- **Sample verified report:** the long version. Under the gates table and equity chart it has a performance table for the test period beside the holdout, a rolling Sharpe chart, a monthly-return histogram, the nine gate charts, tables for cost stress, crisis periods and the factor check, the trial history, the holdout lock, the reproducibility record and the forward record.
- **No-account trial:** the upload form beside three sample output charts.
- **Audit library:** every result on the reference page is a placeholder. Do not launch this page until the rows come from real runs.
- **Pricing:** a strip listing what every full run includes. The table has a row for AI model usage in dollars. A note under it says extra usage is off by default and billed at the provider's price with no markup.

Until the engine exists, these charts use the sample strategy's illustrative numbers. Once it exists, generate them from a real run of the sample and keep the "sample" label.

## What the designs fix and what they do not

- **Fixed:** layout, hierarchy, the token set, component shapes, the wording of disclaimers, how pass and fail look.
- **Illustrative:** strategy names, every number, pass marks, record hashes, dates.
- **Placeholders:** anything in `[BRACKETS]`. Replace with real data or configuration; never ship a bracket.
- **Checked at one width:** every design was opened in a desktop browser at 1440px on 10 November 2026 (all pages again in the refined style on 18 November), and `design/screenshots/` shows the result. Other widths were not checked. Where a layout breaks, fix it in the spirit of the system and list what you changed.

## Design system

Dark, dense, technical. It should read as an instrument, not a marketing template. These are the refined tokens of 18 November 2026: warm graphite greys, serif headings and a quieter blue. They replace the navy version.

| Token | Value | Use |
|---|---|---|
| `--bg` | `#0F1113` | Page background |
| `--panel` | `#16181B` | Panels and tables |
| `--band` | `#121416` | Sidebar and alternate bands |
| `--line` | `#272A2E` | Panel borders, dividers |
| `--line-strong` | `#383C42` | Input and button borders |
| `--line-row` | `#1D2023` | Table row dividers |
| `--text` | `#E7E4DE` | Body text |
| `--text-2` | `#B7B4AD` | Secondary text |
| `--text-3` | `#908D86` | Labels, captions |
| `--white` | `#F8F6F1` | Headings, emphasised values |
| `--blue` | `#6594DA` | Data, pass marks, active indicators |
| `--blue-text` | `#9BBBEC` | Links and pass text (hover `#BDD2F3`) |
| `--aqua` | `#2E9E7B` | Chart series: out-of-sample, walk-forward, holdout, live results |
| `--violet` | `#9287D8` | Chart series: Monte Carlo simulation |
| `--primary` | `#2E5FB5` | Primary button background, white text |
| `--fail` | `#E58B4E` | Fail badge background with `#0F1113` text; fail values |
| `--fail-row` | `#201A15` | Background of a failed or flagged row |
| `--active` | `#1F2226` | Active navigation item |
| `--highlight` | `#1A1D20` | Highlighted column or running row |

Type:

- `IBM Plex Sans` 400, 500, 600 for interface text. 13px in the app, 15px on marketing pages.
- `Source Serif 4` 500 for headings and the wordmark, letter-spacing 0 to -0.012em. Panel titles inside the app stay in the interface font at 600.
- `IBM Plex Mono` 400, 500 for every number, hash, timestamp and code-like label.
- Micro-labels are 10.5px, uppercase, letter-spacing 0.08em, colour `--text-3`.

Shape and layout:

- Radius 2px on panels, inputs and buttons. 1px on badges.
- Panels have a 1px border and are joined by hairlines. No shadows, no gradients, no floating rounded cards.
- A row of metrics is one strip with dividers, not separate tiles.
- No pill-shaped eyebrow labels, no icon-in-a-circle feature grids, no emoji, no coloured left borders on cards.
- App shell: 228px sidebar, 52px top bar, 24px page padding. Marketing pages: 56px side padding, 60px header.

Charts are hand-built SVG, except a trial's price chart with its trades, which uses lightweight-charts (`decisions/0066-trial-chart-and-make-ui.md`): axis labels and ticks in mono, gridlines in `--line-row`, emphasis in white. A locked holdout region is hatched. Every chart has a text alternative. A trial with nothing to draw keeps the price-chart panel and says why in its place (a run error gives the engine's message, cut short), and an errored run's lede never reads "no gate failed".

Chart colour follows the kind of test, and stays the same on every page:

- `--blue`: backtest, cost stress, parameter sensitivity, regimes.
- `--aqua`: out-of-sample, walk-forward, holdout, second engine, live results.
- `--violet`: Monte Carlo simulation.
- `--fail` orange: pass-mark lines and failures only. Never a data series.
- `--chart-muted` grey: null distributions, benchmarks, predicted ranges.

Blue and violet never appear as two series in one chart; the pair fails a colour-blindness check. Blue with aqua passes. Labels and values use the text colours, not the series colour. Negative bars are outlined, positive bars are filled. In the built product, charts get hover tooltips and a table view; the reference files are static.

## Pass, fail and other states

State is never carried by colour alone.

| State | Looks like |
|---|---|
| Pass | Lowercase mono text "pass" in `--blue-text`; filled blue square in gate bars |
| Fail | Filled orange badge with dark text, uppercase "FAIL" or "REJECTED 06"; hollow orange square in gate bars; row background `--fail-row` |
| Running, incubating | Outlined blue badge |
| Reported | Mono text in `--text-2` |
| Not run, queued, locked | Mono text in `--text-3`; short dash in gate bars |
| Not applicable | Blank position in gate bars, explained in the legend |

## Components to build first

App shell with sidebar; top bar with breadcrumb and actions; metric strip; data table with mono numeric columns; gates table; gate bar; badge; panel with header; tabs; form field with label, hint and error; segmented radio; file upload row; SVG chart primitives (axes, line, histogram, heatmap); run log.

## Accessibility

- Text contrast at least 4.5:1. Touch targets at least 44px high.
- Every input has a visible label. Errors are text next to the field, tied with `aria-describedby`.
- Tables use `th` with `scope`. Charts have `role="img"` and a description that states the finding.
- Full keyboard operation, visible focus, no focus traps. Respect `prefers-reduced-motion`.
- Run an automated accessibility check in the browser tests for every page.

## Responsive behaviour

The designs are drawn at 1440px. They use flex-wrap and auto-fit grids, so they should reflow, but phone layouts were never drawn. At narrow widths the sidebar becomes a drawer, wide tables scroll inside their panel, and the page never scrolls sideways.

## Front-end rules

- Public pages (`/`, `/strategy`, `/pricing`, `/try`, `/security`, `/r/*`, `/library`) are server-rendered and work without JavaScript. Signed-in pages may be client-rendered.
- Tokens are CSS variables in one file. No colour or font literal appears in a component.
- The API client and its types are generated from the OpenAPI schema. Do not hand-write response types.
- Numbers are formatted in one module: decimals per statistic, thousands separators, signed percentages, basis points.
- Public report pages are cacheable, carry no user data beyond what the report shows, and cannot be edited by the publisher.
- No third-party scripts on signed-in pages. Analytics, if any, never receives strategy content, names included.

## Wording on screen

See `09-compliance-and-copy.md`. In short: describe test outcomes, state that results are hypothetical, never advise, never invent a number.
