"""Ledger kind ``robustness_run``: runs the pipeline makes to test a trial (decision 0017).

Gate 05's grid runs (and later gate 04's neighbour runs) are part of the trial that
ordered them, not trials. This widens the ``kind`` check; it rewrites no ledger row.

Revision ID: 0005
Revises: 0004
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE ledger DROP CONSTRAINT ledger_kind_check;
ALTER TABLE ledger ADD CONSTRAINT ledger_kind_check CHECK (kind IN (
    'trial_started', 'gate_result', 'run_finished', 'run_cancelled', 'holdout_read',
    'threshold_change', 'report_published', 'content_erased', 'reconciliation_run',
    'robustness_run'));
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    raise RuntimeError("Ledger kinds are never dropped. Write a new migration instead.")
