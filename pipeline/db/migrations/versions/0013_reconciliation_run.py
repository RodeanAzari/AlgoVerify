"""Reconciliation runs kept readable beside the deployments they check (decision 0055).

- ``reconciliation_run`` (a ledger kind since 0001) is written by ``live/reconcile.py``
  before LEAN reruns a deployment over its recorded bars. Its payload goes in
  ``live_events`` like a deployment's, so this widens that table's ``kind`` check.
- It names the deployment it checks in ``run_id``, with the strategy and the code
  hash, enforced here whatever the code does. A deployment can be reconciled more than
  once; each rerun is its own record.

Revision ID: 0013
Revises: 0012
"""

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE live_events DROP CONSTRAINT live_events_kind_check;
ALTER TABLE live_events ADD CONSTRAINT live_events_kind_check CHECK (kind IN (
    'deployment_started', 'deployment_stopped', 'kill_switch', 'live_override',
    'reconciliation_run'));

ALTER TABLE ledger ADD CONSTRAINT ledger_reconciliation_names_itself
    CHECK (kind <> 'reconciliation_run'
           OR (strategy_id IS NOT NULL AND run_id IS NOT NULL AND code_hash IS NOT NULL));
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    raise RuntimeError("Ledger constraints are never dropped. Write a new migration instead.")
