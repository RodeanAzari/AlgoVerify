"""One holdout read per strategy, and per code, in a workspace (decision 0046).

CLAUDE.md rule 6: holdout data is read once per strategy, and each read is a ledger
event. ``holdout_read`` must name the strategy, the gated trial and its code; a second
read by the same strategy, or by the same code under another strategy id, is refused by
the database whatever the code does, so two reads started at once can't both commit.

Revision ID: 0010
Revises: 0009
"""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE ledger ADD CONSTRAINT ledger_holdout_read_names_its_trial
    CHECK (kind <> 'holdout_read'
           OR (strategy_id IS NOT NULL AND run_id IS NOT NULL AND code_hash IS NOT NULL));
CREATE UNIQUE INDEX ledger_holdout_read_once_per_strategy
    ON ledger (workspace_id, strategy_id) WHERE kind = 'holdout_read';
CREATE UNIQUE INDEX ledger_holdout_read_once_per_code
    ON ledger (workspace_id, code_hash) WHERE kind = 'holdout_read';
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    raise RuntimeError("Ledger constraints are never dropped. Write a new migration instead.")
