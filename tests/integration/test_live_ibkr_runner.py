"""A paper deployment's records and the kill switch, on the runner with a fake broker
(decision 0052, A4 step 2, piece 5).

Why it matters: the owner relies on the ledger to show every deployment, and on one
command to stop them all. A deployment must be on the record before it touches the
broker (CLAUDE.md rule 1), and once when it ends, however it ends; a config the owner
has not set limits in must refuse a real account before anything is written; and
``python -m live.kill`` must reach the runner and have it close and stop.
"""

from collections import deque
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text

from live.broker import Contract, Event
from live.config import LiveConfig, load_live_config
from live.kill import running, send_kill
from live.record import read_record
from live.run import NotPaperError, Plan, deploy
from live.runner import Outcome
from live.simulated import RUNNING
from live.stop import StopReason
from pipeline.futures_trial import opening_range_spec
from pipeline.ledger.chain import EventKind
from pipeline.ledger.store import load_chain, set_workspace
from pipeline.marketdata.futures import FuturesTables
from tests.integration.conftest import Databases
from tests.live.test_runner import (
    MARKET,
    Clock,
    FakeBroker,
    _entered_day,
    at,
    five_second_bars,
    strategy,
)
from tests.live.test_runner import tables as tables  # the module-scoped fixture

CONFIG = load_live_config(1)  # limits not set by the owner (placeholders)


@pytest.fixture(autouse=True)
def _no_fsync(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("live.record.os.fsync", lambda fd: None)


def _ledger(dbs: Databases, ws: str) -> tuple[list[EventKind], list[dict[str, object]]]:
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        chain = load_chain(conn, ws)
        rows = conn.execute(text("SELECT payload FROM live_events ORDER BY seq")).scalars()
        return [r.kind for r in chain], list(rows)


def _deploy(
    dbs: Databases, tmp_path: Path, tables: FuturesTables, day: date, *, paper: bool = True,
    config: LiveConfig = CONFIG,
    configure: Callable[[FakeBroker, str, Path], None] = lambda b, ws, root: None,
) -> tuple[str, Path, FakeBroker, Outcome, list[str]]:  # fmt: skip
    ws, root = f"ws-{uuid4()}", tmp_path / "live"
    clock = Clock(at(day, 8, 59))
    broker = FakeBroker(clock, deque(five_second_bars(tables, day, day)), tables,
                        horizon=at(day, 23, 0) + timedelta(days=2))  # fmt: skip
    configure(broker, ws, root)
    alerts: list[str] = []
    plan = Plan("orb", opening_range_spec(), config, account_is_paper=paper)
    outcome = deploy(dbs.app, ws, plan, broker=broker, strategy=strategy(tables, day, day),
                     market=MARKET, root=root, clock=clock, alert=alerts.append)  # fmt: skip
    return ws, root, broker, outcome, alerts


def test_a_deployment_is_recorded_before_it_trades_and_when_it_ends(
    dbs: Databases, tmp_path: Path, tables: FuturesTables
) -> None:
    day, _ = _entered_day(tables)
    seen: list[tuple[list[EventKind], list[str]]] = []

    def watch(b: FakeBroker, ws: str, root: Path) -> None:
        subscribe = b.subscribe

        def first_touch(contract: Contract) -> None:  # the runner's first call to the broker
            if not seen:
                seen.append((_ledger(dbs, ws)[0], running(root)))
            subscribe(contract)

        b.subscribe = first_touch  # type: ignore[method-assign]

    ws, root, _, outcome, _ = _deploy(dbs, tmp_path, tables, day, configure=watch)
    [(kinds_then, running_then)] = seen
    assert kinds_then == [EventKind.DEPLOYMENT_STARTED] and len(running_then) == 1
    assert outcome == Outcome(StopReason.FINISHED, 2, None)
    kinds, payloads = _ledger(dbs, ws)
    assert kinds == [EventKind.DEPLOYMENT_STARTED, EventKind.DEPLOYMENT_STOPPED]
    started, stopped = payloads
    assert started["broker"] == "ibkr-paper" and started["config_version"] == 1
    assert started["root"] == MARKET.root  # the market traded, as the monitor counts it
    assert len(str(started["live_code_hash"])) == 64
    assert stopped == {"deployment_id": started["deployment_id"], "reason": "finished",
                       "fills": 2, "error": None}  # fmt: skip
    folder = root / str(started["deployment_id"])
    assert not (folder / RUNNING).exists() and running(root) == []
    assert len(read_record(folder).entries) > 0


@pytest.mark.parametrize("owner_set", [False, True])
def test_a_real_account_is_refused_whatever_the_config(
    dbs: Databases, tmp_path: Path, tables: FuturesTables, owner_set: bool
) -> None:
    # Paper only (owner, 17 Dec; decision 0057): even limits set by the owner never open
    # a real-money account, and nothing is recorded or created.
    config = CONFIG.model_copy(update={"risk_set_by_owner": owner_set})
    with pytest.raises(NotPaperError, match="paper accounts only"):
        _deploy(dbs, tmp_path, tables, date(2024, 2, 26), paper=False, config=config)
    assert not (tmp_path / "live").exists()


def test_the_kill_command_reaches_the_runner_which_closes_and_stops(
    dbs: Databases, tmp_path: Path, tables: FuturesTables
) -> None:
    day, entry = _entered_day(tables)
    kill_at = entry + timedelta(minutes=10)
    reached: list[str] = []

    def kill_later(b: FakeBroker, ws: str, root: Path) -> None:
        def kill() -> list[Event]:
            reached.extend(send_kill(dbs.app, ws, root, lambda: b.clock.now))
            return []

        b.inject[kill_at] = kill

    ws, _, broker, outcome, alerts = _deploy(dbs, tmp_path, tables, day, configure=kill_later)
    assert outcome == Outcome(StopReason.KILL_SWITCH, 2, None)
    kinds, payloads = _ledger(dbs, ws)
    assert kinds == [EventKind.DEPLOYMENT_STARTED, EventKind.KILL_SWITCH,
                     EventKind.DEPLOYMENT_STOPPED]  # fmt: skip
    assert payloads[1]["deployments"] == reached == [payloads[0]["deployment_id"]]
    assert payloads[2]["reason"] == "kill_switch"
    (_, _, q1, _), (t2, _, q2, _) = broker.fills
    assert q2 == -q1 and kill_at <= t2 <= kill_at + timedelta(minutes=1)
    assert any("stopping (kill_switch)" in a for a in alerts)


def test_a_second_ctrl_c_quits_on_the_record(
    dbs: Databases, tmp_path: Path, tables: FuturesTables
) -> None:
    day, entry = _entered_day(tables)
    root_seen: list[Path] = []
    ws_seen: list[str] = []

    def interrupt_twice(b: FakeBroker, ws: str, root: Path) -> None:
        root_seen.append(root)
        ws_seen.append(ws)

        def raise_() -> list[Event]:
            raise KeyboardInterrupt

        b.inject[entry + timedelta(minutes=1)] = raise_
        b.inject[entry + timedelta(minutes=1, seconds=5)] = raise_
        # The entry stays open and the broker never confirms its cancel, so the runner
        # is still stopping when the second Ctrl-C comes.
        b.hold_entries = True
        b.cancel = b.cancelled.append  # type: ignore[method-assign,assignment]

    with pytest.raises(KeyboardInterrupt):
        _deploy(dbs, tmp_path, tables, day, configure=interrupt_twice)
    kinds, payloads = _ledger(dbs, ws_seen[0])
    assert kinds == [EventKind.DEPLOYMENT_STARTED, EventKind.DEPLOYMENT_STOPPED]
    assert payloads[1]["reason"] == "cancelled"
    assert running(root_seen[0]) == []
