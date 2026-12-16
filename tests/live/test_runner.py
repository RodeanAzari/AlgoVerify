"""The runner (decision 0052, A4 step 2, piece 5).

Why it matters: the runner is what trades. Fed IBKR's five-second bars, it must make
the trades the backtest makes on the same minutes, or every deployment fails
reconciliation and the owner trades something the gates never tested. Its guard must
stop it and close every position on the kill switch, on the day's loss limit and on
bars it cannot trust, it must never open a position on a book it did not build, and
everything it saw and decided must be on the record before it acts.

The fake broker below plays a day as IBKR would: a five-second bar every five seconds,
traded or not (no prices when not), market orders filled at the open of the contract's
next traded five-second bar, an order's "Filled" status reported before its execution
(as IBKR often does), and a commission after each execution. Each minute bar of a
synthetic NQ snapshot becomes twelve five-second bars with the same open, high, low,
close and volume. The reference fills (``engine/futures_reference.py``, which LEAN
matches fill for fill) are computed on the same minutes.

The record's fsync is replaced by a no-op here, for speed: the tests read the record,
not the disk's durability.
"""

import json
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from engine.futures_reference import early_closes, simulate
from live.bars import MinuteBar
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
from live.config import RiskLimits
from live.guard import Guard
from live.ibkr import BrokerReportError
from live.ledger import StopReason
from live.nq_opening_range import OpeningRange
from live.record import (
    FILE,
    Alert,
    Entry,
    HistoryBar,
    OrderNotSent,
    OrderPlaced,
    OrderRefused,
    OrderRequest,
    Recorder,
    Stopping,
    read_record,
)
from live.runner import Market, Outcome, Runner
from pipeline.marketdata.futures import FuturesTables
from pipeline.marketdata.rolls import SessionsBeforeLastTrade, roll_schedule
from pipeline.marketdata.synthetic_futures import generate

NY = ZoneInfo("America/New_York")
ROOT = "SYN_NQ"
TICK = Decimal("0.25")
MARKET = Market(ROOT, TICK, Decimal(20))
COMMISSION = Decimal("2.25")
FIVE = timedelta(seconds=5)
MINUTE = timedelta(minutes=1)
START, END = date(2024, 2, 26), date(2024, 3, 8)  # across the roll on 5 March
DAY_OPEN, DAY_CLOSE = time(9, 0), time(16, 0)  # the hours the fake plays
LIMITS = RiskLimits(max_position=1, max_daily_loss=100_000, max_open_orders=2)


@pytest.fixture(autouse=True)
def _no_fsync(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("live.record.os.fsync", lambda fd: None)


@pytest.fixture(scope="module")
def tables() -> FuturesTables:
    return synthetic_tables()


def synthetic_tables() -> FuturesTables:
    """SYN_NQ from 23 Feb to 12 Mar 2024, cut to the hours the fake plays."""
    t = generate(np.random.default_rng(1), date(2024, 2, 23), date(2024, 3, 12)).tables
    local = t.bars["time"].dt.tz_convert(NY).dt.time
    bars = t.bars[(local >= DAY_OPEN) & (local < DAY_CLOSE)].reset_index(drop=True)
    return FuturesTables(t.roots, t.sessions, t.contracts, bars)


def strategy(tables: FuturesTables, start: date = START, end: date = END) -> OpeningRange:
    schedule = roll_schedule(tables, ROOT, SessionsBeforeLastTrade(8))
    held = {d.date(): int(m) for d, m in zip(schedule["date"], schedule["month"], strict=True)}
    held = {d: m for d, m in held.items() if start <= d <= end}
    return OpeningRange(ROOT, held, set(early_closes(tables, "CMES")), 30)


def at(day: date, hh: int, mm: int, ss: int = 0) -> datetime:
    return datetime.combine(day, time(hh, mm, ss), NY).astimezone(UTC)


def _price(ticks: int) -> Decimal:
    return ticks * TICK


def five_second_bars(tables: FuturesTables, start: date, end: date) -> list[FiveSecondBar]:
    """Every five seconds from 09:00 to 16:00 New York, for every contract, each minute
    bar split into twelve: open, then to the high, the low and the close."""
    out: list[FiveSecondBar] = []
    by_key = {(int(m), t.to_pydatetime()): (o, h, lo, c, v) for m, t, o, h, lo, c, v in zip(
        tables.bars["month"], tables.bars["time"], tables.bars["open"], tables.bars["high"],
        tables.bars["low"], tables.bars["close"], tables.bars["volume"], strict=True)}  # fmt: skip
    months = sorted({int(m) for m in tables.bars["month"]})
    day = start
    while day <= end:
        if day.weekday() < 5:
            minute = at(day, DAY_OPEN.hour, 0)
            while minute < at(day, DAY_CLOSE.hour, 0):
                for month in months:
                    out += _split(Contract(ROOT, month), minute, by_key.get((month, minute)))
                minute += MINUTE
        day += timedelta(days=1)
    return sorted(out, key=lambda b: (b.start, b.contract.month))


def _split(
    contract: Contract, minute: datetime, bar: tuple[int, int, int, int, int] | None
) -> list[FiveSecondBar]:
    if bar is None:
        return [FiveSecondBar(contract, minute + k * FIVE, None, None, None, None, Decimal(0))
                for k in range(12)]  # fmt: skip
    o, h, lo, c, v = (int(x) for x in bar)
    if v < 12:  # a thin contract: the whole minute in its first five seconds
        first = FiveSecondBar(contract, minute, _price(o), _price(h), _price(lo), _price(c),
                              Decimal(v))  # fmt: skip
        return [first, *_split(contract, minute, None)[1:]]
    points = [o, o, h, lo] + [c] * 9
    out = []
    for k in range(12):
        a, b = points[k], points[k + 1]
        volume = v - 11 if k == 0 else 1
        out.append(FiveSecondBar(contract, minute + k * FIVE, _price(a), _price(max(a, b)),
                                 _price(min(a, b)), _price(b), Decimal(volume)))  # fmt: skip
    return out


@dataclass
class Clock:
    now: datetime

    def __call__(self) -> datetime:
        return self.now


@dataclass
class FakeBroker:
    clock: Clock
    timeline: deque[FiveSecondBar]
    tables: FuturesTables
    held: dict[Contract, int] = field(default_factory=dict)
    subscribed: set[Contract] = field(default_factory=set)
    placed: list[tuple[int, Contract, int, str]] = field(default_factory=list)
    cancelled: list[int] = field(default_factory=list)
    history_asked: list[tuple[Contract, datetime, datetime]] = field(default_factory=list)
    queue: list[Event] = field(default_factory=list)
    waiting: list[tuple[int, Contract, int, datetime]] = field(default_factory=list)
    reject_closes: bool = False
    lag: timedelta = timedelta(0)
    inject: dict[datetime, Callable[[], list[Event]]] = field(default_factory=dict)
    fills: list[tuple[datetime, int, int, Decimal]] = field(default_factory=list)
    record_dir: Path | None = None
    hold_entries: bool = False
    horizon: datetime | None = None

    def subscribe(self, contract: Contract) -> None:
        self.subscribed.add(contract)

    def positions(self) -> dict[Contract, int]:
        return dict(self.held)

    def place_market(self, contract: Contract, quantity: int, ref: str) -> int:
        if self.record_dir is not None:  # the order must be on the record before it is sent
            last = json.loads((self.record_dir / FILE).read_bytes().splitlines()[-1])
            assert (last["kind"], last["ref"], last["quantity"]) == ("order_request", ref,
                                                                      quantity)  # fmt: skip
        order_id = 100 + len(self.placed)
        self.placed.append((order_id, contract, quantity, ref))
        first = len(self.placed) == 1
        if self.reject_closes and not first:
            self.queue.append(OrderUpdate(order_id, "Inactive", 0, abs(quantity)))
        else:
            self.queue.append(OrderUpdate(order_id, "Submitted", 0, abs(quantity)))
            if not (self.hold_entries and first):
                self.waiting.append((order_id, contract, quantity, self.clock.now))
        return order_id

    def cancel(self, order_id: int) -> None:
        self.cancelled.append(order_id)
        if not any(w[0] == order_id for w in self.waiting) and not any(
            f"e{order_id}" == getattr(e, "exec_id", None) for e in self.queue
        ):
            self.queue.append(OrderUpdate(order_id, "Cancelled", 0, 1))
        for w in [w for w in self.waiting if w[0] == order_id]:
            self.waiting.remove(w)
            self.queue.append(OrderUpdate(order_id, "Cancelled", 0, abs(w[2])))

    def minute_history(
        self, contract: Contract, start: datetime, end: datetime
    ) -> list[HistoryMinute]:
        self.history_asked.append((contract, start, end))
        b = self.tables.bars
        rows = b[(b["month"] == contract.month) & (b["time"] >= start) & (b["time"] < end)]
        return [HistoryMinute(contract, t.to_pydatetime(), _price(o), _price(h), _price(lo),
                              _price(c), Decimal(int(v)))
                for t, o, h, lo, c, v in zip(rows["time"], rows["open"], rows["high"],
                                             rows["low"], rows["close"], rows["volume"],
                                             strict=True)]  # fmt: skip

    def drop_unsubscribed(self) -> None:
        while self.timeline and self.timeline[0].contract not in self.subscribed:
            self.timeline.popleft()

    def events(self, timeout: float) -> list[Event]:
        if self.queue:
            ready, self.queue = self.queue, []
            return ready
        self.drop_unsubscribed()
        if self.horizon is not None and self.clock.now > self.horizon:
            raise AssertionError("the run went on past its schedule")
        if not self.timeline:
            self.clock.now += timedelta(hours=1)
            return []
        bar = self.timeline.popleft()
        self.clock.now = max(self.clock.now, bar.start + FIVE + self.lag)
        out: list[Event] = []
        for when in [w for w in self.inject if w <= bar.start]:
            out += self.inject.pop(when)()
        if bar.volume:
            # An order fills on the first trades after it was sent.
            for w in [w for w in self.waiting if w[1] == bar.contract and w[3] <= bar.start]:
                self.waiting.remove(w)
                order_id, contract, quantity, _ = w
                assert bar.open is not None
                exec_id = f"e{order_id}"
                self.fills.append((bar.start, contract.month, quantity, bar.open))
                # The status first; the execution and commission only in the next batch.
                out.append(OrderUpdate(order_id, "Filled", abs(quantity), 0))
                self.queue += [Execution(exec_id, order_id, contract, bar.start, quantity,
                                         bar.open), Commission(exec_id, COMMISSION)]  # fmt: skip
        return [*out, bar]


@dataclass
class Played:
    outcome: Outcome
    entries: list[Entry]
    broker: FakeBroker
    alerts: list[str]


def play(
    tmp_path: Path,
    tables: FuturesTables,
    *,
    begin: datetime | None = None,
    start: date = START,
    end: date = END,
    limits: RiskLimits = LIMITS,
    bars: list[FiveSecondBar] | None = None,
    configure: Callable[[FakeBroker], None] = lambda b: None,
) -> Played:
    begin = begin or at(start, 8, 59)
    clock = Clock(begin)
    feed = bars if bars is not None else five_second_bars(tables, start, end)
    horizon = at(end, 23, 0) + timedelta(days=2)
    broker = FakeBroker(clock, deque(b for b in feed if b.start >= begin), tables,
                        record_dir=tmp_path, horizon=horizon)  # fmt: skip
    configure(broker)
    alerts: list[str] = []
    recorder = Recorder(tmp_path)
    runner = Runner(deployment_id="d1", broker=broker, strategy=strategy(tables, start, end),
                    guard=Guard(limits), recorder=recorder, market=MARKET, clock=clock,
                    kill_file=tmp_path / "kill", alert=alerts.append)  # fmt: skip
    outcome = runner.run()
    recorder.close()
    record = read_record(tmp_path)
    assert not record.partial_end
    return Played(outcome, record.entries, broker, alerts)


def reference(tables: FuturesTables, start: date, end: date) -> list[tuple[datetime, int, int,
                                                                          Decimal]]:  # fmt: skip
    schedule = roll_schedule(tables, ROOT, SessionsBeforeLastTrade(8))
    fills, _ = simulate(tables, ROOT, schedule, start=start, end=end, slippage_ticks=0,
                        commission=COMMISSION)  # fmt: skip
    return [(f.time_utc.to_pydatetime() - MINUTE, f.month, f.quantity, f.price) for f in fills]


def of(entries: list[Entry], kind: type) -> list:  # type: ignore[type-arg]
    return [e for e in entries if type(e) is kind]


# Trading as the backtest does.


def test_trades_as_the_backtest_does_across_the_roll(tmp_path: Path, tables: FuturesTables) -> None:
    played = play(tmp_path, tables)
    expected = reference(tables, START, END)
    assert len(expected) >= 8  # entries and closes on most days, or the test proves little
    assert played.broker.fills == expected
    assert played.outcome == Outcome(StopReason.FINISHED, len(expected), None)
    assert {f[1] for f in expected} == {202403, 202406}  # both sides of the roll traded
    assert played.alerts == []


def test_the_record_holds_every_minute_the_strategy_saw_as_the_snapshot_has_it(
    tmp_path: Path, tables: FuturesTables
) -> None:
    played = play(tmp_path, tables, start=date(2024, 3, 5), end=date(2024, 3, 5))
    seen = of(played.entries, MinuteBar)
    b = tables.bars
    day = b[(b["time"] >= at(date(2024, 3, 5), 9, 0)) & (b["time"] < at(date(2024, 3, 5), 16, 0))]
    day = day[day["month"].isin([c.month for c in played.broker.subscribed])]
    assert [(m.month, m.time, m.open, m.high, m.low, m.close, m.volume) for m in seen] == sorted(
        zip(day["month"], (t.to_pydatetime() for t in day["time"]), day["open"], day["high"],
            day["low"], day["close"], day["volume"], strict=True),
        key=lambda r: (r[1], r[0]),
    )  # fmt: skip
    assert all(m.parts == 12 for m in seen)


def test_each_order_is_on_the_record_before_it_is_sent(
    tmp_path: Path, tables: FuturesTables
) -> None:
    played = play(tmp_path, tables, start=date(2024, 2, 26), end=date(2024, 2, 26))
    requests, placed = of(played.entries, OrderRequest), of(played.entries, OrderPlaced)
    assert [(r.ref, r.contract, r.quantity) for r in requests] == [
        (ref, c, q) for _, c, q, ref in played.broker.placed
    ]
    assert [(p.ref, p.order_id) for p in placed] == [(p[3], p[0]) for p in played.broker.placed]
    for r in requests:  # each request comes before its id, and after the bar that caused it
        i = played.entries.index(r)
        assert played.entries[i + 1] == next(p for p in placed if p.ref == r.ref)


# A late start rebuilds the session.


def _first_entry(tables: FuturesTables, day: date) -> datetime:
    return next(f[0] for f in reference(tables, day, day) if f[2] != 0)


def test_a_late_start_rebuilds_the_range_from_history_and_trades_on(
    tmp_path: Path, tables: FuturesTables
) -> None:
    day = next(d for d in pd.bdate_range(START, END).date if _first_entry(tables, d) >
               at(d, 10, 15))  # fmt: skip
    begin = at(day, 10, 0, 32)  # mid-minute: 10:00 is partial, 10:01 the first whole minute
    played = play(tmp_path, tables, begin=begin, start=day, end=day)
    assert played.broker.history_asked == [(Contract(ROOT, strategy(tables).held[day]),
                                            at(day, 9, 30), at(day, 10, 1))]  # fmt: skip
    rebuilt = of(played.entries, HistoryBar)
    assert rebuilt[0].time == at(day, 9, 30) and rebuilt[-1].time == at(day, 10, 0)
    assert of(played.entries, MinuteBar)[0].time == at(day, 10, 1)
    assert played.broker.fills == reference(tables, day, day)
    assert of(played.entries, OrderNotSent) == []


def test_a_breakout_before_a_late_start_is_not_traded(
    tmp_path: Path, tables: FuturesTables
) -> None:
    day = next(d for d in pd.bdate_range(START, END).date if _first_entry(tables, d) <
               at(d, 12, 0))  # fmt: skip
    played = play(tmp_path, tables, begin=at(day, 13, 0), start=day, end=day)
    assert played.broker.fills == []
    [not_sent] = of(played.entries, OrderNotSent)
    assert not_sent.quantity in (1, -1)
    # Timed when it was due, as its bar ended: the start of the bar the reference fills on.
    assert not_sent.time == _first_entry(tables, day)
    assert played.outcome == Outcome(StopReason.FINISHED, 0, None)


def test_a_start_before_the_range_needs_no_history(tmp_path: Path, tables: FuturesTables) -> None:
    played = play(tmp_path, tables, begin=at(START, 9, 20, 12), start=START, end=START)
    assert played.broker.history_asked == []


# Refusing to start, refusing orders.


def test_a_position_already_open_refuses_to_start(tmp_path: Path, tables: FuturesTables) -> None:
    def leftover(b: FakeBroker) -> None:
        b.held = {Contract(ROOT, 202403): -1}

    played = play(tmp_path, tables, start=START, end=START, configure=leftover)
    assert played.outcome == Outcome(StopReason.ERROR, 0, "LeftoverPositionError")
    assert played.broker.placed == []
    assert "check and close them at IBKR" in played.alerts[0]


def test_a_position_elsewhere_does_not_stop_it(tmp_path: Path, tables: FuturesTables) -> None:
    def elsewhere(b: FakeBroker) -> None:
        b.held = {Contract("ES", 202403): 2}

    played = play(tmp_path, tables, start=START, end=START, configure=elsewhere)
    assert played.outcome.reason is StopReason.FINISHED


def test_no_order_goes_out_while_the_connection_is_lost(
    tmp_path: Path, tables: FuturesTables
) -> None:
    day = START

    def lose(b: FakeBroker) -> None:
        b.inject[at(day, 9, 45)] = lambda: [BrokerMessage(1100, "lost", None),
                                            Connection(connected=False)]  # fmt: skip

    played = play(tmp_path, tables, start=day, end=day, configure=lose)
    assert played.broker.placed == []
    [refused] = of(played.entries, OrderRefused)
    assert refused.reason == "runner: not connected to IBKR"
    assert played.alerts[0].startswith("IBKR connection lost")


# Stopping: kill switch, loss limit, untrusted bars, Ctrl-C.


def _entered_day(tables: FuturesTables) -> tuple[date, datetime]:
    for d in pd.bdate_range(START, END).date:
        fills = reference(tables, d, d)
        if fills and fills[0][0] < at(d, 14, 0):
            return d, fills[0][0]
    raise AssertionError("no early entry in the test data")


def test_the_kill_switch_closes_the_position_and_ends_the_run(
    tmp_path: Path, tables: FuturesTables
) -> None:
    day, entry = _entered_day(tables)
    kill_at = entry + timedelta(minutes=10)
    (tmp_path / "kill").write_text(kill_at.isoformat())
    played = play(tmp_path, tables, start=day, end=day)
    assert played.outcome == Outcome(StopReason.KILL_SWITCH, 2, None)
    (t1, _, q1, _), (t2, _, q2, _) = played.broker.fills
    assert q1 == -q2 and t1 == entry and kill_at <= t2 < kill_at + MINUTE
    [stop] = of(played.entries, Stopping)
    assert stop.reason == "kill_switch"
    assert "stopping (kill_switch)" in played.alerts[0]


def test_an_unreadable_kill_file_stops_at_once(tmp_path: Path, tables: FuturesTables) -> None:
    (tmp_path / "kill").write_text("tomorrow")
    played = play(tmp_path, tables, start=START, end=START)
    assert played.outcome == Outcome(StopReason.KILL_SWITCH, 0, None)
    assert played.broker.placed == []


def test_the_days_loss_limit_flattens_and_stops(tmp_path: Path, tables: FuturesTables) -> None:
    day, entry = _entered_day(tables)
    # A $1 limit: the entry's commission alone ($2.25) breaches it at the next check.
    limits = RiskLimits(max_position=1, max_daily_loss=1, max_open_orders=2)
    played = play(tmp_path, tables, start=day, end=day, limits=limits)
    assert played.outcome == Outcome(StopReason.RISK_BREACH, 2, None)
    (t1, _, q1, _), (t2, _, q2, _) = played.broker.fills
    assert t1 == entry and q2 == -q1 and t2 - t1 <= timedelta(seconds=10)


def test_delayed_bars_stop_it(tmp_path: Path, tables: FuturesTables) -> None:
    def late(b: FakeBroker) -> None:
        b.lag = timedelta(minutes=2, seconds=1)

    played = play(tmp_path, tables, start=START, end=START, configure=late)
    assert played.outcome == Outcome(StopReason.ERROR, 0, "DelayedBars")
    assert played.broker.placed == []


def test_two_minutes_of_lag_is_still_real_time(tmp_path: Path, tables: FuturesTables) -> None:
    def late(b: FakeBroker) -> None:
        b.lag = timedelta(minutes=2)

    played = play(tmp_path, tables, start=START, end=START, configure=late)
    assert played.outcome.error is None


def test_ibkr_saying_it_shows_delayed_data_stops_it(tmp_path: Path, tables: FuturesTables) -> None:
    def delayed(b: FakeBroker) -> None:
        b.inject[at(START, 9, 5)] = lambda: [BrokerMessage(10167, "delayed", None)]

    played = play(tmp_path, tables, start=START, end=START, configure=delayed)
    assert played.outcome == Outcome(StopReason.ERROR, 0, "DelayedBars")


def test_no_bars_in_the_trading_window_stops_it_and_closes(
    tmp_path: Path, tables: FuturesTables
) -> None:
    day, entry = _entered_day(tables)
    cut = entry + timedelta(minutes=5)
    feed = [b for b in five_second_bars(tables, day, day) if b.start < cut]

    class Silent(FakeBroker):
        def events(self, timeout: float) -> list[Event]:
            # Once the feed ends, the clock runs on a second at a time, while the
            # broker still fills orders.
            self.drop_unsubscribed()
            if not self.timeline and not self.queue:
                self.clock.now += timedelta(seconds=1)
                if self.waiting and self.clock.now > cut + timedelta(minutes=3):
                    order_id, contract, quantity, _ = self.waiting.pop()
                    self.fills.append((self.clock.now, contract.month, quantity, Decimal(1)))
                    return [OrderUpdate(order_id, "Filled", 1, 0),
                            Execution("x", order_id, contract, self.clock.now, quantity,
                                      Decimal(1))]  # fmt: skip
                return []
            return super().events(timeout)

    clock = Clock(at(day, 8, 59))
    broker = Silent(clock, deque(feed), tables)
    alerts: list[str] = []
    recorder = Recorder(tmp_path)
    outcome = Runner(deployment_id="d1", broker=broker, strategy=strategy(tables, day, day),
                     guard=Guard(LIMITS), recorder=recorder, market=MARKET, clock=clock,
                     kill_file=tmp_path / "kill", alert=alerts.append).run()  # fmt: skip
    assert outcome == Outcome(StopReason.ERROR, 2, "NoBars")
    stop = of(read_record(tmp_path).entries, Stopping)[0]
    last_bar_at = feed[-1].start + FIVE
    assert timedelta(minutes=1) < stop.time - last_bar_at <= timedelta(minutes=1, seconds=1)


def test_ctrl_c_closes_and_ends_cancelled(tmp_path: Path, tables: FuturesTables) -> None:
    day, entry = _entered_day(tables)

    def interrupt(b: FakeBroker) -> None:
        def raise_() -> list[Event]:
            raise KeyboardInterrupt

        b.inject[entry + timedelta(minutes=3)] = raise_

    played = play(tmp_path, tables, start=day, end=day, configure=interrupt)
    assert played.outcome == Outcome(StopReason.CANCELLED, 2, None)


def test_an_entry_still_open_at_the_close_is_cancelled_not_closed(
    tmp_path: Path, tables: FuturesTables
) -> None:
    day, _ = _entered_day(tables)

    def hold(b: FakeBroker) -> None:
        b.hold_entries = True

    played = play(tmp_path, tables, start=day, end=day, configure=hold)
    [(entry_id, *_)] = played.broker.placed  # no order to close a position never opened
    assert played.broker.cancelled == [entry_id]
    assert played.outcome == Outcome(StopReason.FINISHED, 0, None)


# Failures that end the run at once.


def test_a_position_the_broker_will_not_close_ends_it_with_an_alert(
    tmp_path: Path, tables: FuturesTables
) -> None:
    day, _ = _entered_day(tables)

    def reject(b: FakeBroker) -> None:
        b.reject_closes = True

    played = play(tmp_path, tables, start=day, end=day, configure=reject)
    assert played.outcome == Outcome(StopReason.ERROR, 1, "FlattenFailedError")
    assert len(played.broker.placed) == 1 + 3  # the entry and three tries to close
    assert "positions may be open" in played.alerts[-1]


def test_a_report_that_cannot_be_read_ends_it_at_once(
    tmp_path: Path, tables: FuturesTables
) -> None:
    def broken(b: FakeBroker) -> None:
        def raise_() -> list[Event]:
            raise BrokerReportError("unreadable")

        b.inject[at(START, 10, 0)] = raise_

    played = play(tmp_path, tables, start=START, end=START, configure=broken)
    assert played.outcome == Outcome(StopReason.ERROR, 0, "BrokerReportError")
    assert of(played.entries, Alert)[-1].text == played.alerts[-1]


def test_an_execution_for_an_order_not_placed_here_ends_it(
    tmp_path: Path, tables: FuturesTables
) -> None:
    def stray(b: FakeBroker) -> None:
        b.inject[at(START, 10, 0)] = lambda: [Execution("z", 999, Contract(ROOT, 202403),
                                              at(START, 10, 0), 1, Decimal(1))]  # fmt: skip

    played = play(tmp_path, tables, start=START, end=START, configure=stray)
    assert played.outcome == Outcome(StopReason.ERROR, 0, "ValueError")
