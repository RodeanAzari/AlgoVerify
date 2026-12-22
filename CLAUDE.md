@docs/PROGRESS.md

# AlgoVerify

AlgoVerify is the owner's own testing engine for algorithmic trading strategies: historical backtest, Monte Carlo, parameter sensitivity, walk-forward, cross-validation, stress tests and paper trading. The tests are organised as ordered gates, and a strategy's verdict is the first gate it fails. Every attempt is recorded in an append-only ledger, and every reported number is discounted by the number of attempts.

The owner is a solo developer in Ontario, Canada. Assume one developer and a small budget.

**It is a personal tool** (`docs/decisions/0072-personal-tool.md`). It is not a product and will not be sold: the customer product (Track B) and the AI layer are cancelled. It is a local, single-user engine for the owner's futures, options, crypto futures, forex and intraday strategies, with research mode, a counted optimiser and paper trading. Read `docs/12-owner-first.md` before anything else.

## Read before you work

This file holds only what is true in every session. The detail lives in `docs/`. Read the matching file before you touch that area, and update it in the same change when you alter behaviour.

| Working on | Read first |
|---|---|
| Services, data model, job queue, repo layout | `docs/02-architecture.md` |
| Gates, thresholds, trial counting, ledger, holdout | `docs/03-validation-pipeline.md` |
| Spec format and fidelity checks (the AI layer itself is cancelled) | `docs/04-ai-layer.md` |
| Pages, routes, design system, copy on screen | `docs/05-web-app.md` and `design/` |
| Sandbox, auth, tenant isolation, secrets, privacy | `docs/06-security-privacy.md` |
| Python, TypeScript, SQL, tests, git, CI | `docs/07-coding-standards.md` |
| Data licences (the rest is history of the cancelled product) | `docs/09-compliance-and-copy.md` |
| Choices only the owner can make | `docs/10-open-decisions.md` |
| Options strategies: data, fills, margin, gate changes | `docs/11-options.md` |
| What to build now: phases, research mode, optimiser, paper trading, cheap data | `docs/12-owner-first.md` |

## Current phase

**Track A, phase A4, Paper trading** (paper only; the owner trades live outside AlgoVerify, `docs/decisions/0057-paper-only.md`). A3's exit test was met on 8 December 2026: gate 09 read a holdout once in LEAN, every second read was refused, and two strategies showed combined drawdown and correlation (`docs/decisions/0049-a3-exit-check.md`); the owner confirmed the move to A4. Change this line when a phase's exit test is met. Phases are in `docs/12-owner-first.md`; Track B and A5 are cancelled (0072). While A4's thirty days run, the owner has the later phases built in this order: CME crypto futures, forex as CME FX futures (A7), then options (A6) (`docs/decisions/0074-crypto-and-fx-futures.md`). Build nothing beyond them. Do not start other work because it looks easy. Do not buy data, hosting or anything else without asking the owner first.

## Rules that are never broken

These make a result mean something to the owner (0072). A change that weakens one is a bug, whatever else it fixes.

- **1. A trial is recorded before it runs.** Write the ledger record first, then start the run. A cancelled or crashed run still counts.
- **2. The ledger is append-only.** No code path updates or deletes a ledger row. The application's database role has no UPDATE or DELETE on the ledger table.
- **3. Thresholds come from versioned config.** Never hard-code a pass mark, and never change one to make a test or a demo pass. A threshold change is itself a ledger event.
- **4. The verdict is the first failed gate.** A standard run stops there. A diagnostic run continues through gate 08 and reports every test, but its verdict is still the first failure and it never opens the holdout.
- **5. A gate that could not run is an error, never a pass.** Pass, fail and error are three distinct results.
- **6. Holdout data is read only by gate 09, once per strategy.** It lives in separate storage that no other job can mount. Each read is a ledger event.
- **15. Nothing is uncounted.** Research runs and every combination in a parameter sweep write the ledger and count as trials. Research mode never sees holdout data. No optimiser returns only its best result.
- **16. Paper trading only** (the owner's choice, 0057). It lives in `live/` and runs locally on the owner's IBKR paper account. Nothing sends an order to a real-money account until the owner changes this.

Numbers 7 to 14 were product-only rules, retired in 0072 (AI grading, customer sandbox, strategy secrecy, workspace scoping, no advice, "verified", disclaimers, vendor data shown to users), as was the customer "do not build" list. Code comments that cite them are history. Personal-use data licences still apply to the owner.

## Stack

Defaults chosen for a solo developer. Change one only with the owner's agreement, and record it in `docs/decisions/`.

- **Engine:** LEAN (open source, Apache 2.0) in Docker. The simulator is treated as solved.
- **Pipeline and API:** Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic. NumPy, pandas, SciPy and statsmodels for statistics.
- **Database:** PostgreSQL 16. Existing tables keep row-level security; new ones need not (0072).
- **Jobs:** a Postgres-backed queue. Runs are long, so jobs are resumable and metered.
- **Web:** Next.js (App Router), TypeScript in strict mode, CSS variables for design tokens.
- **Storage:** S3-compatible object storage (MinIO, local) for run outputs.

## Repo layout

```
engine/       LEAN config, strategy template, data adapters, sandbox image
pipeline/     gates, statistics, thresholds config, ledger, holdout lock
api/          FastAPI app: the viewer's read-only API
web/          Next.js app
infra/        Docker, CI, deployment
docs/         the files listed above, plus docs/decisions/
live/         owner-only paper trading; imported by nothing else
design/       reference page designs (read-only)
```

## Commands

Create these in phase 1 and keep this list true. Every one must work from a clean clone.

```
make setup       install dependencies and pre-commit hooks
make dev         start database, API, worker and web locally
make test        unit and integration tests
make e2e         browser tests against a local stack
make lint        ruff, eslint, formatting check
make typecheck   mypy --strict and tsc --noEmit
make verify      lint, typecheck, test, dependency audit, secret scan
```

## Coding standards, in short

Full rules are in `docs/07-coding-standards.md`.

- Python: `ruff` for lint and format, `mypy --strict`, full type hints, no bare `except`.
- TypeScript: strict mode, no `any`, no non-null assertions. API types are generated from the OpenAPI schema.
- Every statistic has a test against a published or hand-computed value.
- All randomness goes through a seeded generator passed as an argument. Every run records its seed, data snapshot, engine version and code hash, and can be reproduced from them.
- Times are timezone-aware UTC. Pipeline code takes a clock as an argument and never calls the system time.
- Never drop or fill missing data silently. Raise, or record the handling in the gate result.
- Schema changes are Alembic migrations. Never edit a migration that has been merged.

## Security, in short

Full rules are in `docs/06-security-privacy.md` (its customer parts are retired, 0072).

- Secrets come from the environment or a file outside the repo. Nothing secret is committed.
- Everything binds to localhost. Validate input at the API boundary with a schema; treat downloaded data and broker reports as untrusted.
- Broker connections are paper only (rule 16).
- Run `make verify` before you call work done. Do not disable a security check to get a green build.

## Website, in short

Full rules are in `docs/05-web-app.md`.

- `design/` holds one reference HTML file per page. Match its layout, spacing, type and colour. Use the tokens in `design/tokens.css`; do not add colours.
- `design/screenshots/` shows each page at 1440px wide, the only width that was checked. At other widths, where a layout breaks, fix it in the spirit of the design system and note what you changed.
- Pass and fail differ by shape and label as well as colour. Touch targets are at least 44px. Text contrast is at least 4.5:1.
- Text in `[BRACKETS]` in a design is a placeholder for real data. Strategy names and numbers in the designs are illustrative.
- Open every page you build in a browser, at desktop and phone widths, before you call it done.

## How to work

- Start each task by stating which phase and which doc it belongs to. If it belongs to a later phase, say so and stop.
- Make small changes. One purpose per commit, with tests in the same commit.
- When a decision is the owner's (see `docs/10-open-decisions.md`), ask. Do not pick silently. When you make a technical decision with lasting effect, add a short record to `docs/decisions/`.
- Say what you verified and how. "Tests pass" means you ran them. If you could not check something, say that.
- If a rule in this file blocks a task, do not work around it. Explain the conflict to the owner.
- Use conventional commit messages. Never commit data files or secrets.
