# Owner-first build (Track A)

Decided on 1 December 2026. AlgoVerify is built for the owner's own trading, as a local, single-user engine. Since 20 December 2026 it is only that (`decisions/0072-personal-tool.md`): the product for customers (Track B, `08-roadmap.md`) and the AI layer (A5) are cancelled, and the product-only rules are retired.

The owner trades futures, options and intraday, and wants crypto futures and forex tested too. Track A is ordered for that.

## What Track A is

- One user, one machine. Everything runs in Docker on the owner's computer. The local web viewer binds to localhost only and has no sign-in.
- The same pipeline, ledger, thresholds and holdout lock as the product. Nothing in `03-validation-pipeline.md` is relaxed for the owner.
- Three things the product does not have yet: research mode, a counted optimiser, and paper and live trading through the owner's own broker account.
- Cheap personal-use data. Results made on it are for the owner only and are never shown to anyone else.

## Not built (cancelled with Track B, 0072)

Accounts, billing, public pages, the trade-log upload flow for strangers, per-customer sandboxes, commercial data, legal review, verified public reports, the agent connection. The existing `workspace_id` columns and row-level security stay; new code need not add them.

## Phases

Effort is a rough estimate for one developer. Build only the current phase, named in `docs/PROGRESS.md`. The current and next phase are written out as work orders in `docs/phases/`; this table is the index.

| Phase | What is built | Rough effort | Exit test |
|---|---|---|---|
| A0 Setup | IBKR paper account, data subscriptions, LEAN running in Docker | 1 to 2 weeks | A sample futures backtest runs from one command |
| A1 Foundation | Futures intraday data adapter with every individual contract and explicit roll rules; spec format; ledger; reproducibility record | 4 to 6 weeks | A hand-coded textbook futures strategy behaves as expected, every run logged |
| A2 Pipeline, research mode, viewer | Gates 00 to 08; research mode; counted optimiser; local results viewer | 9 to 13 weeks | Random-entry and deliberately overfit strategies are rejected every time, including ones found by the optimiser |
| A3 Holdout and portfolio | Gate 09 with the holdout lock; portfolio view | 3 to 5 weeks | A second read of the holdout is refused; two strategies show combined drawdown and correlation |
| A4 Paper trading | Paper trading on IBKR; monitoring and reconciliation (gate 11); hand-over to the owner, who trades live outside AlgoVerify (`decisions/0057-paper-only.md`) | 4 to 6 weeks | Thirty days of paper trading reconcile with a rerun over the same dates |
| ~~A5 AI layer~~ | Cancelled (0072): the owner writes specs and code with Claude sessions | | |
| A6 Options | Steps 6a, 6b and 6c in `11-options.md` | 8 to 12 weeks for 6a | 6a reproduces Cboe's PutWrite and BuyWrite indices from raw data |
| Crypto futures | CME bitcoin and ether futures on the futures path (`decisions/0065-options-and-crypto-next.md`); data path built 20 Dec (`decisions/0074-crypto-and-fx-futures.md`) | not estimated | A trial on real CME crypto data, every run logged |
| A7 Forex | CME FX futures on the futures path (owner, 20 Dec, 0074); 6E and 6J data path built 20 Dec | not estimated | A trial on real CME FX data, every run logged |

The owner can test futures ideas properly at the end of A2, roughly 14 to 21 weeks in. A2's exit test is run by `make exit-harness` (`decisions/0042-a2-exit-harness.md`). While A4's thirty days run, the owner has CME crypto futures, then forex (A7), then options (A6) built (`decisions/0074-crypto-and-fx-futures.md`). Gate 10, the second engine, is not planned unless the owner asks for it.

## Research mode

A place to try an idea quickly. It replaces "no sandbox" with "nothing uncounted".

- A research run is a backtest with realistic costs and its statistics. It does not run the gates.
- It sees development data only. The holdout window is not mounted and cannot be requested.
- Every research run writes `exploration_run` to the ledger before it starts and counts as one trial for its strategy.
- A rerun with the same code hash, parameters and data snapshot is not a new trial. Any change to rules or parameters is.
- The viewer shows the running trial count and the Sharpe that gate 06 will now require, on every screen.
- Built 3 Dec 2026 (`decisions/0036-research-mode.md`): holdout windows per root in `pipeline/holdout_windows/`, NQ's from 1 December 2023; a rerun keeps its original's trial number; a gated run is always a new trial, even of a researched setting; research trials count in gate 06's N and V.
- Notebooks use LEAN's research environment on development data. A notebook session cannot be counted run by run, so each session writes `notebook_session` to the ledger and reports state that notebook access was used.

## Counted optimiser

A parameter sweep that reports the whole surface and pays for its own search.

- The parameter ranges are declared in the spec before the sweep runs. The ledger records `sweep_started` with the number of combinations.
- Every combination counts as a trial. Before the sweep starts, show how many trials it adds and the Sharpe gate 06 will require afterwards.
- The output is the full surface as a heatmap, never only the best cell.
- The suggested setting is the centre of the widest stable region, chosen by the average of each cell and its neighbours. The single best cell is never suggested.
- The owner picks the setting. The choice is recorded and then goes through the gates like any other trial.
- The spread of Sharpe ratios across the sweep feeds the Deflated Sharpe calculation at gate 06, in place of an assumed value.
- Built 3 Dec 2026 (`decisions/0037-counted-optimiser.md`): values per parameter from the spec's ranges; the sweep and every cell recorded before any cell runs; every cell a new trial, never a rerun (owner); the best cell, and any tie with it, never suggested, even on a smooth hill (owner); neighbours include diagonals, and a cell beside a failed one is not suggested; the owner's pick recorded as `sweep_choice`.

## Results viewer

Local web pages built from the reference designs: the audit report, the strategies list and the ledger. Research runs add an equity curve, a drawdown chart, the trade list, and a per-trade chart of entry and exit on the price bars.

- Owner, 4 Dec 2026: built with Next.js and FastAPI, the agreed stack. `make api` reads the sample database; `make api-owner` reads the owner's ledger database, `algoverify_owner`, and its results bucket, created by `make owner-db` (never reset; it lives in the local Docker volume `pgdata`).
- Built 4 Dec 2026 (`decisions/0038-run-results-for-the-viewer.md`): each run's ending is readable in `run_closes`, and its fills and equity are kept in object storage under the hash the ledger committed to. A result that cannot be kept closes the run as an error.
- Built 4 Dec 2026 (`decisions/0039-viewer-read-api.md`): a read-only API on 127.0.0.1 (`make api`) for strategies, the ledger, runs with their equity, drawdown and trades, sweeps and the chain check. It has no telemetry. Gate 06's bar and the sweep's suggestion come from the pipeline's own functions. Actions (run, sweep, pick, send to audit) stay on the command line until a job worker exists (owner).
- Built 4 Dec 2026 (`decisions/0040-viewer-pages.md`): the pages, server-rendered on 127.0.0.1:3000 (`make web`): strategies, research ledger, audit report, research runs with equity, drawdown and trades, and the optimiser's surface. No action buttons and no telemetry. Every page shows that results are hypothetical and marks synthetic data. The per-trade chart on the price bars waits.

## Portfolio view

- Correlation of daily returns between every pair of strategies, on overlapping dates only.
- Combined equity and drawdown at stated weights, with the bootstrapped drawdown range from gate 08 applied to the combination.
- Margin used together, for futures and options.
- A new strategy's report shows what it adds to the existing set: the change in combined Sharpe and drawdown. Reported, no pass mark.
- Built 8 Dec 2026 (`decisions/0048-portfolio-view.md`): `pipeline/portfolio.py`, `GET /api/portfolio` and `/app/portfolio`. Members are completed runs with kept results, with weights given in the address, defaulting to each strategy's latest trial at equal weights. Margin is initial margin on the most contracts held in a session. Crisis correlation and changing weights from the page are not built yet.

## Paper and live trading

Owner only. This code is never part of the customer product.

- It lives in its own module, `live/`, which nothing in `api/` or `pipeline/` imports.
- Broker: the owner's IBKR account, connected directly from `live/` (`decisions/0052-ibkr-direct.md`). LEAN's Interactive Brokers plugin is not used: it will not run without a paid QuantConnect licence. Paper and live trading run each strategy's live version in Python; LEAN stays the backtest engine. API access needs an IBKR Pro account. The local connection asks for re-authentication every Sunday; a missed one stops trading, so alert on it.
- Paper only (owner, 17 Dec 2026; `decisions/0057-paper-only.md`). A strategy is paper traded after it has passed gates 00 to 09. After the paper period in config (default 30 trading days) with reconciliation inside tolerance, its algorithm is handed to the owner, who runs it live on IBKR outside AlgoVerify. Real-money trading from `live/` is a possible later extension, not built.
- Risk limits are config, checked before every order: maximum position per instrument, maximum daily loss, maximum open orders. A breach flattens and stops the strategy.
- A kill switch stops all strategies with one command and is tested in paper.
- Broker credentials stay in the local secrets store. They are never logged.
- Gate 11 monitoring and reconciliation run on the paper fills from day one.
- Built 8 Dec 2026 (`decisions/0051-live-controls.md`), step 1 on LEAN's simulated broker: the risk guard in front of every deployed strategy (checked in `can_submit_order`, which LEAN calls before any order leaves), the versioned config in `live/config/` (version 1: placeholder limits, paper only), deployment records in the ledger, and the kill command `python -m live.kill`. The IBKR paper connection is step 2; on 9 Dec 2026 the owner chose to connect to IBKR directly rather than through LEAN (`decisions/0052-ibkr-direct.md`). Built 16 Dec 2026, step 2 in code: the runner (`live/runner.py`), the live roll schedule and `make paper`, tested against a fake broker; its first runs against IB Gateway in paper are the owner's. Built 16 Dec 2026, step 3 (`decisions/0055-reconciliation.md`): `make reconcile` reruns the LEAN version over a stopped deployment's recorded bars and pairs its fills with the broker's; how much difference the 30-day exit test allows is the owner's to set. Built 17 Dec 2026, step 4a (`decisions/0056-monitoring.md`): `make monitor` compares the deployments' session P&L with the range gate 08's method gives from the trial's development results, and alerts after a run of sessions outside it; the range and the run length are versioned config, the owner's to set. Built 17 Dec 2026, step 4b (`decisions/0058-paper-trading-screen.md`): the paper-trading page `/app/paper`, read-only, fed by its own server in `live/` (`make live-viewer`). Built 18 Dec 2026, step 5's exit check (`decisions/0061-paper-exit-check.md`): `make paper-exit` judges a trial's reconciled paper deployments against versioned marks; the marks shipped are drafts, the owner's to set. Built 18 Dec 2026, the rule sheet (`decisions/0062-rule-sheet.md`): `make rule-sheet` writes the hand-over's rules, parameters, roll, costs, risk limits, gate results and paper results, and refuses unless every condition is met (`DRAFT=1` writes a marked draft). Built 18 Dec 2026, the hand-over program (`decisions/0063-handover-program.md`): `make handover` writes a folder the owner runs on their own IB Gateway: the paper-tested trading files with only their imports changed, the owner's limits and a year's schedule in `plan.json`; a live account needs its id typed. AlgoVerify never runs it. Built 20 Dec 2026, paper MNQ (`decisions/0071-paper-mnq.md`): `make paper MARKET=MNQ` (the market is always named), each deployment records its market, and the monitor, exit check, rule sheet, hand-over and reconciliation take the market from the trial's or deployment's record.

## Data, kept cheap

Personal-use subscriptions. Prices were read on 1 December 2026 and should be checked before buying.

| Need | Cheapest reasonable source | Cost found | Limits |
|---|---|---|---|
| Futures history, intraday | Databento pay-as-you-go historical, or a one-time FirstRate Data bundle of 1-minute bars back to 2008 | Not confirmed; neither page showed a price for this | Databento ended usage-based pricing for live CME data in April 2025; historical stays pay-as-you-go |
| Options history | ThetaData Options Value, or Standard | $40 a month for 6 years at 1-minute; $80 for 10 years at tick level; $160 for 14 years | Six or ten years does not reach 2008. Reports must flag missing crash coverage |
| Live and paper prices | Market data subscriptions on the owner's IBKR account | Depends on the exchanges chosen | Without a subscription, local trading can run on delayed data only |
| Daily US stocks | Norgate, only if stock strategies are wanted | Not needed at the start | |

IBKR is not a source of backtest history. Its API does not return expired options at all, and returns expired futures for only two years after expiry.

## Open choices for Track A

Recorded in `10-open-decisions.md`: whether to pay for a QuantConnect organisation tier so the LEAN CLI can be used, or run the open-source engine directly; which futures markets first; which options data tier; the paper period and the risk limits.

## Strategy Lab

A separate, owner-only project that will use AlgoVerify as its judge: `strategy-lab-brief.md`, reviewed in `decisions/0053-strategy-lab-brief.md`. It is not built in this repository, and the interface it asks for (brief, section 2) waits until the owner says so. Two of the review's outcomes are AlgoVerify work: market orders fill at the next bar's open (built 9 Dec, `decisions/0054-next-bar-open-fills.md`), and the NQ holdout is split into a holdout and a sealed time vault.
