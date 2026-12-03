"""Research runs (docs/12-owner-first.md, "Research mode"; decision 0036).

- Ledger kind ``exploration_run``: a research run's opening record, written before the
  run starts, in place of ``trial_started``. This widens the ``kind`` check; it rewrites
  no ledger row.
- ``runs.mode`` may be ``research``: a backtest with costs and statistics, no gates.
- ``runs.data_until``: the last session whose data was mounted. A research run never
  sees the holdout, so its data stops before it. Null for runs given the whole snapshot.
- ``runs.rerun_of``: a research rerun with the same code hash, parameters, snapshot and
  data cut is not a new trial (docs/12). It gets its own run, keeps the trial number of
  the run it repeats and names that run here. Trial numbers stay unique among runs that
  are not reruns.

Revision ID: 0006
Revises: 0005
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE ledger DROP CONSTRAINT ledger_kind_check;
ALTER TABLE ledger ADD CONSTRAINT ledger_kind_check CHECK (kind IN (
    'trial_started', 'gate_result', 'run_finished', 'run_cancelled', 'holdout_read',
    'threshold_change', 'report_published', 'content_erased', 'reconciliation_run',
    'robustness_run', 'exploration_run'));

ALTER TABLE runs DROP CONSTRAINT runs_mode_check;
ALTER TABLE runs ADD CONSTRAINT runs_mode_check
    CHECK (mode IN ('standard', 'diagnostic', 'research'));

ALTER TABLE runs ADD COLUMN data_until date;
ALTER TABLE runs ADD COLUMN rerun_of text;
ALTER TABLE runs ADD CONSTRAINT runs_rerun_of_fkey
    FOREIGN KEY (workspace_id, rerun_of) REFERENCES runs (workspace_id, run_id);
ALTER TABLE runs ADD CONSTRAINT runs_rerun_is_research
    CHECK (rerun_of IS NULL OR mode = 'research');

ALTER TABLE runs DROP CONSTRAINT runs_workspace_id_strategy_id_trial_number_key;
CREATE UNIQUE INDEX runs_trial_number_unique
    ON runs (workspace_id, strategy_id, trial_number) WHERE rerun_of IS NULL;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    raise RuntimeError("Ledger kinds and run records are never dropped. Write a new migration.")
