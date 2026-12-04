"""The counted optimiser (docs/12-owner-first.md, "Counted optimiser"; decision 0037).

- Ledger kinds ``sweep_started`` (a sweep's declaration, written with every cell's
  opening record before any cell runs) and ``sweep_choice`` (the owner's pick of a
  cell). This widens the ``kind`` check; it rewrites no ledger row.
- ``sweeps``: a declared parameter grid, its cell count and what was shown before it
  ran (the trials it adds and gate 06's bar before and after). Insert and select only.
  The best cell is never stored as a recommendation.
- ``runs.sweep_id`` and ``runs.sweep_cell``: each cell is a research run and a trial of
  its own, never a rerun (owner, 3 Dec).
- ``sweep_choices``: each cell the owner picked, and whether it was the suggestion.

Revision ID: 0007
Revises: 0006
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE ledger DROP CONSTRAINT ledger_kind_check;
ALTER TABLE ledger ADD CONSTRAINT ledger_kind_check CHECK (kind IN (
    'trial_started', 'gate_result', 'run_finished', 'run_cancelled', 'holdout_read',
    'threshold_change', 'report_published', 'content_erased', 'reconciliation_run',
    'robustness_run', 'exploration_run', 'sweep_started', 'sweep_choice'));

CREATE TABLE sweeps (
    workspace_id     text        NOT NULL,
    sweep_id         text        NOT NULL,
    strategy_id      text        NOT NULL,
    created_at       timestamptz NOT NULL,
    axes             jsonb       NOT NULL,
    n_cells          integer     NOT NULL CHECK (n_cells >= 1),
    trials_before    integer     NOT NULL CHECK (trials_before >= 0),
    shown            jsonb       NOT NULL,
    PRIMARY KEY (workspace_id, sweep_id)
);

ALTER TABLE sweeps ENABLE ROW LEVEL SECURITY;
ALTER TABLE sweeps FORCE ROW LEVEL SECURITY;
CREATE POLICY sweeps_workspace ON sweeps
    USING (workspace_id = current_setting('app.workspace_id', true))
    WITH CHECK (workspace_id = current_setting('app.workspace_id', true));
GRANT SELECT, INSERT ON sweeps TO algoverify_app;

ALTER TABLE runs ADD COLUMN sweep_id text;
ALTER TABLE runs ADD COLUMN sweep_cell integer;
ALTER TABLE runs ADD CONSTRAINT runs_sweep_fkey
    FOREIGN KEY (workspace_id, sweep_id) REFERENCES sweeps (workspace_id, sweep_id);
ALTER TABLE runs ADD CONSTRAINT runs_sweep_cell CHECK (
    (sweep_id IS NULL) = (sweep_cell IS NULL)
    AND (sweep_id IS NULL OR (mode = 'research' AND rerun_of IS NULL AND sweep_cell >= 0)));
CREATE UNIQUE INDEX runs_sweep_cell_unique
    ON runs (workspace_id, sweep_id, sweep_cell) WHERE sweep_id IS NOT NULL;
-- So a choice can only name a cell of its own sweep.
ALTER TABLE runs ADD CONSTRAINT runs_run_sweep_key UNIQUE (workspace_id, run_id, sweep_id);

CREATE TABLE sweep_choices (
    workspace_id text        NOT NULL,
    sweep_id     text        NOT NULL,
    run_id       text        NOT NULL,
    suggested    boolean     NOT NULL,
    created_at   timestamptz NOT NULL,
    FOREIGN KEY (workspace_id, sweep_id) REFERENCES sweeps (workspace_id, sweep_id),
    FOREIGN KEY (workspace_id, run_id, sweep_id)
        REFERENCES runs (workspace_id, run_id, sweep_id)
);

ALTER TABLE sweep_choices ENABLE ROW LEVEL SECURITY;
ALTER TABLE sweep_choices FORCE ROW LEVEL SECURITY;
CREATE POLICY sweep_choices_workspace ON sweep_choices
    USING (workspace_id = current_setting('app.workspace_id', true))
    WITH CHECK (workspace_id = current_setting('app.workspace_id', true));
GRANT SELECT, INSERT ON sweep_choices TO algoverify_app;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    raise RuntimeError("Ledger kinds and run records are never dropped. Write a new migration.")
