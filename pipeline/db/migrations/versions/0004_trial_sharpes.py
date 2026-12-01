"""Trial Sharpe: the per-period Sharpe of every completed backtest.

Gate 06 needs the variance of Sharpe across all of a strategy's trials, rejected ones
included (docs/03, "Rejections are kept"), so it is recorded for every completed run,
whichever gate the run stopped at. ``sharpe`` is null when it is undefined (for example
flat equity). Inserted with the run's ``run_finished`` record in one transaction.
See decision 0015.

Revision ID: 0004
Revises: 0003
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

UPGRADE = """
CREATE TABLE trial_sharpes (
    workspace_id text        NOT NULL,
    run_id       text        NOT NULL,
    sharpe       numeric     CHECK (sharpe NOT IN ('NaN', 'Infinity', '-Infinity')),
    n_returns    integer     NOT NULL CHECK (n_returns >= 0),
    created_at   timestamptz NOT NULL,
    PRIMARY KEY (workspace_id, run_id),
    FOREIGN KEY (workspace_id, run_id) REFERENCES runs (workspace_id, run_id)
);

ALTER TABLE trial_sharpes ENABLE ROW LEVEL SECURITY;
ALTER TABLE trial_sharpes FORCE ROW LEVEL SECURITY;
CREATE POLICY trial_sharpes_workspace ON trial_sharpes
    USING (workspace_id = current_setting('app.workspace_id', true))
    WITH CHECK (workspace_id = current_setting('app.workspace_id', true));

GRANT SELECT, INSERT ON trial_sharpes TO algoverify_app;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    raise RuntimeError("Trial Sharpe rows are never dropped. Write a new migration instead.")
