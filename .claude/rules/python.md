---
paths:
  - "**/*.py"
  - "pyproject.toml"
---
# Rules for Python code

Full rules: `docs/07-coding-standards.md`.

- `ruff` for lint and format, `mypy --strict`, full type hints (tests too), no bare `except`.
- Every statistic has a test against a published or hand-computed value.
- All randomness goes through a seeded generator passed as an argument. Every run records its seed, data snapshot, engine version and code hash, and can be reproduced from them.
- Times are timezone-aware UTC. Pipeline code takes a clock as an argument and never calls the system time.
- Never drop or fill missing data silently. Raise, or record the handling in the gate result.
- A gate returns a result and never raises to signal failure; it never reads thresholds, the ledger or the database itself.
- Schema changes are Alembic migrations. Never edit a migration that has been merged. No migration rewrites ledger rows. Existing tables keep row-level security; new ones need not (0072).
- Validate input at the API boundary with a schema. Treat downloaded data and broker reports as untrusted.
- Secrets come from the environment or a file outside the repo. Nothing secret is committed or logged.
