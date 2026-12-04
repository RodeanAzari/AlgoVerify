# Commands listed in CLAUDE.md. Targets for parts not built yet fail loudly.
.PHONY: setup dev db api test e2e lint typecheck audit secrets verify sample-futures sample-nq-trial sample-nq-research sample-nq-sweep snapshot-nq

setup:
	uv sync
	uv run pre-commit install

dev:
	@echo "make dev: not available yet (needs Docker: database, API, worker, web)." >&2; exit 1

# Local Postgres and MinIO for integration tests (infra/docker-compose.yml). Waits until healthy.
db:
	docker compose -f infra/docker-compose.yml up -d --wait

# The local viewer's read-only API on 127.0.0.1:8000 (docs/12, decision 0039). Reads the
# sample database and sample results unless ALGOVERIFY_VIEWER_* say otherwise.
api: db
	uv run python -m api.app

test: db
	uv run pytest

e2e:
	@echo "make e2e: not available yet (no web app in phase 1)." >&2; exit 1

lint:
	uv run ruff check .
	uv run ruff format --check .

typecheck:
	uv run mypy pipeline engine api tests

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

# Research mode (docs/12, decision 0036): the same strategy as a research run on synthetic
# data, then an unchanged rerun, which is not a new trial. Sample database only.
sample-nq-research: db
	uv run python -m pipeline.research_sample

# The counted optimiser (docs/12, decision 0037): a five-cell sweep on synthetic data, its
# cost shown first, then the whole surface. Every cell is a trial. Sample database only.
sample-nq-sweep: db
	uv run python -m pipeline.sweep_sample

# The owner's NQ snapshot from purchased Databento files (decision 0027). Data stays
# outside the repo; override the paths if they move.
NQ_RAW ?= $(HOME)/algoverify-data/databento/GLBX.MDP3/NQ.FUT
NQ_DATA_END ?= 2026-11-30
NQ_SNAPSHOT ?= $(HOME)/algoverify-data/snapshots/nq-databento-$(subst -,,$(NQ_DATA_END))
snapshot-nq:
	uv run python -m pipeline.marketdata.databento $(NQ_RAW) $(NQ_SNAPSHOT) --data-end $(NQ_DATA_END)

