# Commands listed in CLAUDE.md. Targets for parts not built yet fail loudly.

# Node for web/ (Node 24 or later, with pnpm). A user-level install in ~/.local/node is
# used when present; otherwise node and pnpm must be on PATH. No Next.js telemetry.
NODE_BIN ?= $(HOME)/.local/node/bin
export PATH := $(NODE_BIN):$(PATH)
export NEXT_TELEMETRY_DISABLED := 1
.PHONY: setup dev db ui ui-sample api owner-db paper kill reconcile monitor paper-exit rule-sheet handover nq-trial trend-trial backup backup-check live-viewer live-schema publish-thresholds engine-change api-owner api-schema web test e2e lint typecheck audit secrets verify sample-futures sample-nq-trial sample-nq-research sample-nq-sweep exit-harness snapshot-nq snapshot-mnq snapshot-futures cboe-download snapshot-indices snapshot-spx put-check

setup:
	uv sync
	uv run pre-commit install
	cd web && pnpm install --frozen-lockfile

dev:
	@echo "make dev: not available yet (needs Docker: database, API, worker, web)." >&2; exit 1

# Local Postgres and MinIO for integration tests (infra/docker-compose.yml). Waits until healthy.
db:
	docker compose -f infra/docker-compose.yml up -d --wait

# The local viewer's read-only API on 127.0.0.1:8000 (docs/12, decision 0039). Reads the
# sample database and sample results unless ALGOVERIFY_VIEWER_* say otherwise.
api: db
	uv run python -m api.app

# The owner's ledger database and results bucket (owner, 4 Dec): created and migrated if
# missing, never reset. `make api-owner` points the viewer at them.
owner-db: db
	uv run python -m pipeline.owner_db

# The owner's NQ opening-range strategy as a real gated trial, gates 00 to 08, in the
# owner's ledger (0060). Prints the plan only unless CONFIRM=1; takes hours.
nq-trial: owner-db
	uv run python -m pipeline.nq_trial --strategy-id $(STRATEGY) --cash $(CASH) \
		--margin $(MARGIN) $(if $(ROOT),--root $(ROOT)) $(if $(RANGE),--range-minutes $(RANGE)) \
		$(if $(SKIP_MISSING),--skip-missing) $(if $(WORKERS),--workers $(WORKERS)) \
		$(if $(CONFIRM),--confirm)

# The Donchian trend strategy as a gated trial on MBT, MET, 6E or 6J (decision 0076):
#   make trend-trial ROOT=6E STRATEGY=<id> CASH=100000 MARGIN="<initial> <maintenance>"
# prints the plan; add CONFIRM=1 to record and run it. ENTRY= and EXIT= change the channels.
trend-trial: owner-db
	uv run python -m pipeline.trend_trial --root $(ROOT) --strategy-id $(STRATEGY) \
		--cash $(CASH) --margin $(MARGIN) $(if $(ENTRY),--entry-days $(ENTRY)) \
		$(if $(EXIT),--exit-days $(EXIT)) $(if $(WORKERS),--workers $(WORKERS)) \
		$(if $(SKIP_MISSING),--skip-missing) $(if $(CONFIRM),--confirm)

# A dated copy of the owner's ledger database and results bucket, outside Docker, proved
# by restoring it into a scratch database (0059). `make backup-check DIR=` rechecks one.
backup: owner-db
	uv run python -m pipeline.owner_backup

backup-check: db
	uv run python -m pipeline.owner_backup --check $(DIR)

# Writes threshold_change for VERSION to the owner's ledger: permanent (decision 0044).
publish-thresholds: owner-db
	@test -n "$(VERSION)" || (echo "usage: make publish-thresholds VERSION=<n>" && exit 1)
	uv run python -m pipeline.publish_thresholds --database algoverify_owner --version $(VERSION)

# Writes engine_change for CHANGE to the owner's ledger: permanent (decision 0054).
engine-change: owner-db
	@test -n "$(CHANGE)" || (echo "usage: make engine-change CHANGE=<name>" && exit 1)
	uv run python -m pipeline.record_engine_change --database algoverify_owner --change $(CHANGE)

# Paper trading on IBKR (decision 0052): IB Gateway on Windows, logged in by hand, API on
# its paper port 4002. MARKET=MNQ or NQ, always named (0071). HOST=<address> if WSL cannot
# reach it on 127.0.0.1. Stop with Ctrl-C (closes positions, then ends) or `make kill`.
paper: owner-db
	@test -n "$(MARKET)" || (echo "usage: make paper MARKET=MNQ (or NQ)" && exit 1)
	uv run python -m live.run --database algoverify_owner --workspace local \
		--strategy-id nq-opening-range --market $(MARKET) --config 1 $(if $(HOST),--host $(HOST))

# The kill switch: every running deployment closes its positions and stops (0051, 0052).
kill:
	uv run python -m live.kill --database algoverify_owner --workspace local

# Rerun a stopped deployment in LEAN over its recorded bars and pair the fills (0055).
reconcile: owner-db
	uv run python -m live.reconcile --database algoverify_owner --workspace local \
		--deployment $(ID)

# A trial's deployments against the range gate 08's method predicts; alerts (0056).
monitor: owner-db
	uv run python -m live.monitor --database algoverify_owner --workspace local --trial $(TRIAL)

# The A4 exit test: a trial's paper deployments, reconciled, against live/exit_config (0061).
paper-exit: owner-db
	uv run python -m live.exit_check --database algoverify_owner --workspace local --trial $(TRIAL)

# The hand-over rule sheet for a trial; DRAFT=1 writes it even when not ready (0062).
rule-sheet: owner-db
	uv run python -m live.rule_sheet --database algoverify_owner --workspace local \
		--trial $(TRIAL) $(if $(DRAFT),--draft)

# The hand-over program's folder, with the owner's limits from live config CONFIG (0063).
handover: owner-db
	uv run python -m live.handover --database algoverify_owner --workspace local \
		--trial $(TRIAL) --config $(CONFIG)

# The whole viewer in one command: results, paper trading and the pages, on 127.0.0.1:3000
# (decision 0066). `make ui` shows the owner's ledger; `make ui-sample` the sample data.
ui: owner-db
	infra/ui.sh owner

ui-sample: db
	infra/ui.sh sample

api-owner: owner-db
	ALGOVERIFY_VIEWER_DATABASE_URL=postgresql+psycopg://algoverify_app@127.0.0.1:54329/algoverify_owner \
	ALGOVERIFY_VIEWER_OUTPUTS_BUCKET=algoverify-owner-outputs \
	uv run python -m api.app

# Regenerate the committed OpenAPI schema and the web app's types from it (docs/07).
api-schema:
	uv run python -m api.schema
	cd web && pnpm -s gen:api

# The paper-trading screens' read-only server on 127.0.0.1:8001 (0058), and its schema.
live-viewer: owner-db
	uv run python -m live.viewer

live-schema:
	uv run python -m live.viewer --schema
	cd web && pnpm -s gen:live

# The local viewer on 127.0.0.1:3000 (decision 0040). Needs `make api` running.
web:
	cd web && pnpm build && pnpm start

test: db
	uv run pytest
	cd web && pnpm -s test

# Every viewer page at desktop and phone widths with an accessibility check. Starts the
# API (sample database) and the web app unless they are already running.
e2e: db
	cd web && pnpm -s e2e

lint:
	uv run ruff check .
	uv run ruff format --check .
	cd web && pnpm -s lint

typecheck:
	uv run mypy pipeline engine api live tests
	cd web && pnpm -s typecheck
	cd web && pnpm -s exec openapi-typescript ../api/openapi.json --output .api-schema.check.ts >/dev/null \
		&& cmp -s .api-schema.check.ts lib/api-schema.ts; s=$$?; rm -f .api-schema.check.ts; \
		test $$s -eq 0 || { echo "web/lib/api-schema.ts is stale: run make api-schema" >&2; exit 1; }
	cd web && pnpm -s exec openapi-typescript ../live/openapi.json --output .live-schema.check.ts >/dev/null \
		&& cmp -s .live-schema.check.ts lib/live-schema.ts; s=$$?; rm -f .live-schema.check.ts; \
		test $$s -eq 0 || { echo "web/lib/live-schema.ts is stale: run make live-schema" >&2; exit 1; }

audit:
	uv run pip-audit --skip-editable
	cd web && pnpm audit

secrets:
	git ls-files -z --cached --others --exclude-standard | xargs -0 uv run detect-secrets-hook --baseline .secrets.baseline

verify: lint typecheck test e2e audit secrets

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

# Phase A2 exit test (docs/12, owner 4 Dec): strategies with no edge on synthetic data,
# each rejected on edge (gate 00 passed, a later gate failed). Its own database,
# algoverify_harness, never the owner's ledger. Long: hours of LEAN runs.
HARNESS_SEEDS ?= 10
exit-harness: db
	uv run python -m pipeline.exit_harness --seeds $(HARNESS_SEEDS)

# The owner's NQ snapshots from purchased Databento files (decisions 0027, 0045). Data
# stays outside the repo; override the paths if they move. The default is development
# data, ending before the holdout (NQ from 2023-12-01). Data reaching the holdout can be
# written only into the holdout store, which only gate 09 reads:
#   make snapshot-nq NQ_DATA_END=2026-11-30 \
#     NQ_SNAPSHOT=$(HOME)/algoverify-data/holdout/nq-databento-20261130
NQ_RAW ?= $(HOME)/algoverify-data/databento/GLBX.MDP3/NQ.FUT
NQ_DATA_END ?= 2023-12-01
NQ_SNAPSHOT ?= $(HOME)/algoverify-data/snapshots/nq-databento-$(subst -,,$(NQ_DATA_END))
snapshot-nq:
	uv run python -m pipeline.marketdata.databento $(NQ_RAW) $(NQ_SNAPSHOT) --data-end $(NQ_DATA_END)

# MNQ's development snapshot: NQ's prices at $2 a point (decision 0070).
snapshot-mnq:
	uv run python -m pipeline.marketdata.micro $(NQ_SNAPSHOT) \
		$(HOME)/algoverify-data/snapshots/mnq-from-nq-$(subst -,,$(NQ_DATA_END)) --micro MNQ

# Crypto and FX development snapshots from purchased Databento files (decision 0074),
# ending before their holdout (from 2024-12-01). BTC and ETH also write their micros,
# MBT and MET, on the same prices:
#   make snapshot-futures ROOT=BTC        (BTC, ETH, 6E or 6J)
# Their holdout copies, to the end of the purchased data, go only into the holdout store
# (no micro: gate 09 derives MBT and MET from these copies):
#   make snapshot-futures ROOT=BTC FUT_DATA_END=2026-12-19 FUT_MICRO= \
#     FUT_SNAPSHOTS=$(HOME)/algoverify-data/holdout
FUT_DATA_END ?= 2024-12-01
FUT_SNAPSHOTS ?= $(HOME)/algoverify-data/snapshots
FUT_TAG = $(subst -,,$(FUT_DATA_END))
FUT_LOWER = $(shell echo $(ROOT) | tr A-Z a-z)
FUT_MICRO = $(if $(filter BTC,$(ROOT)),MBT,$(if $(filter ETH,$(ROOT)),MET,))
FUT_OUT = $(FUT_SNAPSHOTS)/$(FUT_LOWER)-databento-$(FUT_TAG)
snapshot-futures:
	@test -n "$(ROOT)" || (echo "usage: make snapshot-futures ROOT=BTC|ETH|6E|6J" && exit 1)
	uv run python -m pipeline.marketdata.databento \
		$(HOME)/algoverify-data/databento/GLBX.MDP3/$(ROOT).FUT $(FUT_OUT) \
		--root $(ROOT) --data-end $(FUT_DATA_END)
	$(if $(FUT_MICRO),uv run python -m pipeline.marketdata.micro $(FUT_OUT) \
		$(FUT_SNAPSHOTS)/$(shell echo $(FUT_MICRO) | tr A-Z a-z)-from-$(FUT_LOWER)-$(FUT_TAG) \
		--micro $(FUT_MICRO))

# SPX options (A6 step 6a, decision 0077): purchased OPRA files and Cboe's free PUT inputs
# into a snapshot that ends on the last session before SPX's holdout (from 2024-12-01),
# then PUT computed from it and compared with Cboe's published PUT.
SPX_FIRST ?= 2013-04-01
SPX_DATA_END ?= 2024-11-29
SPX_INPUTS ?= $(HOME)/algoverify-data/cboe/put-inputs-20261222
SPX_SNAPSHOT ?= $(HOME)/algoverify-data/snapshots/spx-databento-$(subst -,,$(SPX_DATA_END))
snapshot-spx:
	uv run python -m pipeline.marketdata.index_options build \
		--opra $(HOME)/algoverify-data/databento/OPRA.PILLAR --inputs $(SPX_INPUTS) \
		--first $(SPX_FIRST) --data-end $(SPX_DATA_END) $(SPX_SNAPSHOT)
put-check:
	uv run python -m pipeline.put_check $(SPX_SNAPSHOT) $(SPX_INPUTS)/PUT_History.csv

# Cboe's free daily VIX, VXN, VIX3M and VIX9D history, kept with its hashes (0073).
cboe-download:
	uv run python -m pipeline.marketdata.cboe download \
		$(HOME)/algoverify-data/cboe/$(shell date -u +%Y%m%d)

# The NQ and MNQ development snapshots with those indices, cut where the prices end (0073).
snapshot-indices:
	@test -n "$(CBOE)" || (echo "usage: make snapshot-indices CBOE=<cboe-download folder>" && exit 1)
	uv run python -m pipeline.marketdata.cboe snapshot $(NQ_SNAPSHOT) $(CBOE) $(NQ_SNAPSHOT)-indices
	uv run python -m pipeline.marketdata.micro $(NQ_SNAPSHOT)-indices \
		$(HOME)/algoverify-data/snapshots/mnq-from-nq-$(subst -,,$(NQ_DATA_END))-indices --micro MNQ

