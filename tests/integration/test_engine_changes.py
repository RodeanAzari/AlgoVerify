"""A change to how the engine simulates is a ledger event (decision 0054).

Why each test matters: results from before and after a rule change (such as how a
market order fills) are not comparable, so the chain must show where the change came:
one ``engine_change`` naming it and committing to its description, written once per
workspace and enforced by the database, so no code path can record it twice or
unnamed. Another workspace's record is its own (rule 10).
"""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from pipeline.engine_changes import CHANGES, record_engine_change
from pipeline.ledger.canonical import payload_hash
from pipeline.ledger.chain import EventKind, LedgerEntry, verify_chain
from pipeline.ledger.store import append_event, load_chain, set_workspace
from tests.integration.conftest import Databases

T = datetime(2026, 12, 9, 12, tzinfo=UTC)
FILLS = "futures-fills-2"


@pytest.fixture
def ws() -> str:
    return f"ws-{uuid4()}"


def test_the_change_is_one_event_naming_and_committing_to_it(dbs: Databases, ws: str) -> None:
    record = record_engine_change(dbs.app, ws, FILLS, lambda: T)
    assert record.kind is EventKind.ENGINE_CHANGE and record.engine_version == FILLS
    assert record.payload_hash == payload_hash({"change": FILLS, **CHANGES[FILLS]})
    assert "next one-minute bar" in str(CHANGES[FILLS]["rule"])
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        chain = load_chain(conn, ws)
    assert [r.kind for r in chain] == [EventKind.ENGINE_CHANGE] and verify_chain(chain).ok


def test_a_change_is_recorded_once_per_workspace(dbs: Databases, ws: str) -> None:
    record_engine_change(dbs.app, ws, FILLS, lambda: T)
    with pytest.raises(IntegrityError, match="ledger_engine_change_once"):
        record_engine_change(dbs.app, ws, FILLS, lambda: T)
    record_engine_change(dbs.app, f"ws-{uuid4()}", FILLS, lambda: T)  # another workspace


def test_an_unknown_or_unnamed_change_is_refused(dbs: Databases, ws: str) -> None:
    with pytest.raises(ValueError, match="no engine change named"):
        record_engine_change(dbs.app, ws, "futures-fills-3", lambda: T)
    unnamed = LedgerEntry(workspace_id=ws, kind=EventKind.ENGINE_CHANGE, created_at=T,
                          payload_hash="0" * 64)  # fmt: skip
    with pytest.raises(IntegrityError, match="ledger_engine_change_names_itself"):
        with dbs.app.begin() as conn:
            set_workspace(conn, ws)
            append_event(conn, unnamed)
