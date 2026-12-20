"""The IBKR side of ``live/broker.py``, through IB Gateway and ``ib_async`` (decision 0052).

IB Gateway runs on the owner's Windows machine, logged in by hand; this connects to it
over the API port. ``ib_async`` delivers callbacks; they are turned into the events of
``live/broker.py`` and queued, and ``events`` hands them over in the order they came.

- Bars: ``reqRealTimeBars``, five-second trade bars, all hours. IBKR sends these only
  with a real-time subscription; a request without one fails with a broker message,
  and the runner refuses to trade without bars.
- Only this deployment's orders are reported: executions, commissions and order
  updates for order ids placed here and carrying this deployment's reference. On
  connecting, IBKR replays the day's executions; they are someone else's and ignored.
- Connection: losing the link (message 1100) or the gateway (socket closed) is
  ``Connection(False)``; 1101 and 1102 are ``Connection(True)``. Every message from
  IBKR is also passed on as it came.
- History: ``reqHistoricalData``, one-minute trade bars, all hours, UTC times. ib_async
  returns an empty list when the request times out, so an empty answer is an error
  here; a bar without prices is one too.
- Commission reports without an amount (IBKR sends a sentinel or nothing) are passed
  on as a broker message, never as a zero commission.
"""

from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from ib_async import IB, Fill, Future, MarketOrder, RealTimeBarList, Trade
from ib_async import CommissionReport as IBCommissionReport
from ib_async import Contract as IBContract

from live.broker import (
    BrokerMessage,
    Commission,
    Connection,
    Contract,
    Event,
    Execution,
    FiveSecondBar,
    HistoryMinute,
    OrderUpdate,
)

EXCHANGE = {"NQ": "CME", "MNQ": "CME"}  # IBKR's exchange for each root traded
LOST, RESTORED = {1100}, {1101, 1102}
NO_AMOUNT = Decimal("1e9")  # IBKR's "unset" is about 1.8e308; no real commission is near
BAR_SECONDS = 5
HISTORY_TIMEOUT = 60  # seconds


class BrokerReportError(RuntimeError):
    """A report from the broker could not be read."""


def _whole(value: Decimal | float | None, what: str) -> int:
    if value is None or value != int(value):
        raise ValueError(f"IBKR reported {what} that is not a whole number of contracts")
    return int(value)


class IBKRBroker:
    def __init__(self, ib: IB) -> None:
        self.ib = ib
        self._queue: deque[Event] = deque()
        self._contracts: dict[int, Contract] = {}  # IBKR conId -> ours
        self._ib_contracts: dict[Contract, IBContract] = {}
        self._trades: dict[int, Trade] = {}  # ours only, by order id
        self._refs: dict[int, str] = {}
        self._execs: dict[str, int] = {}  # our executions: exec id -> order id
        self._failure: Exception | None = None
        ib.execDetailsEvent += self._safely(self._on_execution)
        ib.commissionReportEvent += self._safely(self._on_commission)
        ib.orderStatusEvent += self._safely(self._on_order_status)
        ib.errorEvent += self._safely(self._on_error)
        ib.disconnectedEvent += self._safely(self._on_disconnected)

    @classmethod
    def connect(cls, host: str, port: int, client_id: int) -> "IBKRBroker":
        ib = IB()
        broker = cls(ib)
        ib.connect(host, port, clientId=client_id, timeout=20)
        return broker

    def subscribe(self, contract: Contract) -> None:
        if contract.root not in EXCHANGE:
            raise ValueError(f"no IBKR exchange known for {contract.root}")
        wanted = Future(contract.root, str(contract.month), EXCHANGE[contract.root], currency="USD")
        found = self.ib.qualifyContracts(wanted)
        if len(found) != 1 or found[0] is None or not found[0].conId:
            raise ValueError(f"IBKR does not know exactly one contract for {contract.key}")
        ib_contract = found[0]
        self._contracts[ib_contract.conId] = contract
        self._ib_contracts[contract] = ib_contract
        bars = self.ib.reqRealTimeBars(ib_contract, BAR_SECONDS, "TRADES", useRTH=False)
        bars.updateEvent += self._safely(self._on_bar)

    def minute_history(
        self, contract: Contract, start: datetime, end: datetime
    ) -> list[HistoryMinute]:
        if not start < end:
            raise ValueError("history must end after it starts")
        seconds = int((end - start).total_seconds())
        bars = self.ib.reqHistoricalData(
            self._ib_contracts[contract], end.astimezone(UTC), f"{seconds} S", "1 min",
            "TRADES", useRTH=False, formatDate=2, timeout=HISTORY_TIMEOUT,
        )  # fmt: skip
        if not bars:
            raise BrokerReportError(f"no minute history for {contract.key} (or it timed out)")
        out: list[HistoryMinute] = []
        for b in bars:
            if not isinstance(b.date, datetime) or b.date.utcoffset() is None:
                raise BrokerReportError("a history bar without a UTC time")
            if None in (b.open, b.high, b.low, b.close, b.volume):
                raise BrokerReportError("a history bar without prices")
            at = b.date.astimezone(UTC)
            if start <= at < end:
                out.append(HistoryMinute(contract, at, Decimal(str(b.open)), Decimal(str(b.high)),
                                         Decimal(str(b.low)), Decimal(str(b.close)),
                                         Decimal(str(b.volume))))  # fmt: skip
        return out

    def events(self, timeout: float) -> list[Event]:
        """Raises ``BrokerReportError`` if a report from IBKR could not be read: the runner
        must stop rather than trade on a book it no longer knows."""
        if not self._queue and self._failure is None:
            self.ib.waitOnUpdate(timeout=timeout)
        if self._failure is not None:
            raise BrokerReportError("a report from IBKR could not be read") from self._failure
        out = list(self._queue)
        self._queue.clear()
        return out

    def place_market(self, contract: Contract, quantity: int, ref: str) -> int:
        if quantity == 0:
            raise ValueError("an order for no contracts")
        order = MarketOrder("BUY" if quantity > 0 else "SELL", abs(quantity), orderRef=ref)
        trade = self.ib.placeOrder(self._ib_contracts[contract], order)
        order_id = int(trade.order.orderId)
        self._trades[order_id], self._refs[order_id] = trade, ref
        return order_id

    def cancel(self, order_id: int) -> None:
        self.ib.cancelOrder(self._trades[order_id].order)

    def positions(self) -> dict[Contract, int]:
        """The account's positions in the contracts subscribed here."""
        held: dict[Contract, int] = {}
        for p in self.ib.positions():
            ours = self._contracts.get(p.contract.conId)
            if ours is not None:
                held[ours] = held.get(ours, 0) + _whole(p.position, "a position")
        return held

    # Callbacks from ib_async. ib_async would log and drop an exception raised in one,
    # so each is wrapped: the first failure is kept and raised from ``events``.

    def _safely(self, callback: Callable[..., None]) -> Callable[..., None]:
        def run(*args: Any) -> None:
            try:
                callback(*args)
            except Exception as e:  # noqa: BLE001 - kept and raised from events()
                if self._failure is None:
                    self._failure = e

        return run

    def _on_bar(self, bars: RealTimeBarList, has_new_bar: bool) -> None:
        if not has_new_bar or not bars:
            return
        contract = self._contracts.get(bars.contract.conId)
        if contract is None:
            return
        b = bars[-1]
        self._queue.append(FiveSecondBar(contract, b.time.astimezone(UTC), b.open, b.high,
                                         b.low, b.close, b.volume))  # fmt: skip

    def _ours(self, order_id: int, ref: str) -> bool:
        return order_id in self._trades and self._refs[order_id] == ref

    def _on_execution(self, trade: Trade, fill: Fill) -> None:
        e = fill.execution
        if not self._ours(int(e.orderId), e.orderRef):
            return
        contract = self._contracts.get(fill.contract.conId)
        if contract is None:
            raise ValueError("an execution of ours in a contract not subscribed")
        shares = _whole(e.shares, "an execution")
        sign = {"BOT": 1, "SLD": -1}[e.side]
        self._execs[e.execId] = int(e.orderId)
        self._queue.append(Execution(e.execId, int(e.orderId), contract, e.time.astimezone(UTC),
                                     sign * shares, Decimal(str(e.price))))  # fmt: skip

    def _on_commission(self, trade: Trade, fill: Fill, report: IBCommissionReport) -> None:
        order_id = self._execs.get(report.execId)
        if order_id is None:
            return
        amount = report.commissionAndFees
        if amount is None or abs(amount) >= NO_AMOUNT:
            self._queue.append(BrokerMessage(0, "a commission report without an amount", order_id))
            return
        self._queue.append(Commission(report.execId, Decimal(str(amount))))

    def _on_order_status(self, trade: Trade) -> None:
        order_id = int(trade.order.orderId)
        if not self._ours(order_id, trade.order.orderRef):
            return
        s = trade.orderStatus
        self._queue.append(OrderUpdate(order_id, s.status, _whole(s.filled, "a fill"),
                                       _whole(s.remaining, "a remainder")))  # fmt: skip

    def _on_error(self, req_id: int, code: int, text: str, contract: IBContract | None) -> None:
        order_id = req_id if req_id in self._trades else None
        self._queue.append(BrokerMessage(code, text, order_id))
        if code in LOST:
            self._queue.append(Connection(connected=False))
        elif code in RESTORED:
            self._queue.append(Connection(connected=True))

    def _on_disconnected(self) -> None:
        self._queue.append(Connection(connected=False))
