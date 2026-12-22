# AlgoVerify

@docs/PROGRESS.md

AlgoVerify is the owner's own testing engine for algorithmic trading strategies: historical backtest, Monte Carlo, parameter sensitivity, walk-forward, cross-validation, stress tests and paper trading. The tests are organised as ordered gates, and a strategy's verdict is the first gate it fails. Every attempt is recorded in an append-only ledger, and every reported number is discounted by the number of attempts.

The owner is a solo developer in Ontario, Canada. Assume one developer and a small budget.

**It is a personal tool** (`docs/decisions/0072-personal-tool.md`). It is not a product and will not be sold: the customer product (Track B) and the AI layer are cancelled. It is a local, single-user engine for the owner's futures, options, crypto futures, forex and intraday strategies, with research mode, a counted optimiser and paper trading. Read `docs/12-owner-first.md` before anything else.

The current phase, its constraints and the next steps are in `docs/PROGRESS.md`, loaded above. Do not start work outside the current phase because it looks easy. Do not buy data, hosting or anything else without asking the owner first.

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

Options work adds three rules with the same standing: `docs/11-options.md`, "Three rules that apply only to options".

## Where the global rules differ here

- **No commits and no edits to tracked files while a long run is going** (gated trial, sweep, exit harness, paper session). Each run stamps its record with the current commit, `-dirty` if tracked files changed, and the ledger cannot be corrected. Keep the work as a patch in the scratchpad, or in untracked files, until the run ends. This overrides "commit each step" and "rewrite PROGRESS.md after each step".
- Global rules 14 and 15 (product projects) and 5 (projects that call an LLM) do not apply: this is a personal tool with no AI layer.
- The docs keep their numbered names. `docs/12-owner-first.md` is the build plan's index, `docs/02-architecture.md` the architecture, `docs/06-security-privacy.md` the security doc. Decision records keep the format in `docs/decisions/README.md`.
- Commit checks run through the pre-commit framework. Never set `core.hooksPath`: it switches them off without a message. detect-secrets is the secret scanner; do not add a second.

## Stack

Defaults chosen for a solo developer. Change one only with the owner's agreement, and record it in `docs/decisions/`.

- **Engine:** LEAN (open source, Apache 2.0) in Docker. The simulator is treated as solved.
- **Pipeline and API:** Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic. NumPy and pandas for statistics; SciPy and statsmodels are agreed but not installed, since nothing uses them yet.
- **Database:** PostgreSQL 16. Existing tables keep row-level security; new ones need not (0072).
- **Jobs:** a Postgres-backed queue is the agreed design and is not built. Runs start from the command line.
- **Web:** Next.js (App Router), TypeScript in strict mode, CSS variables for design tokens.
- **Storage:** S3-compatible object storage (MinIO, local) for run outputs.

## Code map

```
engine/       LEAN runner and data conversion, strategies (algorithms/), independent reference simulators
pipeline/     runs, gates/ (thresholds/ holds the marks), stats/, ledger/, marketdata/, spec/, db/ migrations, holdout lock
api/          FastAPI app: the viewer's read-only API; openapi.json is generated
web/          Next.js viewer; lib/api-schema.ts and lib/live-schema.ts are generated
live/         owner-only paper trading on IBKR; never imported by api/, pipeline/ or engine/
infra/        docker-compose for Postgres and MinIO, ui.sh
tests/        mirrors the code; integration/ needs `make db`; marker `lean` needs the LEAN image
design/       reference page designs (read-only)
scripts/      check.sh (fast checks), check-docs.sh (doc limits), on-stop.sh (Claude's Stop hook)
runs/         local run outputs, gitignored
```

## Commands

```
make setup               dependencies and the pre-commit hook; run it in every clone
bash scripts/check.sh    fast checks: lint, types, web tests, all unit tests in parallel; about 90 s
make ui                  the whole viewer on the owner's ledger, 127.0.0.1:3000
make db                  Postgres and MinIO, which the integration tests need
make test                every pytest test, LEAN included, and vitest; about 40 minutes
make e2e                 browser tests against a local stack
make lint                ruff, eslint, formatting check
make typecheck           mypy --strict, tsc, and that the generated API types are current
make verify              lint, typecheck, test, e2e, dependency audit, secret scan
```

`make dev` is a placeholder that exits with an error; use `make ui`. Trials, paper trading, snapshots and backups are in `docs/13-operations.md`.

## Gotchas

- LEAN is slow and its image is about 42 GB. Tests marked `lean` never run in CI, so run `make test` here before calling engine, gate or strategy work done.
- LEAN stops a run at 900 s (`engine/runner.py`, `Limits`). Fourteen years of minute bars does not fit.
- Before starting anything long, commit first: see "Where the global rules differ here".
- An API model change needs `make api-schema` (or `make live-schema`), or `make typecheck` fails on stale types.
- When replacing `docs/` with files from Windows, merge; never overwrite the folder.
- After `make setup`, check that `.git/hooks/pre-commit` exists. Without it nothing is checked at commit.

## Definition of done

`docs/07-coding-standards.md` has the full list. In short: `scripts/check.sh` passes (the Stop hook runs it), `make verify` is green, new behaviour has tests, pages were opened in a browser at desktop and phone widths, the matching doc is updated, and the report says what was not verified. Never disable a check to get a green build.

## How we work

**Session start**
1. Check the repo matches "Verified state" in PROGRESS.md: branch, uncommitted work, last checks. Report a difference first.
2. State which phase and doc the task belongs to. If it belongs to a later phase, say so and stop. If the handoff is unclear or more than a few days old, confirm the next step with the owner.

**Each step**
3. Read the current phase file in `docs/phases/` in full, and the doc the table below names. Build only its steps, in order. If something is not specified, ask; never invent a requirement or a result.
4. Work in small steps and run the relevant checks after each.
5. Commit one purpose at a time, tests in the same commit, conventional commit messages, never data files. Then rewrite PROGRESS.md. Only the main session writes it.
6. When a decision is the owner's (`docs/10-open-decisions.md`), ask. If a rule here blocks a task, explain the conflict; do not work around it.

**End of a phase**
7. Run `make verify` and go through the phase file's done-when list with evidence for each item.
8. Review the phase's changes: `/code-review`, `/simplify`, and `/security-review` if it touched `live/`, the holdout, the ledger or credentials.
9. Check the code still matches the docs in the table. Record the result in the phase table of `docs/12-owner-first.md` and move the phase file to `docs/archive/phases/`.
10. Remove gotchas that no longer apply. Revise the next phase's file with what this one taught and get the owner's OK before building.

**Session end**
11. PROGRESS.md is current, with open questions. A choice that is hard to reverse, surprising and a real trade-off has a record in `docs/decisions/`. Traps that cost time are in Gotchas. `bash scripts/check-docs.sh` passes: trim by moving content, never raise a limit.

## Where to look

Read the matching file before you touch that area, and update it in the same change when behaviour changes. `.claude/rules/` adds short rules when Python, web or live-trading files are touched.

| Working on | Read first |
|---|---|
| The current step | the phase file in `docs/phases/` |
| Phase order, research mode, optimiser, portfolio, paper trading, cheap data | `docs/12-owner-first.md` |
| Services, data model, job queue | `docs/02-architecture.md` |
| Gates, thresholds, trial counting, ledger, holdout | `docs/03-validation-pipeline.md` |
| Spec format and fidelity checks (the AI layer itself is cancelled) | `docs/04-ai-layer.md` |
| Pages, routes, design system, copy on screen | `docs/05-web-app.md` and `design/` |
| Sandbox, secrets, broker connections, privacy | `docs/06-security-privacy.md` (its customer parts are retired, 0072) |
| Python, TypeScript, SQL, tests, git, CI | `docs/07-coding-standards.md` |
| Data licences (the rest is history of the cancelled product) | `docs/09-compliance-and-copy.md` |
| Choices only the owner can make | `docs/10-open-decisions.md` |
| Options strategies: data, fills, margin, gate changes | `docs/11-options.md` |
| Commands, data on this machine, environment | `docs/13-operations.md` |
| Why something was built that way | `docs/decisions/README.md`, the index |
