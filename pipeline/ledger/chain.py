"""The ledger's hash chain: building records and checking a chain.

Each workspace has its own chain (docs/03-validation-pipeline.md, decision 0001).

    hash = SHA-256( prev_hash as ASCII hex  ||  canonical JSON of the record body )

The record body is every field except ``prev_hash`` and ``hash``. ``created_at``
is written as ``YYYY-MM-DDTHH:MM:SS.ffffffZ``. The first record of a workspace
has ``prev_hash`` equal to ``GENESIS_HASH``.

The chain holds hashes and metadata only, never strategy content, so content
can be erased later without breaking it.

This module is pure: no I/O, no clock. The caller supplies ``created_at``.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from pipeline.ledger.canonical import JSONValue, canonical_json, sha256_hex

GENESIS_HASH = "0" * 64

Sha256Hex = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


def _require_utc(value: datetime) -> datetime:
    if value.utcoffset() != timedelta(0):
        raise ValueError("created_at must be timezone-aware UTC")
    return value


UtcDatetime = Annotated[datetime, AfterValidator(_require_utc)]


class EventKind(StrEnum):
    TRIAL_STARTED = "trial_started"
    GATE_RESULT = "gate_result"
    RUN_FINISHED = "run_finished"
    RUN_CANCELLED = "run_cancelled"
    HOLDOUT_READ = "holdout_read"
    THRESHOLD_CHANGE = "threshold_change"
    REPORT_PUBLISHED = "report_published"
    CONTENT_ERASED = "content_erased"
    RECONCILIATION_RUN = "reconciliation_run"
    ROBUSTNESS_RUN = "robustness_run"
    EXPLORATION_RUN = "exploration_run"
    SWEEP_STARTED = "sweep_started"
    SWEEP_CHOICE = "sweep_choice"
    DEPLOYMENT_STARTED = "deployment_started"
    DEPLOYMENT_STOPPED = "deployment_stopped"
    KILL_SWITCH = "kill_switch"
    LIVE_OVERRIDE = "live_override"
    ENGINE_CHANGE = "engine_change"


class LedgerEntry(BaseModel):
    """An event to append. Sequence number and hashes are assigned by ``append``."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    workspace_id: str = Field(min_length=1)
    kind: EventKind
    created_at: UtcDatetime
    payload_hash: Sha256Hex
    strategy_id: str | None = None
    trial_number: int | None = Field(default=None, ge=1)
    run_id: str | None = None
    spec_hash: Sha256Hex | None = None
    code_hash: Sha256Hex | None = None
    data_snapshot_id: str | None = None
    thresholds_version: str | None = None
    engine_version: str | None = None
    seed: int | None = Field(default=None, ge=0)


class LedgerRecord(LedgerEntry):
    """A record as stored: an entry plus its place in the chain."""

    seq: int = Field(ge=1)
    prev_hash: Sha256Hex
    hash: Sha256Hex


def _body(entry: LedgerEntry, seq: int) -> dict[str, JSONValue]:
    return {
        "workspace_id": entry.workspace_id,
        "seq": seq,
        "kind": entry.kind.value,
        "created_at": entry.created_at.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        "payload_hash": entry.payload_hash,
        "strategy_id": entry.strategy_id,
        "trial_number": entry.trial_number,
        "run_id": entry.run_id,
        "spec_hash": entry.spec_hash,
        "code_hash": entry.code_hash,
        "data_snapshot_id": entry.data_snapshot_id,
        "thresholds_version": entry.thresholds_version,
        "engine_version": entry.engine_version,
        "seed": entry.seed,
    }


def record_hash(entry: LedgerEntry, seq: int, prev_hash: str) -> str:
    """Hash of one record given its body and the previous record's hash."""
    return sha256_hex(prev_hash.encode("ascii") + canonical_json(_body(entry, seq)))


def append(previous: LedgerRecord | None, entry: LedgerEntry) -> LedgerRecord:
    """Build the record that follows ``previous`` (``None`` for a workspace's first)."""
    if previous is None:
        seq, prev_hash = 1, GENESIS_HASH
    else:
        if previous.workspace_id != entry.workspace_id:
            raise ValueError("entry belongs to a different workspace than the previous record")
        seq, prev_hash = previous.seq + 1, previous.hash
    fields = entry.model_dump()
    return LedgerRecord(
        **fields,
        seq=seq,
        prev_hash=prev_hash,
        hash=record_hash(entry, seq, prev_hash),
    )


@dataclass(frozen=True)
class ChainCheck:
    """Outcome of a chain check. ``first_bad_seq`` is the first record that failed."""

    ok: bool
    records_checked: int
    first_bad_seq: int | None = None
    reason: str | None = None


def verify_chain(records: Sequence[LedgerRecord]) -> ChainCheck:
    """Check one workspace's full chain, in ``seq`` order, from its first record.

    Fails on: a gap or reordering in ``seq``, a record from another workspace,
    a ``prev_hash`` that does not match the previous record, or a stored hash
    that does not match the recomputed one. An empty chain is valid.
    """
    prev_hash = GENESIS_HASH
    workspace_id = records[0].workspace_id if records else None
    for index, record in enumerate(records):
        expected_seq = index + 1
        if record.seq != expected_seq:
            return ChainCheck(False, index, record.seq, f"expected seq {expected_seq}")
        if record.workspace_id != workspace_id:
            return ChainCheck(False, index, record.seq, "record from another workspace")
        if record.prev_hash != prev_hash:
            return ChainCheck(False, index, record.seq, "prev_hash does not match")
        entry = LedgerEntry(**record.model_dump(exclude={"seq", "prev_hash", "hash"}))
        if record_hash(entry, record.seq, record.prev_hash) != record.hash:
            return ChainCheck(False, index, record.seq, "hash does not match contents")
        prev_hash = record.hash
    return ChainCheck(True, len(records))
