"""Publishing a thresholds version is a ledger event (CLAUDE.md rule 3, decision 0044).

Why each test matters: a pass mark only means something if the marks a run was judged
by are fixed and on the record. So publishing writes ``threshold_change`` committing to
the version's whole content; a draft can't be published (its results are labelled
draft); a version is published once per workspace, enforced by the database so no code
path can publish different content under the same number; and a run using a published
version is refused, before anything is recorded, if this workspace never published it
or the file changed since. Another workspace's publication doesn't count (rule 10).
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from pipeline.gates.publishing import publish_thresholds, require_published, thresholds_payload
from pipeline.gates.thresholds import GateThreshold, Thresholds, load_thresholds
from pipeline.ledger.canonical import payload_hash
from pipeline.ledger.chain import EventKind, LedgerEntry, verify_chain
from pipeline.ledger.store import append_event, load_chain, set_workspace
from tests.integration.conftest import Databases

T = datetime(2026, 12, 8, 12, tzinfo=UTC)
DRAFT = load_thresholds(2)
PUBLISHED = Thresholds(
    version=99, published=True, published_at=date(2026, 12, 8), note="test only",
    gates=DRAFT.gates,
)  # fmt: skip


@pytest.fixture
def ws() -> str:
    return f"ws-{uuid4()}"


def changed_mark(t: Thresholds) -> Thresholds:
    gates = dict(t.gates)
    g = gates["06"]
    mark = str(Decimal(g.mark or "0") - Decimal("0.01"))
    gates["06"] = GateThreshold(statistic=g.statistic, op=g.op, mark=mark)
    return t.model_copy(update={"gates": gates})


def _require(dbs: Databases, ws: str, t: Thresholds) -> None:
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        require_published(conn, ws, t)


def _kinds(dbs: Databases, ws: str) -> list[EventKind]:
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        return [r.kind for r in load_chain(conn, ws)]


def test_publishing_writes_one_event_committing_to_the_content(dbs: Databases, ws: str) -> None:
    record = publish_thresholds(dbs.app, ws, PUBLISHED, lambda: T)
    assert record.kind is EventKind.THRESHOLD_CHANGE
    assert record.thresholds_version == "99"
    assert record.payload_hash == payload_hash(thresholds_payload(PUBLISHED))
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        assert verify_chain(load_chain(conn, ws)).ok
    _require(dbs, ws, PUBLISHED)


def test_the_payload_changes_with_any_mark() -> None:
    assert payload_hash(thresholds_payload(changed_mark(PUBLISHED))) != payload_hash(
        thresholds_payload(PUBLISHED)
    )


def test_a_draft_cannot_be_published(dbs: Databases, ws: str) -> None:
    with pytest.raises(ValueError, match="draft"):
        publish_thresholds(dbs.app, ws, DRAFT, lambda: T)
    assert _kinds(dbs, ws) == []


def test_a_version_is_published_once_per_workspace(dbs: Databases, ws: str) -> None:
    publish_thresholds(dbs.app, ws, PUBLISHED, lambda: T)
    with pytest.raises(ValueError, match="already published"):
        publish_thresholds(dbs.app, ws, changed_mark(PUBLISHED), lambda: T)
    # The database refuses it too, whatever the code does.
    with pytest.raises(IntegrityError, match="ledger_threshold_change_once"):
        with dbs.app.begin() as conn:
            set_workspace(conn, ws)
            append_event(conn, LedgerEntry(
                workspace_id=ws, kind=EventKind.THRESHOLD_CHANGE, created_at=T,
                payload_hash=payload_hash({"other": 1}), thresholds_version="99",
            ))  # fmt: skip
    assert _kinds(dbs, ws) == [EventKind.THRESHOLD_CHANGE]
    # Another workspace publishes the same version independently.
    publish_thresholds(dbs.app, f"ws-{uuid4()}", PUBLISHED, lambda: T)


def test_the_database_refuses_a_threshold_change_naming_no_version(dbs: Databases, ws: str) -> None:
    with pytest.raises(IntegrityError, match="ledger_threshold_change_names_version"):
        with dbs.app.begin() as conn:
            set_workspace(conn, ws)
            conn.execute(text(
                "INSERT INTO ledger (workspace_id, seq, kind, created_at, payload_hash,"
                " prev_hash, hash) VALUES (:w, 1, 'threshold_change', :t, :h, :h, :h)"
            ), {"w": ws, "t": T, "h": "0" * 64})  # fmt: skip


def test_a_run_needs_its_published_version_in_its_own_ledger_unchanged(
    dbs: Databases, ws: str
) -> None:
    _require(dbs, ws, DRAFT)  # a draft needs nothing
    with pytest.raises(ValueError, match="no threshold_change"):
        _require(dbs, ws, PUBLISHED)
    publish_thresholds(dbs.app, f"ws-{uuid4()}", PUBLISHED, lambda: T)
    with pytest.raises(ValueError, match="no threshold_change"):
        _require(dbs, ws, PUBLISHED)  # another workspace's event does not count
    publish_thresholds(dbs.app, ws, PUBLISHED, lambda: T)
    _require(dbs, ws, PUBLISHED)
    with pytest.raises(ValueError, match="changed after it was published"):
        _require(dbs, ws, changed_mark(PUBLISHED))
