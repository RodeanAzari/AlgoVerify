"""The ledger in Postgres: append a record, load a chain.

The table is created by migration 0001 (decision 0003). The app role has SELECT and
INSERT only, and row-level security limits it to the workspace set with
``set_workspace``. Functions here never set the workspace themselves: the caller scopes
the transaction, so a mismatched entry is refused by the database instead of silently
re-scoped.

A record exists only once its transaction commits. "Recorded before it runs" means the
caller commits the ``trial_started`` record before starting the run.
"""

from datetime import UTC
from typing import Any  # row values are typed by the LedgerRecord validation below

from sqlalchemy import Connection, RowMapping, text

from pipeline.ledger.chain import EventKind, LedgerEntry, LedgerRecord, append

# First key of the two-key advisory lock, so ledger locks cannot collide with others.
_LEDGER_LOCK_CLASS = 0x4C454447  # "LEDG"

_COLUMNS = (
    "workspace_id",
    "seq",
    "kind",
    "created_at",
    "payload_hash",
    "strategy_id",
    "trial_number",
    "run_id",
    "spec_hash",
    "code_hash",
    "data_snapshot_id",
    "thresholds_version",
    "engine_version",
    "seed",
    "prev_hash",
    "hash",
)
_SELECT = f"SELECT {', '.join(_COLUMNS)} FROM ledger WHERE workspace_id = :w"  # noqa: S608 (fixed column list)
_INSERT = (
    f"INSERT INTO ledger ({', '.join(_COLUMNS)}) "  # noqa: S608 (fixed column list)
    f"VALUES ({', '.join(':' + c for c in _COLUMNS)})"
)


def set_workspace(conn: Connection, workspace_id: str) -> None:
    """Scope the current transaction to one workspace for row-level security."""
    if not workspace_id:
        raise ValueError("workspace_id must be non-empty")
    conn.execute(text("SELECT set_config('app.workspace_id', :w, true)"), {"w": workspace_id})


def _to_record(row: RowMapping) -> LedgerRecord:
    fields: dict[str, Any] = dict(row)
    fields["kind"] = EventKind(fields["kind"])
    fields["created_at"] = fields["created_at"].astimezone(UTC)
    return LedgerRecord(**fields)


def _lock(conn: Connection, workspace_id: str) -> None:
    """Serialise ledger writers of one workspace until the transaction ends (re-entrant)."""
    conn.execute(
        text("SELECT pg_advisory_xact_lock(:c, hashtext(:w))"),
        {"c": _LEDGER_LOCK_CLASS, "w": workspace_id},
    )


def next_trial_number(conn: Connection, workspace_id: str, strategy_id: str) -> int:
    """The number the strategy's next trial gets: the trials it has, plus one.

    Its trials are its ``trial_started`` records and its research runs: distinct trial
    numbers among its ``exploration_run`` records, since a research rerun keeps the
    number of the run it repeats (decision 0036).

    Takes the workspace's ledger lock, held until the transaction ends, so two runs
    started at once cannot get the same number. Append the opening record in the same
    transaction.
    """
    _lock(conn, workspace_id)
    count = conn.execute(
        text(
            "SELECT count(*) FILTER (WHERE kind = 'trial_started')"
            " + count(DISTINCT trial_number) FILTER (WHERE kind = 'exploration_run')"
            " FROM ledger WHERE workspace_id = :w AND strategy_id = :s"
        ),
        {"w": workspace_id, "s": strategy_id},
    ).scalar_one()
    return int(count) + 1


def append_event(conn: Connection, entry: LedgerEntry) -> LedgerRecord:
    """Append ``entry`` to its workspace's chain inside the caller's transaction.

    Appends to one workspace are serialised by a transaction-level advisory lock, so
    concurrent writers get consecutive ``seq`` values instead of a conflict. The
    primary key on (workspace_id, seq) still refuses a duplicate if the lock is bypassed.
    """
    _lock(conn, entry.workspace_id)
    record = append(load_head(conn, entry.workspace_id), entry)
    values = record.model_dump()
    values["kind"] = record.kind.value
    conn.execute(text(_INSERT), values)
    return record


def load_head(conn: Connection, workspace_id: str) -> LedgerRecord | None:
    """The newest record of one workspace, or None if its chain is empty."""
    row = (
        conn.execute(text(_SELECT + " ORDER BY seq DESC LIMIT 1"), {"w": workspace_id})
        .mappings()
        .first()
    )
    return None if row is None else _to_record(row)


def load_chain(conn: Connection, workspace_id: str) -> list[LedgerRecord]:
    """Every record of one workspace in ``seq`` order, ready for ``verify_chain``."""
    rows = conn.execute(text(_SELECT + " ORDER BY seq"), {"w": workspace_id}).mappings()
    return [_to_record(row) for row in rows]
