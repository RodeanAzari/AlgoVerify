"""Anchors in a real object-lock bucket catch what the chain cannot (decisions 0001, 0005).

Why each test matters: an administrator who can rewrite or remove the newest ledger
records with the triggers off produces a chain that still verifies; the anchors must
catch it. Locked anchors cannot be deleted, a delete marker must not hide them, and a
version added later must not replace them. An unlocked bucket must be refused, because
it would give false assurance. Workspaces must not see each other's anchors (rule 10).
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from botocore.exceptions import ClientError
from sqlalchemy import Engine, text

from pipeline.ledger.anchor import (
    Anchor,
    AnchorStore,
    AnchorStoreError,
    anchor_head,
    anchor_key,
    check_anchors,
)
from pipeline.ledger.canonical import payload_hash
from pipeline.ledger.chain import EventKind, LedgerEntry, LedgerRecord, append, verify_chain
from pipeline.ledger.store import append_event, load_chain, set_workspace
from tests.integration.conftest import Databases, Storage, new_bucket

T0 = datetime(2026, 11, 26, 9, 0, tzinfo=UTC)


def _clock() -> datetime:
    return T0


def _append(engine: Engine, workspace_id: str, n: int) -> LedgerRecord:
    entry = LedgerEntry(
        workspace_id=workspace_id,
        kind=EventKind.TRIAL_STARTED,
        created_at=T0 + timedelta(seconds=n),
        payload_hash=payload_hash({"n": n}),
        seed=n,
    )
    with engine.begin() as conn:
        set_workspace(conn, workspace_id)
        return append_event(conn, entry)


def _anchor(engine: Engine, store: AnchorStore, workspace_id: str) -> Anchor | None:
    with engine.begin() as conn:
        set_workspace(conn, workspace_id)
        return anchor_head(conn, store, workspace_id, _clock)


def _check(engine: Engine, store: AnchorStore, workspace_id: str) -> tuple[bool, str | None]:
    with engine.begin() as conn:
        set_workspace(conn, workspace_id)
        chain = load_chain(conn, workspace_id)
    assert verify_chain(chain).ok
    check = check_anchors(workspace_id, chain, store.load(workspace_id))
    return check.ok, check.reason


@pytest.fixture
def store(storage: Storage) -> AnchorStore:
    return AnchorStore(storage.client, storage.bucket)


def _new_workspace() -> str:
    return f"ws-{uuid4().hex}"


def test_head_is_anchored_once_and_again_after_new_records(
    dbs: Databases, store: AnchorStore
) -> None:
    ws = _new_workspace()
    assert _anchor(dbs.app, store, ws) is None  # empty chain: nothing to anchor

    for n in range(2):
        _append(dbs.app, ws, n)
    first = _anchor(dbs.app, store, ws)
    assert first is not None
    assert first.seq == 2
    assert _anchor(dbs.app, store, ws) is None  # head unchanged: no new object

    _append(dbs.app, ws, 2)
    second = _anchor(dbs.app, store, ws)
    assert second is not None
    assert second.seq == 3

    assert sorted(a.seq for a in store.load(ws)) == [2, 3]
    assert _check(dbs.app, store, ws) == (True, None)


def test_consistent_rewrite_of_newest_record_is_caught(dbs: Databases, store: AnchorStore) -> None:
    ws = _new_workspace()
    records = [_append(dbs.app, ws, n) for n in range(3)]
    assert _anchor(dbs.app, store, ws) is not None

    # A superuser rewrites record 3 and recomputes its hash: the chain still verifies.
    fields = records[2].model_dump(exclude={"seq", "prev_hash", "hash"})
    forged = append(records[1], LedgerEntry(**{**fields, "seed": 999}))
    with dbs.superuser.begin() as conn:
        conn.execute(text("ALTER TABLE ledger DISABLE TRIGGER ledger_no_update_delete"))
        conn.execute(
            text("UPDATE ledger SET seed = :s, hash = :h WHERE workspace_id = :w AND seq = 3"),
            {"s": 999, "h": forged.hash, "w": ws},
        )
        conn.execute(text("ALTER TABLE ledger ENABLE TRIGGER ledger_no_update_delete"))

    assert _check(dbs.app, store, ws) == (False, "hash differs from anchor")


def test_removed_newest_record_is_caught(dbs: Databases, store: AnchorStore) -> None:
    ws = _new_workspace()
    for n in range(3):
        _append(dbs.app, ws, n)
    assert _anchor(dbs.app, store, ws) is not None

    with dbs.superuser.begin() as conn:
        conn.execute(text("ALTER TABLE ledger DISABLE TRIGGER ledger_no_update_delete"))
        conn.execute(text("DELETE FROM ledger WHERE workspace_id = :w AND seq = 3"), {"w": ws})
        conn.execute(text("ALTER TABLE ledger ENABLE TRIGGER ledger_no_update_delete"))

    assert _check(dbs.app, store, ws) == (False, "anchored record is missing")


def test_locked_anchor_cannot_be_deleted_or_hidden(
    dbs: Databases, storage: Storage, store: AnchorStore
) -> None:
    ws = _new_workspace()
    _append(dbs.app, ws, 0)
    assert _anchor(dbs.app, store, ws) is not None
    key = anchor_key(ws, 1)
    versions = storage.client.list_object_versions(Bucket=storage.bucket, Prefix=key)["Versions"]

    with pytest.raises(ClientError):
        storage.client.delete_object(
            Bucket=storage.bucket, Key=key, VersionId=versions[0]["VersionId"]
        )
    storage.client.delete_object(Bucket=storage.bucket, Key=key)  # only adds a delete marker

    assert [a.seq for a in store.load(ws)] == [1]


def test_a_version_added_later_cannot_replace_an_anchor(
    dbs: Databases, storage: Storage, store: AnchorStore
) -> None:
    ws = _new_workspace()
    _append(dbs.app, ws, 0)
    assert _anchor(dbs.app, store, ws) is not None

    fake = Anchor(workspace_id=ws, seq=1, hash="f" * 64, anchored_at=T0)
    storage.client.put_object(
        Bucket=storage.bucket, Key=anchor_key(ws, 1), Body=fake.model_dump_json().encode()
    )

    assert len(store.load(ws)) == 2
    assert _check(dbs.app, store, ws) == (False, "hash differs from anchor")


def test_unreadable_anchor_object_is_an_error(
    dbs: Databases, storage: Storage, store: AnchorStore
) -> None:
    ws = _new_workspace()
    storage.client.put_object(Bucket=storage.bucket, Key=anchor_key(ws, 1), Body=b"not json")
    with pytest.raises(AnchorStoreError, match="unreadable anchor"):
        store.load(ws)


def test_workspaces_do_not_see_each_others_anchors(dbs: Databases, store: AnchorStore) -> None:
    # "ws-x" is a string prefix of "ws-x0"; the key layout must still keep them apart.
    ws = _new_workspace()
    longer = ws + "0"
    _append(dbs.app, ws, 0)
    _append(dbs.app, longer, 0)
    assert _anchor(dbs.app, store, ws) is not None
    assert _anchor(dbs.app, store, longer) is not None

    assert [a.workspace_id for a in store.load(ws)] == [ws]
    assert [a.workspace_id for a in store.load(longer)] == [longer]


@pytest.mark.parametrize("lock_mode", [None, "GOVERNANCE"])
def test_store_refuses_a_bucket_without_compliance_lock(
    storage: Storage, lock_mode: str | None
) -> None:
    bucket = new_bucket(storage.client, lock_mode=lock_mode)
    with pytest.raises(AnchorStoreError, match=r"lock|COMPLIANCE"):
        AnchorStore(storage.client, bucket)
