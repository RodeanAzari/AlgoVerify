"""How each run ended, readable by the viewer (decision 0038).

The ledger holds only the hash of a run's closing payload. ``run_closes`` keeps the
payload itself (status, error type, result hash, mode, first failed gate), written in the
same transaction as the closing record, so the viewer can show it and anyone can check it
against the chain. One row per run. Insert and select only. The payload holds no strategy
content: errors are named by type, or by an engine message written to carry none
(decision 0007).

Revision ID: 0008
Revises: 0007
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

UPGRADE = """
CREATE TABLE run_closes (
    workspace_id text        NOT NULL,
    run_id       text        NOT NULL,
    kind         text        NOT NULL CHECK (kind IN ('run_finished', 'run_cancelled')),
    payload      jsonb       NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    created_at   timestamptz NOT NULL,
    PRIMARY KEY (workspace_id, run_id),
    FOREIGN KEY (workspace_id, run_id) REFERENCES runs (workspace_id, run_id),
    CHECK (payload->>'run_id' = run_id)
);

ALTER TABLE run_closes ENABLE ROW LEVEL SECURITY;
ALTER TABLE run_closes FORCE ROW LEVEL SECURITY;
CREATE POLICY run_closes_workspace ON run_closes
    USING (workspace_id = current_setting('app.workspace_id', true))
    WITH CHECK (workspace_id = current_setting('app.workspace_id', true));
GRANT SELECT, INSERT ON run_closes TO algoverify_app;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    raise RuntimeError("Run records are never dropped. Write a new migration instead.")
