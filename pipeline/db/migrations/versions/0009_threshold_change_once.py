"""A thresholds version is published at most once per workspace (decision 0044).

``threshold_change`` names the version it publishes in ``thresholds_version``; a second
event for the same version in the same workspace is refused by the database, so no code
path can publish a version twice with different content.

Revision ID: 0009
Revises: 0008
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE ledger ADD CONSTRAINT ledger_threshold_change_names_version
    CHECK (kind <> 'threshold_change' OR thresholds_version IS NOT NULL);
CREATE UNIQUE INDEX ledger_threshold_change_once
    ON ledger (workspace_id, thresholds_version) WHERE kind = 'threshold_change';
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    raise RuntimeError("Ledger constraints are never dropped. Write a new migration instead.")
