"""A change to how the engine simulates is a ledger event (decision 0054).

- Ledger kind ``engine_change``: written once, by the owner's command, when a rule the
  engine simulates by changes (the first: futures market orders fill at the next bar's
  open, not the signal bar's close). Trials before it in a workspace's chain ran on the
  old rule. This widens the ``kind`` check; it rewrites no ledger row.
- It names the change in ``engine_version``, and a change is recorded at most once per
  workspace, enforced here whatever the code does.

Revision ID: 0012
Revises: 0011
"""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE ledger DROP CONSTRAINT ledger_kind_check;
ALTER TABLE ledger ADD CONSTRAINT ledger_kind_check CHECK (kind IN (
    'trial_started', 'gate_result', 'run_finished', 'run_cancelled', 'holdout_read',
    'threshold_change', 'report_published', 'content_erased', 'reconciliation_run',
    'robustness_run', 'exploration_run', 'sweep_started', 'sweep_choice',
    'deployment_started', 'deployment_stopped', 'kill_switch', 'live_override',
    'engine_change'));

ALTER TABLE ledger ADD CONSTRAINT ledger_engine_change_names_itself
    CHECK (kind <> 'engine_change' OR engine_version IS NOT NULL);
CREATE UNIQUE INDEX ledger_engine_change_once
    ON ledger (workspace_id, engine_version) WHERE kind = 'engine_change';
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    raise RuntimeError("Ledger constraints are never dropped. Write a new migration instead.")
