"""Gate results: one row per gate per run; the run's mode.

See docs/02-architecture.md, docs/03-validation-pipeline.md and decision 0012. Rows are
inserted with their ``gate_result`` ledger records and the run's ``run_finished`` record
in one transaction. ``runs.mode`` is null for runs from before gates existed.

Revision ID: 0003
Revises: 0002
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE runs ADD COLUMN mode text CHECK (mode IN ('standard', 'diagnostic'));

CREATE TABLE gate_results (
    workspace_id       text        NOT NULL,
    run_id             text        NOT NULL,
    gate               text        NOT NULL CHECK (gate ~ '^(0[0-9]|1[01])$'),
    result             text        NOT NULL CHECK (result IN (
        'pass', 'fail', 'error', 'reported', 'not_run', 'not_applicable')),
    statistic          text,
    value              numeric     CHECK (value NOT IN ('NaN', 'Infinity', '-Infinity')),
    op                 text        CHECK (op IN ('>=', '>', '<=', '<', 'report')),
    mark               text,
    details            jsonb       NOT NULL CHECK (jsonb_typeof(details) = 'object'),
    thresholds_version text        NOT NULL CHECK (thresholds_version <> ''),
    after_rejection    boolean     NOT NULL,
    created_at         timestamptz NOT NULL,
    PRIMARY KEY (workspace_id, run_id, gate),
    FOREIGN KEY (workspace_id, run_id) REFERENCES runs (workspace_id, run_id)
);

ALTER TABLE gate_results ENABLE ROW LEVEL SECURITY;
ALTER TABLE gate_results FORCE ROW LEVEL SECURITY;
CREATE POLICY gate_results_workspace ON gate_results
    USING (workspace_id = current_setting('app.workspace_id', true))
    WITH CHECK (workspace_id = current_setting('app.workspace_id', true));

GRANT SELECT, INSERT ON gate_results TO algoverify_app;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    raise RuntimeError("Gate results are never dropped. Write a new migration instead.")
