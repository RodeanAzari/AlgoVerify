"""Deployments in the ledger (docs/12-owner-first.md, "Paper and live trading"; decision 0051).

A deployment is recorded before it runs (``deployment_started``) and once when it ends
(``deployment_stopped``), as a trial is (CLAUDE.md rule 1). The kill switch writes
``kill_switch`` naming the deployments it reached. Each record's payload is kept
readable in ``live_events``, in the same transaction, so it can be checked against the
chain. Payloads hold hashes, limits and reasons, never strategy content (rule 9).
Deployments are not trials: they test nothing new, so they do not change trial counts.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum

from sqlalchemy import Engine, bindparam, text
from sqlalchemy.dialects.postgresql import JSONB

from live.config import LiveConfig
from pipeline.ledger.canonical import JSONValue, payload_hash
from pipeline.ledger.chain import EventKind, LedgerEntry, LedgerRecord
from pipeline.ledger.store import append_event, set_workspace


class StopReason(StrEnum):
    FINISHED = "finished"  # the strategy's own end, or the engine's end of data
    RISK_BREACH = "risk_breach"  # the guard flattened and stopped it
    KILL_SWITCH = "kill_switch"  # the owner's kill switch
    ERROR = "error"  # it could not run or finish cleanly
    CANCELLED = "cancelled"  # interrupted on this machine


@dataclass(frozen=True)
class Deployment:
    deployment_id: str
    strategy_id: str
    broker: str  # "simulated" until the IBKR connection is built
    code_hash: str  # the strategy's own folder, as a trial records it
    guard_hash: str  # live/lean/algoverify_guard.py as deployed
    parameters_hash: str
    config: LiveConfig
    engine_version: str
    live_code_hash: str | None = None  # the Python files that trade (decision 0052)


_INSERT = text(
    "INSERT INTO live_events (workspace_id, seq, kind, payload)"
    " VALUES (:workspace_id, :seq, :kind, :payload)"
).bindparams(bindparam("payload", type_=JSONB))


def _write(db: Engine, entry: LedgerEntry, payload: dict[str, JSONValue]) -> LedgerRecord:
    with db.begin() as conn:
        set_workspace(conn, entry.workspace_id)
        record = append_event(conn, entry)
        conn.execute(_INSERT, {"workspace_id": record.workspace_id, "seq": record.seq,
                               "kind": record.kind.value, "payload": payload})  # fmt: skip
    return record


def _entry(
    workspace_id: str, kind: EventKind, d: Deployment, created_at: datetime, payload_hash_: str
) -> LedgerEntry:
    return LedgerEntry(
        workspace_id=workspace_id, kind=kind, created_at=created_at,
        payload_hash=payload_hash_, strategy_id=d.strategy_id, run_id=d.deployment_id,
        code_hash=d.code_hash, engine_version=d.engine_version,
    )  # fmt: skip


def started_payload(d: Deployment) -> dict[str, JSONValue]:
    payload: dict[str, JSONValue] = {
        "deployment_id": d.deployment_id,
        "broker": d.broker,
        "guard_hash": d.guard_hash,
        "parameters_hash": d.parameters_hash,
        "config_version": d.config.version,
        "config_hash": d.config.hash,
        "risk": d.config.risk.model_dump(mode="json"),
        "risk_set_by_owner": d.config.risk_set_by_owner,
    }
    if d.live_code_hash is not None:
        payload["live_code_hash"] = d.live_code_hash
    return payload


def record_started(
    db: Engine, workspace_id: str, d: Deployment, clock: Callable[[], datetime]
) -> LedgerRecord:
    """Write ``deployment_started``. Commit before the deployment runs."""
    payload = started_payload(d)
    entry = _entry(workspace_id, EventKind.DEPLOYMENT_STARTED, d, clock(), payload_hash(payload))
    return _write(db, entry, payload)


def stopped_payload(
    d: Deployment, reason: StopReason, fills: int, error: str | None
) -> dict[str, JSONValue]:
    return {"deployment_id": d.deployment_id, "reason": reason.value, "fills": fills,
            "error": error}  # fmt: skip


def record_stopped(
    db: Engine, workspace_id: str, d: Deployment, reason: StopReason, clock: Callable[[], datetime],
    *, fills: int = 0, error: str | None = None,
) -> LedgerRecord:  # fmt: skip
    """Write ``deployment_stopped``. ``error`` is a type name, never a message (rule 9)."""
    payload = stopped_payload(d, reason, fills, error)
    entry = _entry(workspace_id, EventKind.DEPLOYMENT_STOPPED, d, clock(), payload_hash(payload))
    return _write(db, entry, payload)


def record_kill_switch(
    db: Engine, workspace_id: str, deployment_ids: Sequence[str], requested_at: datetime,
    clock: Callable[[], datetime],
) -> LedgerRecord:  # fmt: skip
    """Write ``kill_switch``: when it was requested and the deployments it reached."""
    payload: dict[str, JSONValue] = {
        "requested_at": requested_at.isoformat(),
        "deployments": list[JSONValue](sorted(deployment_ids)),
    }
    entry = LedgerEntry(workspace_id=workspace_id, kind=EventKind.KILL_SWITCH,
                        created_at=clock(), payload_hash=payload_hash(payload))  # fmt: skip
    return _write(db, entry, payload)


@dataclass(frozen=True)
class DeploymentOnRecord:
    """What the ledger says about one deployment, for reconciling it."""

    strategy_id: str
    code_hash: str
    started: dict[str, JSONValue]  # the ``deployment_started`` payload
    stopped: bool


_ON_RECORD = text(
    "SELECT l.kind, l.strategy_id, l.code_hash, e.payload FROM ledger l"
    " JOIN live_events e ON e.workspace_id = l.workspace_id AND e.seq = l.seq"
    " WHERE l.workspace_id = :w AND l.run_id = :d"
    " AND l.kind IN ('deployment_started', 'deployment_stopped')"
)


def deployment_on_record(db: Engine, workspace_id: str, deployment_id: str) -> DeploymentOnRecord:
    """Raises LookupError if the workspace has no such deployment."""
    with db.begin() as conn:
        set_workspace(conn, workspace_id)
        rows = conn.execute(_ON_RECORD, {"w": workspace_id, "d": deployment_id}).all()
    started = [r for r in rows if r.kind == EventKind.DEPLOYMENT_STARTED.value]
    if not started:
        raise LookupError(f"no deployment {deployment_id} in workspace {workspace_id}")
    s = started[0]
    return DeploymentOnRecord(s.strategy_id, s.code_hash, dict(s.payload), len(rows) > 1)


def record_reconciliation(
    db: Engine, workspace_id: str, on_record: DeploymentOnRecord, payload: dict[str, JSONValue],
    engine_version: str, clock: Callable[[], datetime],
) -> LedgerRecord:  # fmt: skip
    """Write ``reconciliation_run`` before the rerun starts (decision 0055). Not a trial."""
    entry = LedgerEntry(
        workspace_id=workspace_id, kind=EventKind.RECONCILIATION_RUN, created_at=clock(),
        payload_hash=payload_hash(payload), strategy_id=on_record.strategy_id,
        run_id=str(payload["deployment_id"]), code_hash=on_record.code_hash,
        engine_version=engine_version,
    )  # fmt: skip
    return _write(db, entry, payload)


_OF_STRATEGY = text(
    "SELECT l.run_id, l.kind, l.code_hash, e.payload FROM ledger l"
    " JOIN live_events e ON e.workspace_id = l.workspace_id AND e.seq = l.seq"
    " WHERE l.workspace_id = :w AND l.strategy_id = :s"
    " AND l.kind IN ('deployment_started', 'deployment_stopped') ORDER BY l.seq"
)


def deployments_of(
    db: Engine, workspace_id: str, strategy_id: str
) -> dict[str, DeploymentOnRecord]:
    """Every deployment of a strategy, by deployment id, in the order they started."""
    with db.begin() as conn:
        set_workspace(conn, workspace_id)
        rows = conn.execute(_OF_STRATEGY, {"w": workspace_id, "s": strategy_id}).all()
    found: dict[str, DeploymentOnRecord] = {}
    for r in rows:
        if r.kind == EventKind.DEPLOYMENT_STARTED.value:
            found[r.run_id] = DeploymentOnRecord(strategy_id, r.code_hash, dict(r.payload), False)
        elif r.run_id in found:
            found[r.run_id] = replace(found[r.run_id], stopped=True)
    return found


_RECONCILIATIONS = text(
    "SELECT l.seq, l.run_id, e.payload FROM ledger l"
    " JOIN live_events e ON e.workspace_id = l.workspace_id AND e.seq = l.seq"
    " WHERE l.workspace_id = :w AND l.strategy_id = :s AND l.kind = 'reconciliation_run'"
    " ORDER BY l.seq"
)


def reconciliations_of(
    db: Engine, workspace_id: str, strategy_id: str
) -> dict[str, list[tuple[int, dict[str, JSONValue]]]]:
    """Every ``reconciliation_run`` of a strategy's deployments: by deployment id, its
    ledger sequence numbers and payloads, oldest first."""
    with db.begin() as conn:
        set_workspace(conn, workspace_id)
        rows = conn.execute(_RECONCILIATIONS, {"w": workspace_id, "s": strategy_id}).all()
    found: dict[str, list[tuple[int, dict[str, JSONValue]]]] = {}
    for r in rows:
        found.setdefault(r.run_id, []).append((r.seq, dict(r.payload)))
    return found
