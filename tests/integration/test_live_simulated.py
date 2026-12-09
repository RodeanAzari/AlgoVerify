"""Deployments on LEAN's simulated broker: the guard, the kill switch and the records
(decision 0051).

Why it matters: before any broker account is involved, the controls the owner relies on
must be shown to act in the real engine: an order beyond a limit never reaches the
broker, a day's loss at the limit closes the position and stops the strategy, the kill
command does the same, the guard leaves a strategy's own trades alone, and every
deployment is on the record before it runs and when it ends.

Prices are hand-shaped (gate 01's case format, decision 0050), so each expected trade
is worked out by hand: NQ is $20 a point, the template pays 1 tick (0.25) of slippage
and $2.25 a contract, and the guard measures the loss from the session's first value,
$1,000,000 here.
"""

import itertools
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text

from engine.lean_futures import LEAN_FUTURES, write_lean_futures
from engine.runner import FUTURES_CME_MOUNT, EngineError
from live.config import LiveConfig, RiskLimits, load_live_config
from live.kill import running, send_kill
from live.ledger import StopReason
from live.simulated import RUNNING, SimulatedResult, prepare, run
from pipeline.futures_trial import (
    ALGORITHM,
    opening_range_parameters,
    opening_range_spec,
    opening_range_window,
)
from pipeline.gates.known_answers import Contract, KnownAnswerCase, case_tables
from pipeline.ledger.chain import EventKind
from pipeline.ledger.store import load_chain, set_workspace
from pipeline.marketdata.futures import FuturesTables, read_futures_snapshot
from pipeline.marketdata.synthetic_futures import build_futures_snapshot
from tests.integration.conftest import Databases

ORDER_PLAN = Path(__file__).resolve().parents[1] / "live/algorithms/order_plan"
CONTRACT = Contract(month=202406, last_trade=date(2024, 6, 21))
DAY = date(2024, 3, 5)
CONFIG = load_live_config(1)  # max 1 contract, $1,000 a day, 2 open orders
# Case 1 of the template's known answers, without its gap bars: buys 10:12 at 17002.25,
# sells 15:46 at 17009.75 (each order fills at the next bar's open, decision 0054).
RISES = [("09:59", "17000.00"), ("10:00", "17001.00"), ("10:10", "17000.00"),
         ("10:11", "17002.00"), ("15:00", "17002.00"), ("15:45", "17010.00")]  # fmt: skip
# The same entry, then a fall of 0.8 ticks a minute from 11:00 to 12:00.
FALLS = [("09:59", "17000.00"), ("10:00", "17001.00"), ("10:10", "17000.00"),
         ("10:11", "17002.00"), ("11:00", "17002.00"), ("12:00", "16990.00")]  # fmt: skip


def _clock(start: datetime = datetime(2026, 12, 8, 15, tzinfo=UTC)) -> Callable[[], datetime]:
    ticks = itertools.count()
    return lambda: start + timedelta(seconds=next(ticks))


@pytest.fixture(scope="module")
def roots(tmp_path_factory: pytest.TempPathFactory) -> Iterator[FuturesTables]:
    snapshot = tmp_path_factory.mktemp("snapshot") / "s"
    build_futures_snapshot(snapshot, seed=1, start=date(2024, 2, 12), end=date(2024, 2, 23))
    yield read_futures_snapshot(snapshot).tables


def _case(roots: FuturesTables, prices: list[tuple[str, str]]) -> FuturesTables:
    case = KnownAnswerCase.model_validate(
        {"sessions": [{"date": DAY.isoformat(), "prices": prices}], "trades": []}
    )
    return case_tables(case, CONTRACT, "SYN_NQ", roots.roots)


def _template_parameters(roots: FuturesTables, case: FuturesTables) -> dict[str, str]:
    spec = opening_range_spec()
    params = opening_range_parameters(roots, spec, start=date(2024, 2, 13), end=date(2024, 2, 22),
                                      cash=1_000_000, margin=(20_000, 18_000),
                                      lean_future="NQ")  # fmt: skip
    return {**params, **opening_range_window(case, spec, start=DAY, end=DAY)}


def _deploy(
    dbs: Databases, tmp_path: Path, case: FuturesTables, *, strategy: Path,
    parameters: dict[str, str], config: LiveConfig = CONFIG,
    before_run: Callable[[str, Path], None] | None = None, ws: str | None = None,
) -> tuple[str, str, SimulatedResult]:  # fmt: skip
    """(workspace, deployment id, result)."""
    ws, root = ws or f"ws-{uuid4()}", tmp_path / "live"
    lean = write_lean_futures(case, "SYN_NQ", LEAN_FUTURES["NQ"], tmp_path / "lean",
                              margin=(20_000, 18_000))  # fmt: skip
    prepared = prepare(dbs.app, ws, root=root, strategy_id="orb", strategy=strategy,
                       parameters=parameters, config=config, clock=_clock())  # fmt: skip
    if before_run is not None:
        before_run(ws, root)
    result = run(dbs.app, ws, prepared, lean_data=lean, data_mount=FUTURES_CME_MOUNT,
                 clock=_clock(datetime(2026, 12, 8, 16, tzinfo=UTC)))  # fmt: skip
    assert not (prepared.folder / RUNNING).exists()
    return ws, prepared.deployment.deployment_id, result


def _trades(result: SimulatedResult) -> list[tuple[str, int, Decimal]]:
    return [(f.time_utc, int(f.quantity), f.price) for f in result.fills]


def _kinds_and_stop(dbs: Databases, ws: str) -> tuple[list[EventKind], str | None]:
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        chain = load_chain(conn, ws)
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        query = "SELECT payload->>'reason' FROM live_events WHERE kind = 'deployment_stopped'"
        reason = conn.execute(text(query)).scalar_one_or_none()
    return [r.kind for r in chain], reason


@pytest.mark.lean
def test_the_guard_leaves_the_strategys_own_trades_alone(
    dbs: Databases, tmp_path: Path, roots: FuturesTables
) -> None:
    case = _case(roots, RISES)
    ws, _, result = _deploy(dbs, tmp_path, case, strategy=ALGORITHM,
                            parameters=_template_parameters(roots, case))  # fmt: skip
    # 10:12 and 15:46 New York are 15:12 and 20:46 UTC (EST).
    assert _trades(result) == [("2024-03-05T15:12:00Z", 1, Decimal("17002.25")),
                               ("2024-03-05T20:46:00Z", -1, Decimal("17009.75"))]  # fmt: skip
    assert result.reason is StopReason.FINISHED and result.refused == []
    assert _kinds_and_stop(dbs, ws) == (
        [EventKind.DEPLOYMENT_STARTED, EventKind.DEPLOYMENT_STOPPED],
        "finished",
    )


@pytest.mark.lean
def test_a_days_loss_at_the_limit_closes_the_position_and_stops(
    dbs: Databases, tmp_path: Path, roots: FuturesTables
) -> None:
    # Bought at 17002.25 ($2.25 paid). At 11:48 the close is 16992.50: a loss of
    # 9.75 x $20 + $2.25 = $197.25. At 11:49 it is 16992.25: $202.25, at the $200 limit.
    # The guard sells at the next bar's open (that close) less a tick, 16992.00, at
    # 11:50, and the strategy's own close at 15:45 never comes.
    case = _case(roots, FALLS)
    config = CONFIG.model_copy(update={"risk": RiskLimits(max_position=1, max_daily_loss=200,
                                                          max_open_orders=2)})  # fmt: skip
    ws, _, result = _deploy(dbs, tmp_path, case, strategy=ALGORITHM, config=config,
                            parameters=_template_parameters(roots, case))  # fmt: skip
    assert _trades(result) == [("2024-03-05T15:12:00Z", 1, Decimal("17002.25")),
                               ("2024-03-05T16:50:00Z", -1, Decimal("16992.00"))]  # fmt: skip
    assert result.reason is StopReason.RISK_BREACH
    assert _kinds_and_stop(dbs, ws)[1] == "risk_breach"


@pytest.mark.lean
def test_the_kill_command_closes_the_position_and_stops(
    dbs: Databases, tmp_path: Path, roots: FuturesTables
) -> None:
    # The kill is sent for 16:00 UTC, 11:00 New York: the guard sells at the next bar's
    # open, 17002.00, less a tick, at 11:01.
    reached: list[str] = []

    def kill(ws: str, root: Path) -> None:
        reached.extend(send_kill(dbs.app, ws, root, lambda: datetime(2024, 3, 5, 16, tzinfo=UTC)))

    case = _case(roots, RISES)
    ws, deployment_id, result = _deploy(dbs, tmp_path, case, strategy=ALGORITHM,
                                        parameters=_template_parameters(roots, case),
                                        before_run=kill)  # fmt: skip
    assert _trades(result) == [("2024-03-05T15:12:00Z", 1, Decimal("17002.25")),
                               ("2024-03-05T16:01:00Z", -1, Decimal("17001.75"))]  # fmt: skip
    assert reached == [deployment_id]
    assert result.reason is StopReason.KILL_SWITCH
    assert _kinds_and_stop(dbs, ws) == ([EventKind.DEPLOYMENT_STARTED, EventKind.KILL_SWITCH,
                                         EventKind.DEPLOYMENT_STOPPED], "kill_switch")  # fmt: skip
    assert running(tmp_path / "live") == []  # a second kill reaches nothing


@pytest.mark.lean
def test_orders_beyond_the_limits_never_reach_the_broker(
    dbs: Databases, tmp_path: Path, roots: FuturesTables
) -> None:
    # Limits: 1 contract, 2 open orders. Flat at 17000; limit orders far away stay open.
    #   10:00 buy 1 at market        -> filled: holds 1
    #   10:01 buy 1 at market        -> refused: 2 contracts
    #   10:02 sell 1, limit 17100    -> allowed: it reduces
    #   10:03 sell 1, limit 17100    -> allowed: if both fill, short 1, within the limit
    #   10:04 sell 1, limit 17100    -> refused: it does not reduce (open orders already
    #                                   take the position to -1) and 2 orders are open
    case = _case(roots, [("09:30", "17000.00")])
    window = opening_range_window(case, opening_range_spec(), start=DAY, end=DAY)
    config = CONFIG.model_copy(update={"risk": RiskLimits(max_position=1, max_daily_loss=1000,
                                                          max_open_orders=2)})  # fmt: skip
    plan = ("10:00:market:1,10:01:market:1,10:02:limit:-1:17100,10:03:limit:-1:17100,"
            "10:04:limit:-1:17100")  # fmt: skip
    _, _, result = _deploy(dbs, tmp_path, case, strategy=ORDER_PLAN, config=config,
                           parameters={"start": window["start"], "end": window["end"],
                                       "contracts": window["contracts"], "plan": plan})  # fmt: skip
    assert [(t, q) for t, q, _ in _trades(result)] == [("2024-03-05T15:00:00Z", 1)]
    assert result.refused == ["guard: position beyond 1 contracts",
                              "guard: more than 2 open orders"]  # fmt: skip
    assert result.reason is StopReason.FINISHED


@pytest.mark.lean
def test_a_deployment_that_fails_is_recorded_as_an_error(
    dbs: Databases, tmp_path: Path, roots: FuturesTables
) -> None:
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "main.py").write_text(
        "from AlgorithmImports import *\n\n\nclass Strategy(QCAlgorithm):\n"
        "    def initialize(self):\n        raise RuntimeError('broken')\n"
    )
    case, ws = _case(roots, RISES), f"ws-{uuid4()}"
    with pytest.raises(EngineError):
        _deploy(dbs, tmp_path, case, strategy=broken, parameters={}, ws=ws)
    folders = list((tmp_path / "live").iterdir())
    assert len(folders) == 1 and not (folders[0] / RUNNING).exists()
    assert _kinds_and_stop(dbs, ws) == (
        [EventKind.DEPLOYMENT_STARTED, EventKind.DEPLOYMENT_STOPPED],
        "error",
    )


def test_the_strategys_parameters_cannot_set_the_limits(dbs: Databases, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="may not set the guard's limits"):
        prepare(dbs.app, f"ws-{uuid4()}", root=tmp_path, strategy_id="orb", strategy=ALGORITHM,
                parameters={"risk_max_position": "50"}, config=CONFIG, clock=_clock())  # fmt: skip
    assert not tmp_path.exists() or list(tmp_path.iterdir()) == []
