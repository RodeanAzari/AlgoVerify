"""The ledger table enforces rules 1, 2 and 10 of CLAUDE.md at the database.

Why each test matters: the ledger is append-only for every role (rule 2), the app role
holds only SELECT and INSERT (docs/06), every row is scoped to a workspace (rule 10),
and concurrent writers must still produce one valid chain (docs/03).
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from pipeline.ledger.canonical import payload_hash
from pipeline.ledger.chain import EventKind, LedgerEntry, LedgerRecord, verify_chain
from pipeline.ledger.store import append_event, load_chain, set_workspace
from tests.integration.conftest import Databases

T0 = datetime(2026, 11, 22, 14, 30, 0, 123456, tzinfo=UTC)


def _entry(workspace_id: str, n: int, kind: EventKind = EventKind.TRIAL_STARTED) -> LedgerEntry:
    return LedgerEntry(
        workspace_id=workspace_id,
        kind=kind,
        created_at=T0 + timedelta(microseconds=n),
        payload_hash=payload_hash({"n": n}),
        strategy_id="strategy-1",
        trial_number=n + 1,
        seed=2**63 - 1,
    )


def _append(engine: Engine, entry: LedgerEntry) -> LedgerRecord:
    with engine.begin() as conn:
        set_workspace(conn, entry.workspace_id)
        return append_event(conn, entry)


def _load(engine: Engine, workspace_id: str) -> list[LedgerRecord]:
    with engine.begin() as conn:
        set_workspace(conn, workspace_id)
        return load_chain(conn, workspace_id)


@pytest.fixture
def workspace(dbs: Databases) -> str:
    """A workspace with three records, written by the app role."""
    workspace_id = f"ws-{uuid4()}"
    for n in range(3):
        _append(dbs.app, _entry(workspace_id, n))
    return workspace_id


def test_appended_records_reload_as_a_valid_chain(dbs: Databases) -> None:
    workspace_id = f"ws-{uuid4()}"
    written = [_append(dbs.app, _entry(workspace_id, n)) for n in range(3)]

    loaded = _load(dbs.app, workspace_id)

    assert loaded == written
    assert [r.seq for r in loaded] == [1, 2, 3]
    assert verify_chain(loaded).ok


@pytest.mark.parametrize("kind", list(EventKind))
def test_every_event_kind_is_accepted(dbs: Databases, kind: EventKind) -> None:
    workspace_id = f"ws-{uuid4()}"
    entry = _entry(workspace_id, 0, kind)
    if kind is EventKind.THRESHOLD_CHANGE:  # must name the version it publishes (0044)
        entry = entry.model_copy(update={"thresholds_version": "1"})
    if kind is EventKind.HOLDOUT_READ:  # must name its strategy, trial and code (0046)
        entry = entry.model_copy(update={"run_id": "r", "code_hash": "c" * 64})
    # A deployment (0051) and a reconciliation of one (0055) name it and its code.
    if kind in (EventKind.DEPLOYMENT_STARTED, EventKind.DEPLOYMENT_STOPPED,
                EventKind.RECONCILIATION_RUN):  # fmt: skip
        entry = entry.model_copy(update={"run_id": "d", "code_hash": "c" * 64})
    if kind is EventKind.ENGINE_CHANGE:  # must name the change (0054)
        entry = entry.model_copy(update={"engine_version": "e"})
    _append(dbs.app, entry)
    assert _load(dbs.app, workspace_id)[0].kind is kind


@pytest.mark.parametrize("missing", ["run_id", "code_hash"])
def test_a_reconciliation_must_name_its_deployment_and_code(dbs: Databases, missing: str) -> None:
    entry = _entry(f"ws-{uuid4()}", 0, EventKind.RECONCILIATION_RUN).model_copy(
        update={"run_id": "d", "code_hash": "c" * 64} | {missing: None}
    )
    with pytest.raises(DBAPIError, match="ledger_reconciliation_names_itself"):
        _append(dbs.app, entry)


@pytest.mark.parametrize(
    ("statement", "message"),
    [
        ("UPDATE ledger SET seed = 1", "permission denied"),
        ("DELETE FROM ledger", "permission denied"),
        ("TRUNCATE ledger", "permission denied"),
        ("DROP TABLE ledger", "must be owner"),
        ("ALTER TABLE ledger DISABLE ROW LEVEL SECURITY", "must be owner"),
    ],
)
def test_app_role_cannot_change_or_remove_records(
    dbs: Databases, workspace: str, statement: str, message: str
) -> None:
    with pytest.raises(DBAPIError, match=message), dbs.app.begin() as conn:
        set_workspace(conn, workspace)
        conn.execute(text(statement))
    assert len(_load(dbs.app, workspace)) == 3


@pytest.mark.parametrize("role", ["owner", "superuser"])
@pytest.mark.parametrize(
    "statement",
    ["UPDATE ledger SET seed = 1", "DELETE FROM ledger", "TRUNCATE ledger"],
)
def test_even_privileged_roles_cannot_change_records(
    dbs: Databases, workspace: str, role: str, statement: str
) -> None:
    engine = dbs.owner if role == "owner" else dbs.superuser
    with pytest.raises(DBAPIError, match="ledger is append-only"), engine.begin() as conn:
        set_workspace(conn, workspace)
        conn.execute(text(statement))
    assert verify_chain(_load(dbs.app, workspace)).ok


# The owner is included because RLS is FORCEd: without FORCE the table owner bypasses it.
@pytest.mark.parametrize("role", ["app", "owner"])
def test_other_workspace_sees_no_records(dbs: Databases, workspace: str, role: str) -> None:
    engine = dbs.app if role == "app" else dbs.owner
    with engine.begin() as conn:
        set_workspace(conn, f"ws-{uuid4()}")
        assert load_chain(conn, workspace) == []


@pytest.mark.parametrize("role", ["app", "owner"])
def test_unscoped_transaction_sees_no_records(dbs: Databases, workspace: str, role: str) -> None:
    engine = dbs.app if role == "app" else dbs.owner
    with engine.begin() as conn:
        assert load_chain(conn, workspace) == []


def test_cannot_append_to_another_workspace(dbs: Databases, workspace: str) -> None:
    with pytest.raises(DBAPIError, match="row-level security"), dbs.app.begin() as conn:
        set_workspace(conn, f"ws-{uuid4()}")
        append_event(conn, _entry(workspace, 99))
    assert len(_load(dbs.app, workspace)) == 3


def test_concurrent_appends_form_one_chain(dbs: Databases) -> None:
    workspace_id = f"ws-{uuid4()}"
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda n: _append(dbs.app, _entry(workspace_id, n)), range(80)))

    loaded = _load(dbs.app, workspace_id)
    assert len(loaded) == 80
    assert verify_chain(loaded).ok


def test_chain_check_detects_a_row_altered_behind_the_trigger(
    dbs: Databases, workspace: str
) -> None:
    # A superuser can switch the trigger off; the hash chain must still catch the edit.
    with dbs.superuser.begin() as conn:
        conn.execute(text("ALTER TABLE ledger DISABLE TRIGGER ledger_no_update_delete"))
        conn.execute(
            text("UPDATE ledger SET seed = 7 WHERE workspace_id = :w AND seq = 2"),
            {"w": workspace},
        )
        conn.execute(text("ALTER TABLE ledger ENABLE TRIGGER ledger_no_update_delete"))

    check = verify_chain(_load(dbs.app, workspace))
    assert not check.ok
    assert check.first_bad_seq == 2


def test_migration_refuses_to_drop_the_ledger(dbs: Databases) -> None:
    with pytest.raises(RuntimeError, match="never dropped"):
        command.downgrade(dbs.alembic, "base")
