"""Copies of each workspace's newest ledger hash, kept outside the database.

A hash chain alone cannot show that its newest records were rewritten consistently or
removed (decision 0001). An anchor is a copy of one workspace's head (``seq`` and
``hash``) written to an object-lock bucket in compliance mode, so nobody, the database
administrator included, can change or delete it during the retention period
(decision 0005).

Storage credentials can still add object versions, and a plain DELETE adds a delete
marker without removing anything. So ``AnchorStore.load`` reads every version under a
workspace's prefix, and ``check_anchors`` requires every one of them to match the chain.
A forged anchor causes a false alarm; it cannot hide a rewrite.

Each call works on one workspace (CLAUDE.md rule 10). Anchors hold hashes only.
"""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from botocore.exceptions import ClientError
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection

from pipeline.ledger.chain import LedgerRecord, Sha256Hex, UtcDatetime
from pipeline.ledger.store import load_head

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

_PREFIX = "ledger"
# Workspace ids become part of an object key, so they are limited to a safe alphabet.
_WORKSPACE_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


class AnchorStoreError(RuntimeError):
    """The bucket cannot hold trustworthy anchors, or holds something unreadable."""


class Anchor(BaseModel):
    """A copy of one workspace's head at one moment."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    workspace_id: str = Field(pattern=_WORKSPACE_ID.pattern)
    seq: int = Field(ge=1)
    hash: Sha256Hex
    anchored_at: UtcDatetime


def anchor_prefix(workspace_id: str) -> str:
    if not _WORKSPACE_ID.fullmatch(workspace_id):
        raise ValueError("workspace_id is not usable in an object key")
    return f"{_PREFIX}/{workspace_id}/"


def anchor_key(workspace_id: str, seq: int) -> str:
    if seq < 1:
        raise ValueError("seq must be at least 1")
    return f"{anchor_prefix(workspace_id)}{seq:020d}.json"


@dataclass(frozen=True)
class AnchorCheck:
    """Outcome of comparing a chain with its anchors.

    ``latest_anchored_seq`` is the highest anchored ``seq``; records after it are not yet
    covered by any anchor.
    """

    ok: bool
    anchors_checked: int
    latest_anchored_seq: int | None
    first_bad_seq: int | None = None
    reason: str | None = None


def check_anchors(
    workspace_id: str, records: Sequence[LedgerRecord], anchors: Sequence[Anchor]
) -> AnchorCheck:
    """Check that every anchor matches the chain.

    ``records`` is the workspace's full chain in ``seq`` order, already checked with
    ``verify_chain``. Fails on an anchor from another workspace, an anchored record that
    no longer exists (the chain was shortened), or an anchored hash that differs from the
    record's hash (the record was rewritten, or the anchor was forged).
    """
    ordered = sorted(anchors, key=lambda a: a.seq)
    latest = ordered[-1].seq if ordered else None
    for index, anchor in enumerate(ordered):
        if anchor.workspace_id != workspace_id:
            return AnchorCheck(False, index, latest, anchor.seq, "anchor from another workspace")
        if anchor.seq > len(records):
            return AnchorCheck(False, index, latest, anchor.seq, "anchored record is missing")
        if records[anchor.seq - 1].hash != anchor.hash:
            return AnchorCheck(False, index, latest, anchor.seq, "hash differs from anchor")
    return AnchorCheck(True, len(ordered), latest)


class AnchorStore:
    """Anchors in one S3-compatible bucket with object lock in compliance mode."""

    def __init__(self, client: "S3Client", bucket: str) -> None:
        self._client = client
        self._bucket = bucket
        self._require_compliance_lock()

    def _require_compliance_lock(self) -> None:
        # An anchor in an unlocked bucket would give false assurance, so refuse to start.
        try:
            config = self._client.get_object_lock_configuration(Bucket=self._bucket)
        except ClientError as exc:
            raise AnchorStoreError(f"bucket {self._bucket!r} has no object lock") from exc
        lock = config.get("ObjectLockConfiguration", {})
        mode = lock.get("Rule", {}).get("DefaultRetention", {}).get("Mode")
        if lock.get("ObjectLockEnabled") != "Enabled" or mode != "COMPLIANCE":
            raise AnchorStoreError(
                f"bucket {self._bucket!r} needs default retention in COMPLIANCE mode"
            )

    def put(self, anchor: Anchor) -> bool:
        """Write ``anchor`` unless its key already exists. Returns True if written."""
        try:
            self._client.put_object(
                Bucket=self._bucket,
                Key=anchor_key(anchor.workspace_id, anchor.seq),
                Body=anchor.model_dump_json().encode(),
                ContentType="application/json",
                IfNoneMatch="*",
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "PreconditionFailed":
                return False
            raise
        return True

    def load(self, workspace_id: str) -> list[Anchor]:
        """Every version of every anchor object for one workspace.

        Delete markers are ignored: they hide nothing, because locked versions remain.
        """
        anchors: list[Anchor] = []
        paginator = self._client.get_paginator("list_object_versions")
        pages = paginator.paginate(Bucket=self._bucket, Prefix=anchor_prefix(workspace_id))
        for page in pages:
            for version in page.get("Versions", []):
                body = self._client.get_object(
                    Bucket=self._bucket, Key=version["Key"], VersionId=version["VersionId"]
                )["Body"].read()
                try:
                    anchors.append(Anchor.model_validate_json(body))
                except ValueError as exc:
                    raise AnchorStoreError(
                        f"unreadable anchor at {version['Key']} version {version['VersionId']}"
                    ) from exc
        return anchors


def anchor_head(
    conn: Connection, store: AnchorStore, workspace_id: str, clock: Callable[[], datetime]
) -> Anchor | None:
    """Anchor the workspace's newest record. Returns the anchor, or None if nothing new.

    The caller scopes ``conn`` to the workspace with ``set_workspace``. Nothing is
    written when the chain is empty or the head is already anchored.
    """
    head = load_head(conn, workspace_id)
    if head is None:
        return None
    anchor = Anchor(workspace_id=workspace_id, seq=head.seq, hash=head.hash, anchored_at=clock())
    return anchor if store.put(anchor) else None
