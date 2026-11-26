"""Ledger table: append-only, hash-chained, scoped by workspace.

See docs/03-validation-pipeline.md and decisions 0001 and 0003.

Revision ID: 0001
Revises:
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

UPGRADE = """
CREATE TABLE ledger (
    workspace_id       text        NOT NULL CHECK (workspace_id <> ''),
    seq                bigint      NOT NULL CHECK (seq >= 1),
    kind               text        NOT NULL CHECK (kind IN (
        'trial_started', 'gate_result', 'run_finished', 'run_cancelled', 'holdout_read',
        'threshold_change', 'report_published', 'content_erased', 'reconciliation_run')),
    created_at         timestamptz NOT NULL,
    payload_hash       text        NOT NULL CHECK (payload_hash ~ '^[0-9a-f]{64}$'),
    strategy_id        text,
    trial_number       integer     CHECK (trial_number >= 1),
    run_id             text,
    spec_hash          text        CHECK (spec_hash ~ '^[0-9a-f]{64}$'),
    code_hash          text        CHECK (code_hash ~ '^[0-9a-f]{64}$'),
    data_snapshot_id   text,
    thresholds_version text,
    engine_version     text,
    seed               bigint      CHECK (seed >= 0),
    prev_hash          text        NOT NULL CHECK (prev_hash ~ '^[0-9a-f]{64}$'),
    hash               text        NOT NULL CHECK (hash ~ '^[0-9a-f]{64}$'),
    PRIMARY KEY (workspace_id, seq)
);

-- Append-only for every role, including the owner. Privileges already stop the app role;
-- the triggers also stop migrations and manual sessions.
CREATE FUNCTION ledger_refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'ledger is append-only: % refused', TG_OP;
END;
$$;
CREATE TRIGGER ledger_no_update_delete BEFORE UPDATE OR DELETE ON ledger
    FOR EACH ROW EXECUTE FUNCTION ledger_refuse_change();
CREATE TRIGGER ledger_no_truncate BEFORE TRUNCATE ON ledger
    FOR EACH STATEMENT EXECUTE FUNCTION ledger_refuse_change();

-- Rows are visible and insertable only for the workspace set on the transaction.
-- Unset means no rows: the policy fails closed.
ALTER TABLE ledger ENABLE ROW LEVEL SECURITY;
ALTER TABLE ledger FORCE ROW LEVEL SECURITY;
CREATE POLICY ledger_workspace ON ledger
    USING (workspace_id = current_setting('app.workspace_id', true))
    WITH CHECK (workspace_id = current_setting('app.workspace_id', true));

GRANT USAGE ON SCHEMA public TO algoverify_app;
GRANT SELECT, INSERT ON ledger TO algoverify_app;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    raise RuntimeError("The ledger is never dropped. Write a new migration instead.")
