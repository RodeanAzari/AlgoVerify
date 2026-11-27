"""Runs table: the reproducibility record of every run, scoped by workspace.

See docs/02-architecture.md and decision 0008. A row is inserted in the same
transaction as the run's ``trial_started`` ledger record, whose payload hash covers it.
Parameters are strategy content, so they are kept here and never in the ledger.

Revision ID: 0002
Revises: 0001
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

UPGRADE = """
CREATE TABLE runs (
    workspace_id       text        NOT NULL CHECK (workspace_id <> ''),
    run_id             text        NOT NULL CHECK (run_id <> ''),
    strategy_id        text        NOT NULL CHECK (strategy_id <> ''),
    trial_number       integer     NOT NULL CHECK (trial_number >= 1),
    created_at         timestamptz NOT NULL,
    spec_hash          text        CHECK (spec_hash ~ '^[0-9a-f]{64}$'),
    code_hash          text        NOT NULL CHECK (code_hash ~ '^[0-9a-f]{64}$'),
    parameters         jsonb       NOT NULL CHECK (jsonb_typeof(parameters) = 'object'),
    seed               bigint      NOT NULL CHECK (seed >= 0),
    data_snapshot_id   text        NOT NULL CHECK (data_snapshot_id ~ '^[0-9a-f]{64}$'),
    engine_version     text        NOT NULL CHECK (engine_version <> ''),
    pipeline_version   text        NOT NULL CHECK (pipeline_version <> ''),
    thresholds_version text,
    PRIMARY KEY (workspace_id, run_id),
    UNIQUE (workspace_id, strategy_id, trial_number)
);

ALTER TABLE runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE runs FORCE ROW LEVEL SECURITY;
CREATE POLICY runs_workspace ON runs
    USING (workspace_id = current_setting('app.workspace_id', true))
    WITH CHECK (workspace_id = current_setting('app.workspace_id', true));

-- Erasing content (docs/06) will need more; it waits for the erasable-content design.
GRANT SELECT, INSERT ON runs TO algoverify_app;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    raise RuntimeError("Run records are never dropped. Write a new migration instead.")
