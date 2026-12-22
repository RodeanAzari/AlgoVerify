# Roadmap

> **History, not a plan.** AlgoVerify is a personal tool; the customer product this file describes is cancelled (`decisions/0072-personal-tool.md`).

**This file is Track B, the product for customers. It is not started.** The owner-first build, Track A, comes first and is set out in `12-owner-first.md`. Track B begins only when the owner decides to sell. Anything Track A has already built (the pipeline, the ledger, futures, options, the AI layer) is reused, not rebuilt, so the efforts below will shrink.

Build the pipeline first, release a free trade-log audit third, and add the AI layer only after people have paid for something. Effort figures are rough estimates for one experienced Python developer.

Build only the current phase. The current phase is named in `docs/PROGRESS.md`. Before Track B starts, the owner decides whether research mode and the counted optimiser are offered to customers.

## Phase 0: Benchmark and discovery (3 to 5 weeks, owner's work, no code)

- Run real ideas through QuantConnect and a desktop robustness tool.
- Run one strategy through Tessen, Assayon and QuantProof and write down what each misses.
- Interview 15 to 20 target customers, on both sides: people who run audits and people who would ask for one.
- **Exit gate:** five people say they would pay for monitoring, a full run or a verified report.

## Phase 1: Foundation (4 to 6 weeks)

- LEAN running in Docker on survivorship-free daily US equity data, inside a sandbox.
- Data adapters: as-traded and adjusted prices kept apart, delisted names, point-in-time index membership, data snapshots.
- The spec format and its schema.
- The ledger: append-only table, hash chain, canonical JSON, chain check, erasable content design.
- Repo, `make` targets, CI, pre-commit, and the reproducibility record on every run.
- **Exit gate:** a hand-coded textbook strategy behaves as expected, with every run logged.

## Phase 2: Validation pipeline (6 to 10 weeks)

- Gates 00 to 08 on hand-written equity strategies, driven by the thresholds config.
- Standard and diagnostic run modes.
- The factor check in gate 02 and the capacity estimate in gate 08.
- The parameter count and trades per parameter at gate 00.
- A command-line report. The owner uses it for real research from here on.
- Run a set of well-known published strategies as test cases. Keep the results; they become the audit library.
- Measure compute per run. This number sets plan allowances.
- **Exit gate:** random-entry and deliberately overfit strategies are rejected every time.

## Phase 3: Trade-log audit, free, then a paid monitoring pilot (10 to 14 weeks)

First half, the free audit:

- Web app: accounts, trade-log upload with column matching, gates 03, 06 and 08, the audit report, the strategies list, the ledger screen.
- Import presets for TradingView, MetaTrader, NinjaTrader and QuantConnect exports.
- Options trades in the trade-log audit: legs grouped into positions, cost per contract or as a share of the spread, bets counted by expiry cycle. See `11-options.md`.
- Futures trades in the trade-log audit: contract multipliers, tick sizes, per-contract costs.
- Prop-firm challenge simulation on a trade-log audit, for two or three firms whose rules are public. See `03-validation-pipeline.md`.
- The no-account trial, the landing, strategy and pricing pages, and the security and privacy page.
- Legal review complete and terms published before launch.

Second half, the first paid item:

- Live monitoring on a read-only link to one broker. Expected range comes from the audited trade log.
- Email alerts when live results leave the predicted range.
- Billing with Stripe. A pre-paid full run can be sold here as well.
- **Exit gate:** ten people have paid for something.

## Phase 4: AI layer (7 to 10 weeks)

- Intake, gap questions, spec, approval, generated code in the fixed template, fidelity checks.
- For papers: verbatim quotes, then replication on the paper's own sample.
- Platform-source intake for Pine Script, tried on the owner's own scripts.
- Measure AI cost per build in dollars, by intake type. This sets the usage included in each plan.
- **Exit gate:** AI builds of the owner's hand-coded strategies produce matching trade lists.

## Phase 5: Full pipeline launch (10 to 14 weeks)

- Commercial data licence in place. Written confirmation from the vendor on what derived results may be shown.
- Isolation stronger than plain containers, one sandbox per run, per-customer limits.
- Bring-your-own-code and plain-English intakes open to customers. Spec review and run-in-progress screens.
- Gate 09 with the holdout lock, gate 10 on the second engine, gate 11 incubation.
- Plans, allowances and single paid runs.
- AI usage per plan in dollars, the estimate before each build, and extra usage at the provider's price behind a cap the customer sets. See `01-product.md`.
- Platform-source intake open to customers.
- The connection for coding agents (MCP): submit, list, read results.
- Live reconciliation for monitored full-pipeline strategies. See `03-validation-pipeline.md`.
- The badge for verified reports.
- Verified public reports with the forward record. Request a verification. The audit library.
- **Exit gate:** subscriptions cover the data licence.

## Phase 6: Expand (ongoing)

- Futures including commodities, with their own cost and fill model.
- Options, in three steps set out in `11-options.md`: 6a index and ETF options, 6b single-stock options including earnings trades, 6c same-day and delta-hedged trades. Each step has its own exit test. 6a's is reproducing Cboe's published PutWrite and BuyWrite indices from raw data. Rough effort: 8 to 12, 8 to 12 and 6 to 10 weeks.
- A local runner: the strategy runs on the customer's machine and only results and hashes are uploaded.
- Team ledgers and the API for the Desk plan. More brokers for monitoring.
- Platform-source intake for NinjaScript and EasyLanguage.
- Webhook alerts, with the safeguards in `06-security-privacy.md`.
- Checks for fitted models, once the spec format has a model section.

## Order of asset classes

1. US stocks and ETFs, daily.
2. Futures, including commodities. Needs every individual contract and explicit roll rules.
3. Intraday stocks, only if needed. Costs dominate.
4. Options, in three steps. Needs full chains with bid and ask. Never fill at the mid. See `11-options.md`.
5. Cash bonds are out of scope. Test rates and credit ideas through Treasury futures and bond ETFs.

## Totals

Phases 0 to 5 add up to roughly 40 to 59 weeks for one developer. The items added on 11 November account for about seven to ten of those weeks. Phases 0 to 2 are useful to the owner even if the business stops there.

## If a phase's exit gate is not met

Stop and tell the owner. Do not start the next phase to keep moving. The gates exist so that the expensive phases are not built for a market that is not there.
