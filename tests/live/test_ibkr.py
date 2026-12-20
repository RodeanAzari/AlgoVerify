"""The IBKR adapter, without IB Gateway (decision 0052).

Why it matters: the runner knows the account only through these events. The adapter
must report exactly this deployment's orders and fills (IBKR also replays the day's
other executions on connecting), carry prices and times over unchanged in UTC, never
turn a missing commission into zero, say when the connection is lost, and stop the
runner loudly when IBKR sends something it cannot read, rather than drop it.

``ib_async``'s own objects and event wiring are used; only its network calls are
replaced. Whether IB Gateway behaves as assumed here is checked in IBKR paper (A4
step 2, piece 5).
"""

from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest
from ib_async import (
    IB,
    BarData,
    CommissionReport,
    Fill,
    OrderStatus,
    Position,
    RealTimeBar,
    RealTimeBarList,
    Trade,
)
from ib_async import Contract as IBContract
from ib_async import Execution as IBExecution

from live.broker import (
    BrokerMessage,
    Commission,
    Connection,
    Contract,
    Execution,
    FiveSecondBar,
    HistoryMinute,
    OrderUpdate,
)
from live.ibkr import BrokerReportError, IBKRBroker

NQ = Contract("NQ", 202406)
CON_ID = 551601561
IB_NQ = IBContract(secType="FUT", conId=CON_ID, symbol="NQ", exchange="CME",
                   lastTradeDateOrContractMonth="20240621", currency="USD")  # fmt: skip
T = datetime(2024, 3, 5, 15, 11, 2, tzinfo=UTC)
NEW_YORK = timezone(timedelta(hours=-5))  # IB Gateway may report times in its own zone
REF = "deployment-1"
LOST_TEXT = "Connectivity between IBKR and Trader Workstation has been lost."


class Wired:
    """An adapter on a real ``IB`` object whose network calls are replaced."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.ib = IB()
        self.bars = RealTimeBarList()  # type: ignore[no-untyped-call]
        self.placed: list[Trade] = []
        self.cancelled: list[int] = []
        self.held: list[Position] = []
        self.qualified: list[IBContract | None] = [IB_NQ]
        self.history: list[BarData] = []
        self.history_asked: list[tuple[Any, ...]] = []
        self.asked: list[IBContract] = []
        monkeypatch.setattr(self.ib, "qualifyContracts", self._qualify)
        monkeypatch.setattr(self.ib, "reqRealTimeBars", self._bars)
        monkeypatch.setattr(self.ib, "placeOrder", self._place)
        monkeypatch.setattr(self.ib, "cancelOrder", lambda o: self.cancelled.append(o.orderId))
        monkeypatch.setattr(self.ib, "positions", lambda: self.held)
        monkeypatch.setattr(self.ib, "waitOnUpdate", lambda timeout: True)
        monkeypatch.setattr(self.ib, "reqHistoricalData", self._history)
        self.broker = IBKRBroker(self.ib)

    def _qualify(self, *contracts: IBContract) -> list[IBContract | None]:
        self.asked.extend(contracts)
        return self.qualified

    def _bars(self, contract: IBContract, *args: Any, **kwargs: Any) -> RealTimeBarList:
        self.bars.contract = contract
        return self.bars

    def _history(self, contract: IBContract, end: datetime, duration: str, *args: Any,
                 **kwargs: Any) -> list[BarData]:  # fmt: skip
        self.history_asked.append((contract.conId, end, duration, *args, kwargs))
        return self.history

    def _place(self, contract: IBContract, order: Any) -> Trade:
        order.orderId = 100 + len(self.placed)
        trade = Trade(
            contract=contract, order=order, orderStatus=OrderStatus(orderId=order.orderId)
        )
        self.placed.append(trade)
        return trade

    def bar(self, at: datetime, price: str, volume: str) -> None:
        p = Decimal(price)
        self.bars.append(RealTimeBar(at, p, p, p, p, Decimal(volume)))
        self.bars.updateEvent.emit(self.bars, True)

    def execution(
        self,
        order_id: int,
        side: str,
        shares: str,
        price: str,
        *,
        ref: str = REF,
        exec_id: str = "e1",
        contract: IBContract = IB_NQ,
    ) -> None:
        e = IBExecution(execId=exec_id, time=T.astimezone(NEW_YORK), side=side,
                        shares=Decimal(shares), price=Decimal(price), orderId=order_id,
                        orderRef=ref)  # fmt: skip
        trade = self.placed[0] if self.placed else Trade()
        self.ib.execDetailsEvent.emit(trade, Fill(contract, e, CommissionReport(), T))

    def commission(self, exec_id: str, amount: Decimal | None) -> None:
        report = CommissionReport(execId=exec_id, commissionAndFees=amount)
        self.ib.commissionReportEvent.emit(Trade(), Fill(IB_NQ, IBExecution(), report, T), report)


@pytest.fixture
def w(monkeypatch: pytest.MonkeyPatch) -> Wired:
    wired = Wired(monkeypatch)
    wired.broker.subscribe(NQ)
    return wired


@pytest.mark.parametrize("root", ["NQ", "MNQ"])
def test_nq_and_mnq_are_asked_for_on_cme(monkeypatch: pytest.MonkeyPatch, root: str) -> None:
    wired = Wired(monkeypatch)
    wired.broker.subscribe(Contract(root, 202406))
    [asked] = wired.asked
    assert (asked.secType, asked.symbol, asked.lastTradeDateOrContractMonth, asked.exchange,
            asked.currency) == ("FUT", root, "202406", "CME", "USD")  # fmt: skip


def test_five_second_bars_arrive_in_utc_with_prices_unchanged(w: Wired) -> None:
    new_york = datetime(2024, 3, 5, 10, 11, tzinfo=timezone(timedelta(hours=-5)))
    w.bar(new_york, "17002.25", "3")
    w.bar(new_york + timedelta(seconds=5), "17002.50", "0")
    p, q = Decimal("17002.25"), Decimal("17002.50")
    assert w.broker.events(1) == [
        FiveSecondBar(NQ, datetime(2024, 3, 5, 15, 11, tzinfo=UTC), p, p, p, p, Decimal(3)),
        FiveSecondBar(NQ, datetime(2024, 3, 5, 15, 11, 5, tzinfo=UTC), q, q, q, q, Decimal(0)),
    ]
    assert w.broker.events(1) == []
    w.bar(new_york + timedelta(seconds=10), "17002.50", "1")
    (bar,) = w.broker.events(1)
    assert isinstance(bar, FiveSecondBar) and bar.start.utcoffset() == timedelta(0)


def test_a_contract_ibkr_cannot_name_exactly_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    cases: list[list[IBContract | None]] = [[], [None], [IB_NQ, IB_NQ]]
    for qualified in cases:
        wired = Wired(monkeypatch)
        wired.qualified = qualified
        with pytest.raises(ValueError, match="exactly one contract for NQ 202406"):
            wired.broker.subscribe(NQ)
    with pytest.raises(ValueError, match="no IBKR exchange known for CL"):
        Wired(monkeypatch).broker.subscribe(Contract("CL", 202406))


def test_orders_go_out_as_market_orders_with_the_reference(w: Wired) -> None:
    assert w.broker.place_market(NQ, 1, REF) == 100
    assert w.broker.place_market(NQ, -2, REF) == 101
    sent = [(t.order.action, t.order.totalQuantity, t.order.orderType, t.order.orderRef,
             t.contract.conId) for t in w.placed]  # fmt: skip
    one, two = Decimal(1), Decimal(2)
    assert sent == [("BUY", one, "MKT", REF, CON_ID), ("SELL", two, "MKT", REF, CON_ID)]
    with pytest.raises(ValueError, match="no contracts"):
        w.broker.place_market(NQ, 0, REF)
    w.broker.cancel(101)
    assert w.cancelled == [101]


def test_our_executions_and_commissions_are_reported_signed(w: Wired) -> None:
    w.broker.place_market(NQ, 1, REF)
    w.execution(100, "BOT", "1", "17002.25")
    w.commission("e1", Decimal("2.25"))
    w.broker.place_market(NQ, -1, REF)
    w.execution(101, "SLD", "1", "17009.75", exec_id="e2")
    events = w.broker.events(1)
    assert events == [
        Execution("e1", 100, NQ, T, 1, Decimal("17002.25")),
        Commission("e1", Decimal("2.25")),
        Execution("e2", 101, NQ, T, -1, Decimal("17009.75")),
    ]
    # Equal instants compare equal across zones, so check the zone itself.
    assert all(e.time.utcoffset() == timedelta(0) for e in events if isinstance(e, Execution))


def test_executions_that_are_not_ours_are_ignored(w: Wired) -> None:
    # The day's earlier executions replayed on connecting, another client's order with
    # our id but not our reference, and a commission for an execution not ours.
    w.broker.place_market(NQ, 1, REF)
    w.execution(7, "BOT", "1", "17000.00", exec_id="old")
    w.execution(100, "BOT", "1", "17000.00", ref="someone-else", exec_id="other")
    w.commission("old", Decimal("2.25"))
    assert w.broker.events(1) == []


def test_a_commission_without_an_amount_is_never_zero(w: Wired) -> None:
    w.broker.place_market(NQ, 1, REF)
    w.execution(100, "BOT", "1", "17002.25")
    w.commission("e1", None)
    w.commission("e1", Decimal("1.7976931348623157E308"))
    message = BrokerMessage(0, "a commission report without an amount", 100)
    assert w.broker.events(1)[1:] == [message, message]


def test_order_updates_are_ours_only(w: Wired) -> None:
    w.broker.place_market(NQ, 1, REF)
    trade = w.placed[0]
    trade.orderStatus = OrderStatus(orderId=100, status="Filled", filled=Decimal(1),
                                    remaining=Decimal(0))  # fmt: skip
    w.ib.orderStatusEvent.emit(trade)
    other = Trade(contract=IB_NQ, order=trade.order.__class__(orderId=5, orderRef="x"),
                  orderStatus=OrderStatus(orderId=5, status="Filled"))  # fmt: skip
    w.ib.orderStatusEvent.emit(other)
    assert w.broker.events(1) == [OrderUpdate(100, "Filled", 1, 0)]


def test_losing_and_regaining_the_connection_is_reported(w: Wired) -> None:
    w.broker.place_market(NQ, 1, REF)
    w.ib.errorEvent.emit(-1, 1100, LOST_TEXT, None)
    w.ib.errorEvent.emit(-1, 1102, "Connectivity restored - data maintained.", None)
    w.ib.errorEvent.emit(100, 201, "Order rejected - reason: margin", None)
    w.ib.disconnectedEvent.emit()
    assert w.broker.events(1) == [
        BrokerMessage(1100, LOST_TEXT, None),
        Connection(connected=False),
        BrokerMessage(1102, "Connectivity restored - data maintained.", None),
        Connection(connected=True),
        BrokerMessage(201, "Order rejected - reason: margin", 100),
        Connection(connected=False),
    ]  # fmt: skip


@pytest.mark.parametrize(("side", "shares"), [("BOT", "0.5"), ("XYZ", "1")])
def test_an_execution_that_cannot_be_read_stops_the_runner(
    w: Wired, side: str, shares: str
) -> None:
    w.broker.place_market(NQ, 1, REF)
    w.execution(100, side, shares, "17002.25")
    with pytest.raises(BrokerReportError):
        w.broker.events(1)
    with pytest.raises(BrokerReportError):  # and keeps stopping it
        w.broker.events(1)


def test_an_execution_of_ours_in_an_unknown_contract_stops_the_runner(w: Wired) -> None:
    w.broker.place_market(NQ, 1, REF)
    w.execution(100, "BOT", "1", "17002.25", contract=IBContract(secType="FUT", conId=1))
    with pytest.raises(BrokerReportError):
        w.broker.events(1)


def test_positions_are_reported_for_subscribed_contracts(w: Wired) -> None:
    es = IBContract(secType="FUT", conId=9, symbol="ES")
    w.held = [Position("DU1", IB_NQ, Decimal(-2), Decimal(0)), Position("DU1", es, Decimal(5))]
    assert w.broker.positions() == {NQ: -2}
    w.held = [Position("DU1", IB_NQ, Decimal("0.5"))]
    with pytest.raises(ValueError, match="not a whole number"):
        w.broker.positions()


def test_an_update_without_a_new_bar_repeats_nothing(w: Wired) -> None:
    w.bar(T, "17002.25", "1")
    w.bars.updateEvent.emit(w.bars, False)
    assert len(w.broker.events(1)) == 1


def _bar_data(at: datetime, price: str) -> BarData:
    p = Decimal(price)
    return BarData(date=at, open=p, high=p + Decimal("0.5"), low=p - Decimal("0.25"), close=p,
                   volume=Decimal(4))  # fmt: skip


def test_minute_history_is_one_minute_trades_in_utc_inside_the_window(w: Wired) -> None:
    start, end = T.replace(second=0), T.replace(second=0) + timedelta(minutes=3)
    w.history = [
        _bar_data((start - timedelta(minutes=1)).astimezone(NEW_YORK), "17000.00"),  # before
        _bar_data(start.astimezone(NEW_YORK), "17001.25"),
        _bar_data(start + timedelta(minutes=2), "17002.50"),
        _bar_data(end, "17003.00"),  # the minute in progress: after the window
    ]
    got = w.broker.minute_history(NQ, start, end)
    assert got == [
        HistoryMinute(NQ, start, Decimal("17001.25"), Decimal("17001.75"), Decimal("17001.00"),
                      Decimal("17001.25"), Decimal(4)),
        HistoryMinute(NQ, start + timedelta(minutes=2), Decimal("17002.50"), Decimal("17003.00"),
                      Decimal("17002.25"), Decimal("17002.50"), Decimal(4)),
    ]  # fmt: skip
    assert got[0].start.tzinfo == UTC
    con_id, asked_end, duration, size, what, kwargs = w.history_asked[0]
    assert (con_id, asked_end, duration, size, what) == (CON_ID, end, "180 S", "1 min", "TRADES")
    assert kwargs["useRTH"] is False and kwargs["formatDate"] == 2


def test_an_empty_or_timed_out_history_is_an_error(w: Wired) -> None:
    with pytest.raises(BrokerReportError, match="no minute history"):
        w.broker.minute_history(NQ, T, T + timedelta(minutes=5))


def test_a_history_bar_without_prices_or_a_utc_time_is_an_error(w: Wired) -> None:
    w.history = [BarData(date=T, open=None, high=None, low=None, close=None, volume=None)]
    with pytest.raises(BrokerReportError, match="without prices"):
        w.broker.minute_history(NQ, T, T + timedelta(minutes=5))
    w.history = [_bar_data(T.replace(tzinfo=None), "17000.00")]
    with pytest.raises(BrokerReportError, match="UTC time"):
        w.broker.minute_history(NQ, T, T + timedelta(minutes=5))
