# AlgoVerify

A local testing engine for algorithmic trading strategies. It tries to reject a strategy before the market does.

Most backtests look good because many versions were tried and only the best one was kept. AlgoVerify records every attempt before it runs, puts each strategy through a fixed series of tests, and raises the bar with every attempt. A strategy's verdict is the first test it fails.

It is a personal, single-user tool. It runs on one machine, binds to localhost, and trades on paper only.

![A trial's report: the verdict, headline numbers, and the price chart with every trade](docs/images/trial.png)

*A trial rejected at gate 00. Every screenshot here uses synthetic prices from the sample generator, not market history.*

**Contents:** [What it does](#what-it-does) · [How a strategy is judged](#how-a-strategy-is-judged) · [Rules that never bend](#rules-that-never-bend) · [Quick start](#quick-start) · [Everyday commands](#everyday-commands) · [Architecture](#architecture) · [Markets and data](#markets-and-data) · [Paper trading](#paper-trading) · [Development](#development) · [Status](#status) · [Documentation](#documentation)

## What it does

- **Gated trials.** A backtest in [LEAN](https://github.com/QuantConnect/Lean), then ordered tests with pass marks fixed in advance: data audit, known answers, random entries, cost stress, parameter robustness, overfitting, significance, regimes, risk, and a locked holdout.
- **Trial counting.** Changing one parameter is a new trial. The Sharpe ratio a strategy needs rises with the number of trials behind it.
- **An append-only ledger.** Each record holds the hash of the one before it, so an edited or deleted record breaks the chain.
- **Research mode.** A quick backtest to try an idea. It still counts as a trial and never sees holdout data.
- **A counted optimiser.** Every combination in a sweep is a trial. It shows the whole surface and suggests the middle of a stable region, never the single best cell.
- **A viewer.** Local web pages for trades on the price chart, each gate's evidence, the ledger, sweeps, the portfolio and paper trading.
- **Paper trading** on an Interactive Brokers paper account, with risk limits, a kill switch, and a check of every fill against a rerun of the backtest.

## How a strategy is judged

```mermaid
flowchart LR
    S[Strategy and spec] --> L[(Ledger:<br/>trial recorded)]
    L --> B[Backtest<br/>in LEAN]
    B --> G[Gates 00 to 08]
    G -->|first failure| R[Rejected.<br/>The trial still counts]
    G -->|all clear| H[Gate 09:<br/>one holdout read]
    H -->|fail| R
    H -->|pass| P[Paper trading<br/>and reconciliation]
    P --> O[Rule sheet and program<br/>handed to the owner]
```

The gates run in order, cheapest first. A **standard** run stops at the first failure. A **diagnostic** run continues through gate 08 so you can see everything that is wrong, but its verdict is still the first failure and it can never open the holdout.

| Gate | Question | Pass mark |
|---|---|---|
| 00 Data and spec audit | Are there enough independent trades and years, and does the strategy avoid seeing the future? | At least 200 trades and 5 full years; look-ahead reruns match exactly |
| 01 Fidelity | Does the code trade exactly as its rules say, on cases worked out by hand? | 100% match |
| 02 Baseline | Does it beat 10,000 random-entry strategies with the same holding times and costs? | p ≤ 0.05 |
| 03 Cost stress | Does it survive double costs? Triple costs and entries one bar late are also reported. | Sharpe above 0 at 2x costs |
| 04 Parameter robustness | Do neighbouring settings make money too? | At least 70% of them |
| 05 Out-of-sample structure | How likely is it that the best setting was just overfitted? | Probability of overfitting ≤ 0.30 |
| 06 Significance | Is the result better than luck, given how many trials were made? | Deflated Sharpe ≥ 0.95 |
| 07 Regimes and stress | Does one year carry the whole result? Crisis periods and volatility regimes are also reported. | Largest year ≤ 50% of profit |
| 08 Risk sizing | What drawdown, risk of ruin and capacity should be expected? | Reported, never fails |
| 09 Locked holdout | Does it hold up on data nothing else has touched? | Not below the 5th percentile of the expected range |
| 10 Second engine | Does another engine agree? | Not planned |
| 11 Incubation | Do paper results match the backtest? | Monitoring and reconciliation, in `live/` |

These are the published marks in [`pipeline/gates/thresholds/3.json`](pipeline/gates/thresholds/3.json). The method behind each gate is in [docs/03-validation-pipeline.md](docs/03-validation-pipeline.md).

Each gate that ran explains what it tested and what it found:

![Gate evidence: what each gate tested, the value it found and the pass mark](docs/images/gate-evidence.png)

The gates are tested too, on strategies known to have no edge: random entries, the best of 300 random settings, and settings found by the optimiser. All 15 trials were rejected, 13 on synthetic data and 2 on real NQ data ([decision 0042](docs/decisions/0042-a2-exit-harness.md)). `make exit-harness` repeats the synthetic ones, which takes hours.

## Rules that never bend

A result means something only if these hold. They are enforced in code and in the database, not by habit.

1. **A trial is recorded before it runs.** Cancelled and crashed runs still count.
2. **The ledger is append-only.** The application's database role cannot update or delete a record.
3. **Pass marks come from versioned config.** Changing one is itself a ledger event.
4. **The verdict is the first failed gate.**
5. **A gate that could not run is an error, never a pass.**
6. **Holdout data is read only by gate 09, once per strategy.**
7. **Nothing is uncounted,** including research runs and every cell of a sweep.
8. **Paper trading only.** Nothing sends an order to a real-money account.

[CLAUDE.md](CLAUDE.md) has the full wording. Its numbering differs: the last two are rules 15 and 16 there, and code comments cite those numbers.

![The ledger: every trial in order, and the Sharpe ratio needed rising with each one](docs/images/ledger.png)

*The same strategy run three times. The Sharpe ratio it needs climbs from 2.36 to 3.59.*

## Quick start

### You need

- Linux or WSL2. It is developed on Ubuntu under WSL2.
- Docker, with about 45 GB free for the LEAN image.
- [uv](https://docs.astral.sh/uv/), which installs Python 3.12.
- Node 24 or later with [pnpm](https://pnpm.io/), on your `PATH` or in `~/.local/node/bin`.

No broker account, API key or purchased data is needed for the sample.

### Set up

```bash
git clone https://github.com/RodeanAzari/AlgoVerify.git
cd AlgoVerify
make setup              # dependencies and the commit hook
bash scripts/check.sh   # lint, types and unit tests; a minute or two
```

Download the pinned LEAN image. It is about 42 GB and only needed once:

```bash
docker pull "$(uv run python -c 'from engine.runner import LEAN_IMAGE; print(LEAN_IMAGE)')"
```

### Run the sample

These use generated prices and a separate database, never the real ledger.

```bash
make sample-nq-research   # one research run and an unchanged rerun; one or two minutes
make sample-nq-sweep      # a five-cell parameter sweep; one or two minutes
make sample-nq-trial      # a full gated trial with diagnostics; about an hour
make ui-sample            # then open http://127.0.0.1:3000
```

The trial is slow because the gates rerun the strategy more than 150 times: neighbouring settings, a configuration grid and 100 shuffled markets. It is expected to be **rejected**. The sample has six months of made-up data, and gate 00 wants five years.

![The optimiser: every cell of the sweep, the suggestion, and what the sweep cost in trials](docs/images/optimiser.png)

*The best cell is marked and not suggested. The panel on the right shows how far the sweep raised the bar.*

## Everyday commands

| Command | What it does |
|---|---|
| `make ui` | The viewer on your own ledger |
| `make nq-trial` | A gated trial of the opening-range strategy on NQ or MNQ. Prints the plan; add `CONFIRM=1` to record and run it |
| `make trend-trial ROOT=6E …` | The same for the Donchian trend strategy on MBT, MET, 6E or 6J |
| `make paper MARKET=MNQ` | Paper trade on IBKR |
| `make kill` | Close every paper position and stop |
| `make backup` | Copy the ledger and results, and prove the copy restores |
| `make verify` | Every check and test |

Trials need their capital and margin stated, and take hours. The [Makefile](Makefile) documents each target's options, and [docs/13-operations.md](docs/13-operations.md) lists the rest.

> **Do not edit tracked files or commit while a long run is going.** Each run stamps its ledger record with the current commit, and a wrong stamp cannot be corrected.

## Architecture

```mermaid
flowchart TB
    subgraph local [One machine, localhost only]
        W[web/<br/>Next.js viewer] --> A[api/<br/>read-only FastAPI]
        W --> V[live/ viewer<br/>read-only]
        A --> PG[(PostgreSQL<br/>ledger, runs, gates)]
        A --> M[(MinIO<br/>fills and equity)]
        P[pipeline/<br/>runs, gates, statistics] --> PG
        P --> M
        P --> E[engine/<br/>LEAN in Docker]
        D[Data snapshots] --> P
        X[Holdout store] -->|gate 09 only| P
        LV[live/<br/>paper trading] --> PG
        V --> PG
    end
    LV <--> IB[IB Gateway<br/>paper account]
```

| Folder | Contents |
|---|---|
| [`engine/`](engine) | The LEAN runner, data conversion, strategies, and independent reference simulators |
| [`pipeline/`](pipeline) | Runs, gates, statistics, ledger, holdout lock, market data, spec format, migrations |
| [`api/`](api) | The viewer's read-only API |
| [`web/`](web) | The viewer |
| [`live/`](live) | Paper trading. Nothing in `api/`, `pipeline/` or `engine/` may import it, and a test enforces that |
| [`tests/`](tests) | Unit, integration and LEAN tests |
| [`design/`](design) | Reference page designs |
| [`infra/`](infra), [`scripts/`](scripts) | Local services, and the check scripts |
| [`docs/`](docs) | Specifications, decisions and current progress |

**Built with:** Python 3.12, FastAPI, Pydantic, SQLAlchemy and Alembic, NumPy and pandas, PostgreSQL 16, MinIO, Next.js and TypeScript, LEAN.

Some choices worth knowing:

- **Two implementations of each strategy.** The LEAN version is checked fill for fill against a reference simulator that shares no code with it.
- **Statistics are recomputed.** Headline numbers come from the fills and the equity curve, never from the engine's own report.
- **Runs can be reproduced.** Each records its seed, parameters, code hash, spec hash, data snapshot, engine version, pipeline version and thresholds version.

## Markets and data

| Market | Contracts | State |
|---|---|---|
| Equity index futures | NQ, MNQ | Strategy, trials and paper-trading code |
| Crypto futures (CME) | BTC, ETH, MBT, MET | Data ready; strategy and trials on MBT and MET |
| FX futures (CME) | 6E, 6J | Data ready; strategy and trials |
| Index options | SPX | In progress: data and a check against Cboe's PutWrite index |
| US stocks | Any, from a snapshot | Early path on synthetic data; not in use |

**No market data is in this repository, and none may be added.** Real data is bought by the owner from Databento under a personal-use licence and kept outside the repo, in `~/algoverify-data/`. To use your own, put the Databento files there and build a snapshot with `make snapshot-nq` or `make snapshot-futures ROOT=6E`.

Snapshots for development stop before the holdout begins. Later data can be written only to the holdout store, which every reader but gate 09 refuses.

## Paper trading

`live/` connects directly to IB Gateway on an Interactive Brokers **paper** account. It refuses any account that is not one.

- Position, daily-loss and open-order limits are checked before every order.
- `make kill` closes everything with one command.
- Delayed prices, or a gap in the feed during trading hours, stop the deployment and close its positions.
- `make reconcile` reruns the backtest over the bars the deployment recorded and compares every fill.
- `make monitor` compares daily results with the range gate 08 predicted.

A strategy that passes the gates and the paper period can be handed over as a rule sheet and a standalone program, which the owner runs outside AlgoVerify.

The risk limits that ship with it are placeholders, and the runner has not yet completed a session against IBKR.

## Development

| Command | Covers | Time |
|---|---|---|
| `bash scripts/check.sh` | Lint, types, web tests and unit tests, in parallel | A minute or two |
| `make test` | Every Python and web unit test, with the database and LEAN | About 40 minutes |
| `make e2e` | Every page at desktop and phone widths, with an accessibility check. Needs the sample data from the quick start | Minutes |
| `make verify` | All of the above, a dependency audit and a secret scan | Under an hour |

- **Commit hook.** `make setup` installs it. It runs ruff, mypy, a secret scan and the documentation size limits.
- **CI is switched off.** The workflow is in [`.github/workflows/ci.yml`](.github/workflows/ci.yml). LEAN and browser tests cannot run on a hosted runner, so `make verify` on your own machine is the real check.
- **Conventions.** Every statistic is tested against a published or hand-computed value, and randomness comes only from a seeded generator. See [docs/07-coding-standards.md](docs/07-coding-standards.md).
- **Working with Claude Code.** [CLAUDE.md](CLAUDE.md) holds the project rules it follows, with narrower ones in `.claude/rules/`.

## Status

| Phase | State |
|---|---|
| A0 to A3: setup, data, gates, research mode, optimiser, viewer, holdout, portfolio | Done |
| A4: paper trading | Built; the thirty-day paper test has not started |
| Crypto and FX futures | Data and a trend strategy built |
| A6: options | Step 6a in progress |

No strategy has passed every gate yet.

[docs/PROGRESS.md](docs/PROGRESS.md) has the current state and next steps.

## Documentation

| To learn about | Read |
|---|---|
| What is being built, and in what order | [docs/12-owner-first.md](docs/12-owner-first.md) |
| The gates, trial counting, the ledger and the holdout | [docs/03-validation-pipeline.md](docs/03-validation-pipeline.md) |
| Architecture and data model | [docs/02-architecture.md](docs/02-architecture.md) |
| The viewer and its design system | [docs/05-web-app.md](docs/05-web-app.md) |
| Security | [docs/06-security-privacy.md](docs/06-security-privacy.md) |
| Options | [docs/11-options.md](docs/11-options.md) |
| Commands, data and environment | [docs/13-operations.md](docs/13-operations.md) |
| Why something was built the way it was | [docs/decisions/](docs/decisions/README.md) |

Some of these documents still describe a customer product. It was [cancelled](docs/decisions/0072-personal-tool.md), and those parts are history.

### Methods

- Bailey and López de Prado (2014), the Deflated and Probabilistic Sharpe Ratios: gate 06.
- Bailey, Borwein, López de Prado and Zhu (2017), the probability of backtest overfitting: gate 05.
- López de Prado (2018), *Advances in Financial Machine Learning*, purging and embargo: gate 05.

## Licence and disclaimer

This is a private project with no licence granted for reuse. LEAN is a separate project under the Apache 2.0 licence.

AlgoVerify is a software tool for testing trading strategies. It does not provide investment advice. All results are hypothetical and do not predict future performance.
