# Product

> **History, not a plan.** AlgoVerify is a personal tool; the customer product this file describes is cancelled (`decisions/0072-personal-tool.md`).

## What AlgoVerify is

An independent audit that tells a trader, and anyone the trader shows it to, whether a backtest can be trusted. It is not a trading platform and does not try to match QuantConnect on data, asset classes or brokers.

Under the audit is a full testing engine. It runs a historical backtest on the LEAN engine and then the whole battery: Monte Carlo resampling and noise tests, parameter sensitivity, walk-forward, cross-validation, cost and regime stress, permutation tests, a locked holdout, replication on a second engine and paper trading. `03-validation-pipeline.md` maps each test to its gate.

It has a research mode and a parameter optimiser, and both count. Every run, quick or full, is recorded as a trial, and there is no way to try a variant without it counting. See `12-owner-first.md`.

The first user is the owner, on a local build (Track A). Everything below about plans, prices and customers is Track B and starts later.

Three things make it different from a backtester:

1. **Trial accounting.** Every version of a strategy is logged before it runs. Reported statistics are discounted by the count.
2. **Gates with pass marks fixed in advance.** Twelve tests in order, cheapest first. A strategy stops at the first failure.
3. **A check that the code is the strategy.** AI-built code is verified by executing it against an approved spec and against a second independent build.

## Who it is for

Two sides, and the product serves both.

- **People who run audits:** independent traders with real capital at risk, small funds, prop traders, family offices, strategy sellers and educators.
- **People who ask for audits:** allocators, prop firms, signal marketplaces and newsletter readers. They have the stronger reason to pay, because they need to trust someone else's result.

A trader has weak motivation to pay for a rejection. Design for the second group as well as the first.

## Three ways in

| Intake | What the user brings | Gates that run | Trial count |
|---|---|---|---|
| Trade log | A CSV of trades from any platform: stocks, futures or options | 03, 06, 08 | Self-declared by the user |
| Own code | A LEAN or Python strategy | 00 to 11 | Recorded by the system |
| Plain English, a paper or platform source | A description, a PDF, or source in Pine Script, NinjaScript or EasyLanguage | 00 to 11, after spec approval | Recorded by the system |

The trade-log audit needs no vendor market data and no AI layer. It is the free way in.

Platform source is treated as a description, not as code to run. The AI layer translates it into a spec, the user approves the spec, and the build is compared with the trade list the user exported from their own platform. See `04-ai-layer.md`.

## Plans

Prices are the owner's starting hypotheses. Treat every number as configuration, not a constant.

| | Free | Pro, $99 a month | Desk, $399 a seat a month |
|---|---|---|---|
| Trade-log audits | Free, fair-use limit | Unlimited | Unlimited |
| Prop-firm challenge simulation, from a trade log | Free, fair-use limit | Unlimited | Unlimited |
| Full-pipeline runs | None | Monthly allowance | Allowance per seat |
| Build from plain English, a paper or platform source | No | Yes | Yes |
| AI model usage for builds | None | A monthly amount in dollars | An amount per seat |
| Bring your own code | No | Yes | Yes |
| Trial count | Self-declared | System-recorded | System-recorded |
| Research ledger | Personal | Personal, exportable | Shared across the team |
| Locked holdout and second-engine check | No | Yes | Yes |
| Paper-trading incubation | No | Limited number of strategies | Limit per seat |
| Live monitoring on a read-only broker link | No | Limited number of strategies | Limit per seat |
| Connection for coding agents | No | Yes | Yes |
| API access | No | No | Yes |
| Verified public report | Not available | $49 each | $49 each |

A single full-pipeline run can also be bought without a subscription. Allowances, limits, the AI usage amounts and the single-run price are open decisions.

Every plan uses the same gates and the same pass marks. Paying never buys an easier grade.

## AI usage and how it is charged

Agreed on 11 November 2026. Two things are metered, and they stay separate.

| Meter | What it covers | Unit shown to the customer |
|---|---|---|
| Run allowance | Compute for running the gates | Full-pipeline runs |
| AI usage | Model calls for a build: intake, gap questions, the spec, two independent code builds, the plain-language summary | Dollars, with "about N builds" beside it |

- **Included usage.** Each paid plan includes a monthly amount of model usage, counted at the model provider's list price. Bigger plans include more. The amounts are set from the cost per build measured in phase 4; until then they are placeholders.
- **Dollars, never tokens.** Tokens are metered internally and never shown. Before a build starts the user sees an estimate of what it will use. Settings shows usage for the period.
- **When it runs out.** Builds pause until the next period. Extra usage is off by default. A customer who switches it on is billed at the provider's price with no markup, up to a monthly cap they set. AlgoVerify makes no money from extra attempts.
- **Failures on our side are free.** A build that ends in a system error (provider outage, timeout, a crash) uses none of the allowance.
- **A ceiling per build.** Every build has an internal spend limit, so one runaway build cannot drain an allowance.
- **No model picker.** AlgoVerify fixes the models. Builds must be consistent and reproducible.
- **How to describe it.** More usage lets a customer test more separate ideas. Never describe it as more chances to pass: each build that runs is a counted trial and raises the bar at gate 06.

The trial count is not a billing matter. A run that was refunded or not charged still counts as a trial.

## Features

| Feature | What it does | Phase |
|---|---|---|
| Trade-log audit | Upload trades, run gates 03, 06 and 08, get a report | 3 |
| Import presets | Recognise trade exports from TradingView, MetaTrader, NinjaTrader and QuantConnect | 3 |
| No-account trial | One trade-log audit before sign-up | 3 |
| Research ledger | Every trial in order, with the rising bar at gate 06 | 1 (data), 3 (screen) |
| Live monitoring | Read-only broker link; alert when live results leave the predicted range | 3, as a paid pilot |
| Diagnostic run | Runs every test through gate 08 and reports all of them; the verdict stays the first failure | 2 |
| Factor check | How much of the return market exposure and standard factors explain (inside gate 02) | 2 |
| Capacity estimate | Capital at which the strategy's own trading erases the edge (inside gate 08) | 2 |
| Spec review and AI build | Plain English or a paper becomes an approved spec, then code | 4 |
| Full pipeline for customers | Gates 00 to 11 on licensed data, in per-customer sandboxes | 5 |
| Verified public report | A public page filled in from the run; the publisher cannot edit it | 5 |
| Forward record | The public report keeps adding results after its publish date | 5 |
| Request a verification | A link an allocator sends a trader, asking for a report | 5 |
| Public audit library | Well-known published strategies run through the gates, with real results | 5 |
| Parameter count | Gate 00 reports the number of free parameters and the independent trades per parameter | 2 |
| Monitoring alerts | Email when live results leave the predicted range; webhook later | 3 for email, 6 for webhook |
| Live reconciliation | The same build is rerun over the live dates and compared with the broker's fills, trade by trade | 5 |
| Badge for verified reports | An image served by AlgoVerify that a publisher puts on their own site, linking to the report | 5 |
| Checks for fitted models | Residual tests and train-to-test drift for strategies whose signal is a fitted model | 6 |
| Team ledger and API | For the Desk plan | 6 |
| Options in the trade-log audit | Legs grouped into positions, options costs, bets counted by expiry cycle | 3 |
| Futures in the trade-log audit | Contract multipliers, tick sizes and per-contract costs, so futures trade logs can be audited | 3 |
| Prop-firm challenge simulation | Resampled trade sequences run against a prop firm's published rules; reports the share that pass | 3 |
| Platform-source intake | Pine Script (later NinjaScript and EasyLanguage) translated to a spec, built, and compared with the user's own platform trade list | 4 for the owner, 5 for customers |
| Connection for coding agents | An MCP server: a customer's coding agent submits a strategy and reads the gate results. Every submission is a counted trial. | 5 |
| Futures in the full pipeline, local runner | More asset classes; a runner on the customer's machine | 6 |
| Options, full pipeline | Put selling, covered calls, spreads, condors, earnings straddles, calendars, 0DTE, with options-specific fills, margin and stress tests | 6a to 6c |

## Why the forward record matters

The trial count only covers runs made on AlgoVerify. Someone can develop elsewhere and submit only the winner. Results after a report's publish date cannot be gamed that way. Reports must say plainly what the count covers, and over time the forward record becomes the headline.

## What a rejection must give the user

Most audits end in a rejection. Each one names the gate, shows the value against the pass mark, and says what evidence would change the result. It never suggests parameter changes to get a pass.

## Competitors to know

Descriptions come from each product's own page, read on 10 November 2026 (QuantPad on 11 November). Nobody has used them yet; the owner should.

- **QuantConnect:** the incumbent platform (read again on 11 November). AI agents ideate, build, backtest and paper trade. Its Research Guide counts backtests, parameters and hours per project and labels the overfitting risk, but states the count is a reference only; no statistic is adjusted for it. A manager can block the most recent months from backtests. Every result shows a Probabilistic Sharpe Ratio and a capacity estimate. No fixed pass marks, second engine or spec check described, and it does not audit strategies built elsewhere.
- **StrategyQuant X, Build Alpha:** desktop robustness suites at four-figure prices.
- **Tessen:** plain English or code to a spec, five gates, forward testing, public results. Grading is free.
- **Assayon:** free no-code backtest with a pre-registered verdict that counts resubmissions.
- **QuantProof:** trade-log audit with Deflated Sharpe, priced from free to about $10.
- **QuantPad:** a research workbench, not an auditor. One plan bundles an AI research agent, Python sandboxes and licensed futures, stock and options data; extra model usage is billed at the provider's price. It has parameter sweeps, a walk-forward command, a backtest review command and a prop-firm simulator. No trial counting described, and its licence limits use to personal research. Its users are prospective customers: strategies get made there and can be checked here.

None of those pages claims a second-engine check or two independent builds compared. QuantConnect has a public backtest link and Tessen publishes results, so a public page alone is not a difference; what the report shows is. The paid plans rest on four things: results discounted by a system-recorded trial count, the locked holdout, the second engine, and independence from the platform the strategy was built on.
