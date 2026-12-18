"""Deployments in the ledger (decision 0051).

Why it matters: a deployment must be on the record before it trades and when it ends,
like a trial (CLAUDE.md rule 1), and the record must be checkable: the readable payload
hashes to what the chain holds, nothing can alter it, and a deployment cannot start or
stop twice, whatever the code does.
"""

import itertools
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from live.config import load_live_config
from live.ledger import (
    Deployment,
    record_kill_switch,
    record_started,
    record_stopped,
)
from live.stop import StopReason
from pipeline.ledger.canonical import payload_hash
from pipeline.ledger.chain import EventKind, verify_chain
from pipeline.ledger.store import load_chain, set_workspace
from tests.integration.conftest import Databases

T0 = datetime(2026, 12, 8, 15, tzinfo=UTC)


def _clock() -> Callable[[], datetime]:
    ticks = itertools.count()
    return lambda: T0 + timedelta(seconds=next(ticks))


def _deployment() -> Deployment:
    return Deployment(
        deployment_id=uuid4().hex, strategy_id="orb", broker="simulated",
        code_hash="c" * 64, guard_hash="g" * 64, parameters_hash="p" * 64,
        config=load_live_config(1), engine_version="lean",
    )  # fmt: skip


def _events(db: Engine, ws: str) -> list[tuple[int, str, dict[str, object]]]:
    with db.begin() as conn:
        set_workspace(conn, ws)
        rows = conn.execute(text("SELECT seq, kind, payload FROM live_events ORDER BY seq"))
        return [(r.seq, r.kind, r.payload) for r in rows]


def test_a_deployment_is_recorded_start_and_stop_with_checkable_payloads(
    dbs: Databases,
) -> None:
    ws, d, clock = f"ws-{uuid4()}", _deployment(), _clock()
    record_started(dbs.app, ws, d, clock)
    record_stopped(dbs.app, ws, d, StopReason.RISK_BREACH, clock, fills=2)
    record_kill_switch(dbs.app, ws, [d.deployment_id], T0, clock)
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        chain = load_chain(conn, ws)
    assert verify_chain(chain).ok
    kinds = [EventKind.DEPLOYMENT_STARTED, EventKind.DEPLOYMENT_STOPPED, EventKind.KILL_SWITCH]
    assert [r.kind for r in chain] == kinds
    assert all(r.run_id == d.deployment_id and r.code_hash == d.code_hash for r in chain[:2])
    assert all(r.trial_number is None for r in chain)  # deployments are not trials
    events = _events(dbs.app, ws)
    assert [(seq, kind) for seq, kind, _ in events] == [(r.seq, r.kind.value) for r in chain]
    for (_, _, payload), record in zip(events, chain, strict=True):
        assert payload_hash(payload) == record.payload_hash  # type: ignore[arg-type]
    started, stopped, kill = (p for _, _, p in events)
    assert started["risk"] == {"max_position": 1, "max_daily_loss": 1000, "max_open_orders": 2}
    assert started["config_hash"] == d.config.hash
    assert started["risk_set_by_owner"] is False
    assert stopped == {"deployment_id": d.deployment_id, "reason": "risk_breach", "fills": 2,
                       "error": None}  # fmt: skip
    assert kill == {"requested_at": T0.isoformat(), "deployments": [d.deployment_id]}


@pytest.mark.parametrize("record", ["start", "stop"])
def test_a_deployment_starts_once_and_stops_once(dbs: Databases, record: str) -> None:
    ws, d, clock = f"ws-{uuid4()}", _deployment(), _clock()
    record_started(dbs.app, ws, d, clock)
    record_stopped(dbs.app, ws, d, StopReason.FINISHED, clock)
    with pytest.raises(IntegrityError):
        if record == "start":
            record_started(dbs.app, ws, d, clock)
        else:
            record_stopped(dbs.app, ws, d, StopReason.KILL_SWITCH, clock)
    assert len(_events(dbs.app, ws)) == 2  # the refused record left no payload behind


@pytest.mark.parametrize("statement", ["UPDATE live_events SET kind = 'kill_switch'",
                                       "DELETE FROM live_events"])  # fmt: skip
def test_payloads_cannot_be_changed_or_removed(dbs: Databases, statement: str) -> None:
    ws = f"ws-{uuid4()}"
    record_kill_switch(dbs.app, ws, [], T0, _clock())
    with pytest.raises(ProgrammingError, match="permission denied"), dbs.app.begin() as conn:
        set_workspace(conn, ws)
        conn.execute(text(statement))


def test_another_workspace_sees_no_payloads(dbs: Databases) -> None:
    ws = f"ws-{uuid4()}"
    record_kill_switch(dbs.app, ws, [], T0, _clock())
    assert _events(dbs.app, f"ws-{uuid4()}") == []
    assert len(_events(dbs.app, ws)) == 1
