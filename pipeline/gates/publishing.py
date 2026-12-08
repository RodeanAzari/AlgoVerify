"""Publishing a thresholds version: the ``threshold_change`` ledger event (decision 0044).

CLAUDE.md rule 3: a threshold change is itself a ledger event. A version becomes
published in two steps. The owner marks its file published, with a date, in a commit;
then ``publish_thresholds`` writes ``threshold_change`` to a workspace's ledger. The
event's payload hash commits to the version's whole content, so the file can't change
afterwards without every later run refusing it.

A run that uses a published version checks, in the transaction that records it, that the
workspace's ledger holds that version's ``threshold_change`` and that its content still
hashes the same (``require_published``). A draft needs no event: its runs record
``<n>-draft``, so a draft result can never be mistaken for a real one. A version is
published at most once per workspace; the database refuses a second event (migration
0009).
"""

from collections.abc import Callable
from datetime import datetime

from sqlalchemy import Connection, Engine, text

from pipeline.gates.thresholds import Thresholds
from pipeline.ledger.canonical import JSONValue, payload_hash
from pipeline.ledger.chain import EventKind, LedgerEntry, LedgerRecord
from pipeline.ledger.store import append_event, set_workspace


def thresholds_payload(thresholds: Thresholds) -> dict[str, JSONValue]:
    """What a ``threshold_change`` event commits to: the version's whole content."""
    content: dict[str, JSONValue] = thresholds.model_dump(mode="json")
    return {"version": thresholds.version, "thresholds": content}


def _published_hashes(conn: Connection, workspace_id: str, label: str) -> list[str]:
    rows = conn.execute(
        text(
            "SELECT payload_hash FROM ledger WHERE workspace_id = :w"
            " AND kind = 'threshold_change' AND thresholds_version = :v"
        ),
        {"w": workspace_id, "v": label},
    )
    return [str(r) for r in rows.scalars()]


def publish_thresholds(
    db: Engine, workspace_id: str, thresholds: Thresholds, clock: Callable[[], datetime]
) -> LedgerRecord:
    """Write ``threshold_change`` for a version marked published in its file.

    Refuses a draft, and a version this workspace has already published."""
    if not thresholds.published:
        raise ValueError(
            f"thresholds version {thresholds.version} is a draft: mark its file published first"
        )
    with db.begin() as conn:
        set_workspace(conn, workspace_id)
        if _published_hashes(conn, workspace_id, thresholds.label):
            raise ValueError(f"thresholds version {thresholds.version} is already published")
        return append_event(conn, LedgerEntry(
            workspace_id=workspace_id, kind=EventKind.THRESHOLD_CHANGE, created_at=clock(),
            payload_hash=payload_hash(thresholds_payload(thresholds)),
            thresholds_version=thresholds.label,
        ))  # fmt: skip


def require_published(conn: Connection, workspace_id: str, thresholds: Thresholds) -> None:
    """Refuse a published version this workspace's ledger hasn't published, or whose
    content changed since. A draft passes. Call inside the transaction that records."""
    if not thresholds.published:
        return
    hashes = _published_hashes(conn, workspace_id, thresholds.label)
    if not hashes:
        raise ValueError(
            f"thresholds version {thresholds.version} has no threshold_change in this"
            " ledger: publish it first"
        )
    if hashes != [payload_hash(thresholds_payload(thresholds))]:
        raise ValueError(f"thresholds version {thresholds.version} changed after it was published")
