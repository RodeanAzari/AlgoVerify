# AlgoVerify

AlgoVerify is an independent audit for algorithmic trading strategies. Under it is a full testing engine: historical backtest, Monte Carlo, parameter sensitivity, walk-forward, cross-validation, stress tests and paper trading. The tests are organised as twelve ordered gates, and a strategy's verdict is the first gate it fails. Every attempt is recorded in an append-only ledger, and every reported number is discounted by the number of attempts. The product reports test results. It never tells anyone what to trade.

The owner is a solo founder in Ontario, Canada. Assume one developer and a small budget.

**It is built for the owner first.** Track A is a local, single-user engine for the owner's own futures, options and intraday strategies, with research mode, a counted optimiser and paper trading. Track B, the product for customers, starts only when the owner says so. Read `docs/12-owner-first.md` before anything else.

## Read before you work

This file holds only what is true in every session. The detail lives in `docs/`. Read the matching file before you touch that area, and update it in the same change when you alter behaviour.

| Working on | Read first |
|---|---|
| What the product is, who pays, plans and prices | `docs/01-product.md` |
| Services, data model, job queue, repo layout | `docs/02-architecture.md` |
| Gates, thresholds, trial counting, ledger, holdout | `docs/03-validation-pipeline.md` |
| Spec format, code generation, fidelity checks, LLM use | `docs/04-ai-layer.md` |
| Pages, routes, design system, copy on screen | `docs/05-web-app.md` and `design/` |
| Sandbox, auth, tenant isolation, secrets, privacy | `docs/06-security-privacy.md` |
| Python, TypeScript, SQL, tests, git, CI | `docs/07-coding-standards.md` |
| What to build now and what waits | `docs/08-roadmap.md` |
| Wording, disclaimers, data licences, legal limits | `docs/09-compliance-and-copy.md` |
| Choices only the owner can make | `docs/10-open-decisions.md` |
| Options strategies: data, fills, margin, gate changes | `docs/11-options.md` |
| The owner-first build: Track A phases, research mode, optimiser, live trading, cheap data | `docs/12-owner-first.md` |

## Current phase

**Track A, phase A4, Paper trading** (paper only; the owner trades live outside AlgoVerify, `docs/decisions/0057-paper-only.md`). A3's exit test was met on 8 December 2026: gate 09 read a holdout once in LEAN, every second read was refused, and two strategies showed combined drawdown and correlation (`docs/decisions/0049-a3-exit-check.md`); the owner confirmed the move to A4. Change this line when a phase's exit test is met. Track A phases are in `docs/12-owner-first.md`; Track B phases are in `docs/08-roadmap.md` and are not started. Build only the current phase. Do not start a later phase's work because it looks easy. Do not buy or assume a commercial data licence, hosting or legal review during Track A.

## Rules that are never broken

These are the product. A change that weakens one is a bug, whatever else it fixes.

1. **A trial is recorded before it runs.** Write the ledger record first, then start the run. A cancelled or crashed run still counts.
2. **The ledger is append-only.** No code path updates or deletes a ledger row. The application's database role has no UPDATE or DELETE on the ledger table.
3. **Thresholds come from versioned config.** Never hard-code a pass mark, and never change one to make a test or a demo pass. A threshold change is itself a ledger event.
4. **The verdict is the first failed gate.** A standard run stops there. A diagnostic run continues through gate 08 and reports every test, but its verdict is still the first failure and it never opens the holdout.
5. **A gate that could not run is an error, never a pass.** Pass, fail and error are three distinct results.
6. **Holdout data is read only by gate 09, once per strategy.** It lives in separate storage that no other job can mount. Each read is a ledger event.
7. **The AI never grades its own work.** Generated code fills a fixed template. It cannot touch data loading, fills, costs or the clock. Every AI build is checked by executing it.
8. **Customer code never runs in an application process.** It runs in a sandbox with no network, a read-only data mount and hard resource limits.
9. **Strategy content is secret.** Specs, code, trade logs and parameters never appear in logs, error reports, analytics or test fixtures, and are never used to train anything.
10. **Every query is scoped to a workspace.** There is no endpoint, job or report that can read another workspace's data.
11. **No advice.** Output describes test results ("failed gate 06"). It never says buy, sell, hold, good or bad investment, and is never tailored to a person's finances.
12. **"Verified" means gates 00 to 10 passed on the full pipeline.** A trade-log audit is never called verified.
13. **No invented numbers.** No testimonials, customer counts, performance claims or sample results presented as real. Every page with results says they are hypothetical.
14. **Vendor market data is not shown to users** unless the licence for that vendor allows it. Check `docs/09-compliance-and-copy.md` first.
15. **Nothing is uncounted.** Research runs and every combination in a parameter sweep write the ledger and count as trials. Research mode never sees holdout data.
16. **Paper trading is the owner's alone.** It lives in `live/`, runs locally on the owner's IBKR paper account, and is never reachable from the customer product. Nothing sends an order to a real-money account (0057).

## Do not build

For customers: trade execution, auto-trading, copy trading, a strategy marketplace, signals, an open-ended research chat over market data, or a model picker. For anyone: an optimiser or sandbox that does not count its trials, or that returns only the best result. Each moves toward regulated advice or contradicts the audit. If a task seems to need one, stop and ask the owner.

Allowed since 1 December 2026: research mode, the counted optimiser, and the owner's own paper trading, under the rules in `docs/12-owner-first.md`.

## Stack

Defaults chosen for a solo developer. Change one only with the owner's agreement, and record it in `docs/decisions/`.

- **Engine:** LEAN (open source, Apache 2.0) in Docker. The simulator is treated as solved.
- **Pipeline and API:** Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic. NumPy, pandas, SciPy and statsmodels for statistics.
- **Database:** PostgreSQL 16. Row-level security on every tenant table.
- **Jobs:** a Postgres-backed queue. Runs are long, so jobs are resumable and metered.
- **Web:** Next.js (App Router), TypeScript in strict mode, CSS variables for design tokens.
- **Auth:** a maintained provider or library. Never hand-roll password storage or session crypto.
- **Payments:** Stripe Checkout and Billing. Card data never touches our servers.
- **Storage:** S3-compatible object storage, encrypted, for uploads and run outputs.

## Repo layout

```
engine/       LEAN config, strategy template, data adapters, sandbox image
pipeline/     gates, statistics, thresholds config, ledger, holdout lock
ai/           intake, spec builder, code generation, fidelity checks
api/          FastAPI app, auth, billing, job enqueueing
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

Full rules are in `docs/06-security-privacy.md`.

- Secrets come from the environment or a secrets manager. Nothing secret is committed, logged or sent to the browser.
- Validate every input at the API boundary with a schema. Treat uploads, papers, sandbox outputs and LLM outputs as untrusted.
- Every endpoint checks both that the caller is signed in and that the object belongs to their workspace. Write a test that proves another workspace gets a 404.
- Strategy names and other user text appear on public pages. Escape on output and keep a strict Content Security Policy.
- Broker connections for monitoring are read-only. Refuse credentials that can place trades.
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
- Use conventional commit messages. Never commit data files, customer content or secrets.
