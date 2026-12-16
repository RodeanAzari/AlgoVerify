"""The runner: one deployment of a strategy's live version on a broker, with the guard in
front (docs/12-owner-first.md, "Paper and live trading"; decisions 0051, 0052).

Every second or so it takes what the broker reported, then lets the clock act:

- Every event is written to the record before the runner acts on it (``live/record.py``),
  and so is every decision: an order asked for, its id, a refusal, an alert, a stop.
- Five-second bars become minute bars (``live/bars.py``); each completed minute goes to
  the guard's check (kill switch, day's loss) and then to the strategy. An order the
  strategy returns goes to the guard, then to the broker.
- At 15:45 the strategy's close cancels the contract's open orders and, once none is
  left, closes the position.
- Once stopping (kill switch, the day's loss, an error the book survives, or Ctrl-C), no
  new position is opened: open orders are cancelled, every position is closed, and the
  run ends once flat. A broker that cannot close a position after three tries, or a
  report that cannot be read, ends the run at once with an alert to close at IBKR by
  hand.

Choices (owner, 16 Dec 2026): a runner that finds a position already open in a
contract it trades refuses to start. A runner started after the range began rebuilds
the session from the broker's one-minute history: the first whole minute it receives
live is ``M``; minutes before ``M`` from 09:30 New York come from history and go to the
strategy as ``HistoryBar``; orders they trigger are recorded as not sent.

Bars must be real-time: a five-second bar received more than two minutes after it
ended, or IBKR saying it shows delayed data, stops the deployment. So does a minute
with no bar in the held contract during the trading window (09:30 to 15:45 New York on
a traded session): the runner does not trade blind.

The day's value for the guard is the runner's own book: cash from its fills and
commissions plus positions marked at the last minute close (or the last fill).
Alerts carry no strategy content (CLAUDE.md rule 9).
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from live.bars import MinuteBar, MinuteBuilder, to_ticks
from live.broker import (
    Broker,
    BrokerMessage,
    Commission,
    Connection,
    Contract,
    Event,
    Execution,
    FiveSecondBar,
    OrderUpdate,
)
from live.guard import Guard, read_kill_time
from live.guard import Order as GuardOrder
from live.ledger import StopReason
from live.nq_opening_range import CLOSE, RANGE_START, CloseOut, OpeningRange
from live.record import (
    Alert,
    Decision,
    HistoryBar,
    OrderNotSent,
    OrderPlaced,
    OrderRefused,
    OrderRequest,
    Recorder,
    Stopping,
)

NY = ZoneInfo("America/New_York")
POLL_SECONDS = 1.0
BAR = timedelta(seconds=5)
MINUTE = timedelta(minutes=1)
MAX_LAG = timedelta(minutes=2)  # delayed data runs 10 to 15 minutes late
NO_BARS = timedelta(minutes=1)
CLOSE_TRIES = 3
TERMINAL = {"Filled", "Cancelled", "ApiCancelled", "Inactive"}
LOST = "IBKR connection lost: check IB Gateway (log in again if asked)"
DELAYED_CODES = {354, 10167}  # "not subscribed", "displaying delayed market data"


class LeftoverPositionError(RuntimeError):
    """A position was already open in a contract this deployment trades."""


class FlattenFailedError(RuntimeError):
    """The broker did not close a position."""


@dataclass(frozen=True)
class Market:
    root: str
    tick: Decimal
    multiplier: Decimal  # dollars per point


@dataclass(frozen=True)
class Outcome:
    reason: StopReason
    fills: int
    error: str | None  # an error's name, never its message


@dataclass
class _Order:
    contract: Contract
    quantity: int  # signed
    closing: bool
    status: str = "PendingSubmit"
    filled: int = 0  # unsigned, from the broker's status
    executed: int = 0  # signed, from executions received

    @property
    def done(self) -> bool:
        return self.status in TERMINAL

    @property
    def pending(self) -> int:
        """Signed contracts that may still change the position."""
        sign = 1 if self.quantity > 0 else -1
        return (sign * self.filled if self.done else self.quantity) - self.executed


@dataclass
class _Feed:
    builder: MinuteBuilder
    first_live: datetime | None = None  # M: the first minute received whole
    rebuilt: bool = False
    last_bar: datetime | None = None  # clock time the last five-second bar arrived


@dataclass
class _Book:
    position: dict[Contract, int] = field(default_factory=dict)
    cash: Decimal = Decimal(0)
    mark: dict[Contract, Decimal] = field(default_factory=dict)
    fills: int = 0


class Runner:
    def __init__(
        self,
        *,
        deployment_id: str,
        broker: Broker,
        strategy: OpeningRange,
        guard: Guard,
        recorder: Recorder,
        market: Market,
        clock: Callable[[], datetime],
        kill_file: Path,
        alert: Callable[[str], None],
    ) -> None:
        self.deployment_id, self.broker, self.strategy = deployment_id, broker, strategy
        self.guard, self.recorder, self.market = guard, recorder, market
        self.clock, self.kill_file, self._alert = clock, kill_file, alert
        self._feeds: dict[Contract, _Feed] = {}
        self._orders: dict[int, _Order] = {}
        self._book = _Book()
        self._closing: set[Contract] = set()
        self._cancel_sent: set[int] = set()
        self._close_tries: dict[Contract, int] = {}
        self._stopping: StopReason | None = None
        self._error: str | None = None
        self._connected = True
        self._refs = 0
        self._started: datetime | None = None

    # The loop.

    def run(self) -> Outcome:
        try:
            self._start()
            while True:
                try:
                    if self._step():
                        return Outcome(self._stopping or StopReason.FINISHED, self._book.fills,
                                       self._error)  # fmt: skip
                except KeyboardInterrupt:
                    if self._stopping is not None:
                        raise
                    self._stop(StopReason.CANCELLED, None)
        except KeyboardInterrupt:
            raise
        except Exception as e:  # noqa: BLE001 - any failure ends the run, recorded and alerted
            name = type(e).__name__
            self._write(Stopping(self.clock(), StopReason.ERROR.value, name))
            self.alert(f"deployment {self.deployment_id} ended on an error ({name}); "
                       "positions may be open: check and close them at IBKR")  # fmt: skip
            return Outcome(StopReason.ERROR, self._book.fills, name)

    def _start(self) -> None:
        now = self.clock()
        self._started = now
        for contract in self._contracts_for(now):
            self._subscribe(contract)
        open_ = {c: q for c, q in self.broker.positions().items() if q and c in self._feeds}
        if open_:
            raise LeftoverPositionError(", ".join(sorted(c.key for c in open_)))

    def _step(self) -> bool:
        """One pass. True once the run has ended."""
        for event in self.broker.events(POLL_SECONDS):
            self._on_event(event)
        now = self.clock()
        for contract in self._contracts_for(now):
            if contract not in self._feeds:
                self._subscribe(contract)
        if self._stopping is None:
            self._check(now)
        if self._stopping is None:
            self._watch_bars(now)
            close = self.strategy.on_time(now)
            if isinstance(close, CloseOut):
                self._closing.add(close.contract)
        if self._stopping is None and self._schedule_ended(now):
            self._stop(StopReason.FINISHED, None)
        self._flatten(now)
        return self._stopping is not None and self._flat()

    # Events.

    def _on_event(self, event: Event) -> None:
        self._write(event)
        if isinstance(event, FiveSecondBar):
            self._on_five_seconds(event)
        elif isinstance(event, Execution):
            self._on_execution(event)
        elif isinstance(event, Commission):
            self._book.cash -= event.amount
        elif isinstance(event, OrderUpdate):
            order = self._orders.get(event.order_id)
            if order is not None:
                order.status, order.filled = event.status, event.filled
        elif isinstance(event, Connection):
            if event.connected != self._connected:
                self._connected = event.connected
                self.alert(LOST if not event.connected else "IBKR connection restored")
        elif isinstance(event, BrokerMessage) and event.code in DELAYED_CODES:
            self._fail("DelayedBars")

    def _on_execution(self, e: Execution) -> None:
        order = self._orders.get(e.order_id)
        if order is None:
            raise ValueError("an execution for an order this deployment did not place")
        order.executed += e.quantity
        book = self._book
        book.position[e.contract] = book.position.get(e.contract, 0) + e.quantity
        book.cash -= e.quantity * e.price * self.market.multiplier
        book.mark[e.contract] = e.price
        book.fills += 1

    def _on_five_seconds(self, b: FiveSecondBar) -> None:
        now = self.clock()
        if now - (b.start + BAR) > MAX_LAG:
            self._fail("DelayedBars")
        feed = self._feeds[b.contract]
        feed.last_bar = now
        if feed.first_live is None:
            minute = b.start.replace(second=0, microsecond=0)
            feed.first_live = minute if b.start == minute else minute + MINUTE
        if b.volume is None:
            raise ValueError("a five-second bar without a volume")
        zero = Decimal(0)
        done = feed.builder.add(b.start, b.open or zero, b.high or zero, b.low or zero,
                                b.close or zero, b.volume)  # fmt: skip
        if not feed.rebuilt and b.start >= feed.first_live:
            feed.rebuilt = True
            self._rebuild(b.contract, feed.first_live)
        for bar in done:
            if bar.time >= feed.first_live:
                self._write(bar)
                self._on_minute(bar)

    def _rebuild(self, contract: Contract, first_live: datetime) -> None:
        """Feed the strategy today's minutes before ``first_live`` from history."""
        day = (first_live + MINUTE).astimezone(NY).date()
        start = datetime.combine(day, RANGE_START, NY).astimezone(UTC)
        if self.strategy.contract(day) != contract or first_live <= start:
            return
        if first_live >= datetime.combine(day, CLOSE, NY).astimezone(UTC):
            return
        tick = self.market.tick
        for h in self.broker.minute_history(contract, start, first_live):
            if h.volume != int(h.volume) or h.volume <= 0:
                raise ValueError("a history minute without whole contracts traded")
            bar = HistoryBar(contract.root, contract.month, h.start, to_ticks(h.open, tick),
                             to_ticks(h.high, tick), to_ticks(h.low, tick),
                             to_ticks(h.close, tick), int(h.volume), parts=0)  # fmt: skip
            self._write(bar)
            self._book.mark[contract] = h.close
            order = self.strategy.on_bar(bar)
            if order is not None:
                # Timed when it was due: as the bar that triggered it ended.
                self._write(OrderNotSent(bar.time + MINUTE, order.contract, order.quantity))

    def _on_minute(self, bar: MinuteBar) -> None:
        contract = Contract(bar.root, bar.month)
        self._book.mark[contract] = bar.close * self.market.tick
        now = self.clock()
        if self._stopping is None:
            self._check(now)
        if self._stopping is not None:
            return
        order = self.strategy.on_bar(bar)
        if order is not None:
            self._send(order.contract, order.quantity, now, closing=False)

    # Orders.

    def _send(self, contract: Contract, quantity: int, now: datetime, *, closing: bool) -> None:
        held = self._book.position.get(contract, 0)
        open_ = [GuardOrder(i, o.contract.key, o.pending) for i, o in self._orders.items()
                 if o.pending]  # fmt: skip
        refusal = self.guard.refusal(GuardOrder(-1, contract.key, quantity), held, open_)
        if refusal is None and not self._connected:
            refusal = "runner: not connected to IBKR"
        if refusal is not None:
            self._write(OrderRefused(now, contract, quantity, refusal))
            return
        ref = f"{self.deployment_id}:{self._refs}"
        self._refs += 1
        self._write(OrderRequest(now, ref, contract, quantity))
        order_id = self.broker.place_market(contract, quantity, ref)
        self._write(OrderPlaced(ref, order_id))
        self._orders[order_id] = _Order(contract, quantity, closing)

    def _flatten(self, now: datetime) -> None:
        """Cancel and close in each contract being closed; every contract once stopping."""
        if self._stopping is not None:
            self._closing |= set(self._book.position) | {o.contract for o in self._orders.values()}
        for contract in sorted(self._closing, key=lambda c: c.key):
            live = [(i, o) for i, o in self._orders.items() if o.contract == contract and o.pending]
            if live:
                for order_id, order in live:
                    if not order.done and not order.closing and order_id not in self._cancel_sent:
                        self._cancel_sent.add(order_id)
                        self.broker.cancel(order_id)
                continue
            held = self._book.position.get(contract, 0)
            if held == 0:
                self._closing.discard(contract)
                self._close_tries.pop(contract, None)
                continue
            if not self._connected:
                continue
            tries = self._close_tries.get(contract, 0)
            if tries >= CLOSE_TRIES:
                raise FlattenFailedError(contract.key)
            self._close_tries[contract] = tries + 1
            self._send(contract, -held, now, closing=True)

    def _flat(self) -> bool:
        return not any(self._book.position.values()) and not any(
            o.pending for o in self._orders.values()
        )

    # Checks.

    def _check(self, now: datetime) -> None:
        reason = self.guard.check(now, self._value(), read_kill_time(self.kill_file))
        if reason is not None:
            self._stop(reason, None)

    def _value(self) -> Decimal:
        book = self._book
        marked = sum((q * book.mark[c] for c, q in book.position.items() if q), Decimal(0))
        return book.cash + marked * self.market.multiplier

    def _watch_bars(self, now: datetime) -> None:
        local = now.astimezone(NY)
        contract = self.strategy.contract(local.date())
        if contract is None or not RANGE_START <= local.time() < CLOSE:
            return
        feed = self._feeds.get(contract)
        since = feed.last_bar if feed is not None and feed.last_bar is not None else self._started
        window_open = datetime.combine(local.date(), RANGE_START, NY)
        if since is not None and now - max(since, window_open) > NO_BARS:
            self._fail("NoBars")

    def _schedule_ended(self, now: datetime) -> bool:
        return now.astimezone(NY).date() > max(self.strategy.held)

    def _fail(self, error: str) -> None:
        """An error the book survives: stop and close positions."""
        if self._stopping is None:
            self._stop(StopReason.ERROR, error)

    def _stop(self, reason: StopReason, error: str | None) -> None:
        self._stopping, self._error = reason, error
        if self.guard.stopping is None:
            self.guard.stopping = reason
        self._write(Stopping(self.clock(), reason.value, error))
        if reason is not StopReason.FINISHED:
            self.alert(f"deployment {self.deployment_id} stopping ({reason.value}); "
                       "closing its positions")  # fmt: skip

    # Helpers.

    def _contracts_for(self, now: datetime) -> list[Contract]:
        """Today's contract and the next session's, as the schedule holds them."""
        today = now.astimezone(NY).date()
        days = sorted(d for d in self.strategy.held if d >= today)[:2]
        return sorted({Contract(self.strategy.root, self.strategy.held[d]) for d in days},
                      key=lambda c: c.key)  # fmt: skip

    def _subscribe(self, contract: Contract) -> None:
        self._feeds[contract] = _Feed(MinuteBuilder(contract.root, contract.month,
                                                    self.market.tick))  # fmt: skip
        self.broker.subscribe(contract)

    def alert(self, text: str) -> None:
        self._write(Alert(self.clock(), text))
        self._alert(text)

    def _write(self, entry: Event | MinuteBar | Decision) -> None:
        self.recorder.write(entry)
