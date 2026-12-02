# Commands listed in CLAUDE.md. Targets for parts not built yet fail loudly.
.PHONY: setup dev db test e2e lint typecheck audit secrets verify sample-futures sample-nq-trial

setup:
	uv sync
	uv run pre-commit install

dev:
	@echo "make dev: not available yet (needs Docker: database, API, worker, web)." >&2; exit 1

# Local Postgres and MinIO for integration tests (infra/docker-compose.yml). Waits until healthy.
db:
	docker compose -f infra/docker-compose.yml up -d --wait

test: db
	uv run pytest

e2e:
	@echo "make e2e: not available yet (no web app in phase 1)." >&2; exit 1

lint:
	uv run ruff check .
	uv run ruff format --check .

typecheck:
	uv run mypy pipeline engine tests

audit:
	uv run pip-audit --skip-editable

secrets:
	git ls-files -z --cached --others --exclude-standard | xargs -0 uv run detect-secrets-hook --baseline .secrets.baseline

verify: lint typecheck test audit secrets

# Phase A0 exit test (docs/12): a synthetic futures backtest in the LEAN sandbox.
# Needs Docker and the pinned LEAN image. Writes to a new temporary folder.
sample-futures:
	uv run python -m engine.futures_sample

# Phase A1 exit test (docs/12, decision 0026): the NQ opening-range breakout on synthetic
# data as a logged trial, checked against the reference. Needs Docker and `make db`; uses
# its own local database, algoverify_sample, never the owner's ledger.
sample-nq-trial: db
	uv run python -m pipeline.futures_trial
