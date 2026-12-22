# Coding standards

The aim is code one person can maintain for years, and results a stranger can reproduce.

## Python

- Python 3.12. Dependencies in `pyproject.toml` with a committed lockfile.
- `ruff` for linting and formatting. `mypy --strict`. Both run in pre-commit and CI.
- Type hints on every function, including tests. No `Any` unless a comment says why.
- Pydantic models at every boundary: API requests and responses, job payloads, config files, sandbox outputs. Inside the pipeline, use frozen dataclasses or Pydantic models, not loose dicts.
- No bare `except`, and no `except Exception` that swallows. Catch the specific error or let it rise.
- Pure functions for statistics: inputs in, result out, no I/O, no globals.
- No module-level state. No work at import time.
- Functions over about 50 lines, or with more than five parameters, need a reason.
- Public functions have a docstring that states units, conventions and the source paper where there is one.

## Numerics, randomness and time

Most bugs that matter in this product are here.

- **Randomness.** Create one `numpy.random.Generator` from the run's seed and pass it down as an argument. Never call `np.random.*` or `random.*` globally. Never seed from the clock.
- **Time.** All timestamps are timezone-aware UTC. Trading days come from an exchange calendar, never from weekday arithmetic. Pipeline code receives a clock object and never calls `datetime.now()`.
- **Look-ahead.** A value used to decide a trade at time *t* must be knowable before *t*. Shift explicitly and test it. Signals are computed on as-traded prices, returns on adjusted prices.
- **Missing data.** Never `dropna()` or `fillna()` silently. Raise, or record the count and the handling in the gate result.
- **Floats.** Returns and statistics are `float64`. Compare with an explicit tolerance. Document the tolerance used by reproducibility tests.
- **Money.** Billing amounts are integers in the smallest currency unit. Never floats.
- **Annualisation.** One module defines periods per year, the Sharpe convention and the risk-free treatment. Nothing else hard-codes 252.
- **pandas.** Set dtypes explicitly. No chained assignment. Sort and check the index before any rolling or shift operation.

## Pipeline code

- A gate is a function from a typed input to a `GateResult`. It never raises to signal failure; a strategy failing is a normal result.
- An exception inside a gate means the gate could not run. The runner converts it to `error` and stops. It is never treated as a pass.
- Gates do not read thresholds themselves. The runner passes the mark in.
- Gates do not write to the ledger or the database. The runner does.
- No gate knows which plan the customer is on.

## TypeScript and React

- `strict` on, plus `noUncheckedIndexedAccess`. No `any`, no `@ts-ignore`, no non-null `!`.
- ESLint and Prettier in pre-commit and CI.
- API types are generated from the OpenAPI schema. Validate anything else that crosses a boundary with a schema.
- Server components by default. A client component needs interactivity to justify it.
- Components are small and take data as props. Data fetching lives in route files or dedicated hooks.
- No colour, font or spacing literal in a component. Use the tokens.
- User-supplied text is rendered as text. `dangerouslySetInnerHTML` is banned.

## API

- REST under `/v1`. Resource names are plural nouns. The OpenAPI schema is generated from code and committed.
- Creating a run takes an idempotency key, so a retry cannot create a second trial.
- Lists are paginated. Errors use one shape: a stable code, a human message, a request ID.
- No endpoint returns strategy content to a caller outside the owning workspace, including in error messages.

## Database

- Alembic migrations, reviewed like code. Never edit a merged migration; add a new one.
- Migrations are safe to run on a live database: add columns as nullable, backfill, then constrain.
- Every tenant table gets `workspace_id`, an index on it, and a row-level security policy in the same migration.
- Foreign keys and `NOT NULL` wherever true. Timestamps are `timestamptz`.
- The ledger table gets no migration that rewrites rows. Ever.

## Tests

- `pytest`. Tests live beside the code they test or in a mirrored `tests/` tree.
- **Statistics:** each has a test against a value from the source paper or one computed by hand, plus property tests with `hypothesis` for invariants (for example, the Deflated Sharpe does not rise when the trial count rises).
- **Ledger:** tests for chain verification, tamper detection, canonical JSON vectors, and that the application role cannot update or delete.
- **Pipeline:** the always-pass list in `03-validation-pipeline.md` runs in CI.
- **API:** every endpoint has a success test, a validation test and a cross-workspace test.
- **Web:** component tests for logic; browser tests for the main flows (sign up, upload a trade log, read a report, open the ledger); an accessibility check on every page.
- Fixtures are synthetic. No real customer data, and no vendor data, in the repo.
- A bug fix starts with a failing test.
- Do not weaken or delete a test to make a build pass. If a test is wrong, say why in the commit.

## Git and review

- Trunk-based. Short branches, small pull requests, one purpose each.
- Conventional commit messages: `feat:`, `fix:`, `refactor:`, `test:`, `docs:`, `chore:`.
- A pull request states what changed, why, how it was verified, and which doc was updated.
- `make verify` passes before merge. CI runs what a hosted runner can (see CI below).
- Never commit secrets, data files, notebooks with output, or customer content. `.gitignore` covers `data/`, `.env*` and run outputs from the first commit.

## CI

On every pull request and push to main (`.github/workflows/ci.yml`): the doc limits, `scripts/check.sh` (lint, type-check, web and unit tests), integration tests, dependency audit and secret scan. LEAN tests and browser tests do not run there: the first need a 42 GB image, the second a sample database that only LEAN runs can fill. `make verify` runs them locally.

## Documentation

- When behaviour changes, the matching file in `docs/` changes in the same pull request.
- A decision that is costly to reverse gets a record in `docs/decisions/`.
- Comments explain why, not what. Delete commented-out code.
- Keep `CLAUDE.md` under 200 lines. Detail belongs in `docs/`.

## Definition of done

A task is done when: the code is typed and formatted; tests cover the new behaviour and pass; `make verify` is green; security checklist items that apply are met; the page, if any, was opened in a browser at desktop and phone widths; the docs are updated; and the summary says what was verified and what was not.
