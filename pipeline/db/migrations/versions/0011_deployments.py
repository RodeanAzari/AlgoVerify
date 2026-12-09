"""Paper and live deployments in the ledger (docs/12-owner-first.md; decision 0051).

- Ledger kinds ``deployment_started`` (written before a deployment runs, as a trial's
  opening record is), ``deployment_stopped`` (how it ended: finished, risk breach, kill
  switch or error), ``kill_switch`` (the owner's command, once per use) and
  ``live_override`` (the owner sending a strategy live without the gates or the paper
  period, docs/12). This widens the ``kind`` check; it rewrites no ledger row.
- A deployment's records name it in ``run_id``, with its strategy and code. It starts
  once and stops once, enforced here whatever the code does.
- ``live_events``: each such record's payload in readable form, keyed by the record's
  place in the chain, so it can be shown and checked against the chain's hash. Insert
  and select only. No foreign key to ``ledger``: one would change how the ledger's own
  TRUNCATE guard fails; the row is written in the record's transaction instead.
  Payloads hold hashes, limits and reasons, never strategy content.

Code in ``live/`` writes these; nothing in ``pipeline/`` or ``api/`` imports ``live/``.

Revision ID: 0011
Revises: 0010
"""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE ledger DROP CONSTRAINT ledger_kind_check;
ALTER TABLE ledger ADD CONSTRAINT ledger_kind_check CHECK (kind IN (
    'trial_started', 'gate_result', 'run_finished', 'run_cancelled', 'holdout_read',
    'threshold_change', 'report_published', 'content_erased', 'reconciliation_run',
    'robustness_run', 'exploration_run', 'sweep_started', 'sweep_choice',
    'deployment_started', 'deployment_stopped', 'kill_switch', 'live_override'));

ALTER TABLE ledger ADD CONSTRAINT ledger_deployment_names_itself
    CHECK (kind NOT IN ('deployment_started', 'deployment_stopped')
           OR (strategy_id IS NOT NULL AND run_id IS NOT NULL AND code_hash IS NOT NULL));
CREATE UNIQUE INDEX ledger_deployment_starts_once
    ON ledger (workspace_id, run_id) WHERE kind = 'deployment_started';
CREATE UNIQUE INDEX ledger_deployment_stops_once
    ON ledger (workspace_id, run_id) WHERE kind = 'deployment_stopped';

CREATE TABLE live_events (
    workspace_id text   NOT NULL,
    seq          bigint NOT NULL,
    kind         text   NOT NULL CHECK (kind IN (
        'deployment_started', 'deployment_stopped', 'kill_switch', 'live_override')),
    payload      jsonb  NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    PRIMARY KEY (workspace_id, seq)
);

ALTER TABLE live_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE live_events FORCE ROW LEVEL SECURITY;
CREATE POLICY live_events_workspace ON live_events
    USING (workspace_id = current_setting('app.workspace_id', true))
    WITH CHECK (workspace_id = current_setting('app.workspace_id', true));
GRANT SELECT, INSERT ON live_events TO algoverify_app;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    raise RuntimeError("Ledger kinds and deployment records are never dropped. Write a new one.")
