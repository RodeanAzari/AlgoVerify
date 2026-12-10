"""The live version of ``engine/algorithms/nq_opening_range``, fed one minute bar at a
time (decision 0052).

Paper and live trading do not run in LEAN, so each traded strategy has a version here.
It decides; it does not fill. The runner sends what it returns to the broker through
the guard, and the broker fills market orders near the next trade, which the backtest
models as the next traded bar's open (decision 0054).

Rules, as in the LEAN algorithm's header. Each regular session not in ``skip``, on the
contract ``held`` names for that session (New York date of the bar's end):
- the opening range is the high and low of the bars ending 09:31 to 09:30 plus
  ``range_minutes`` New York;
- from the next bar up to the bar ending 15:30, the first close above the range high
  buys one contract and the first close below the range low sells one; one entry a
  session;
- at 15:45 any open order in the contract is cancelled and any position closed.

Bars of contracts not held in their session are ignored. Prices are whole ticks, as in
``live/bars.py``.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from live.bars import MinuteBar
from live.broker import Contract

NY = ZoneInfo("America/New_York")
RANGE_START, LAST_ENTRY, CLOSE = time(9, 30), time(15, 30), time(15, 45)
MINUTE = timedelta(minutes=1)


@dataclass(frozen=True)
class Order:
    """A market order to send now."""

    contract: Contract
    quantity: int


@dataclass(frozen=True)
class CloseOut:
    """Cancel every open order in the contract, then close any position in it."""

    contract: Contract


class OpeningRange:
    def __init__(
        self, root: str, held: dict[date, int], skip: set[date], range_minutes: int = 30
    ) -> None:
        if not 0 < range_minutes < 360:
            raise ValueError("the range must end inside the session, before 15:30")
        self.root, self.held, self.skip = root, held, skip
        self.range_end = (datetime.combine(date.min, RANGE_START) + range_minutes * MINUTE).time()
        self._day: date | None = None
        self._high: int | None = None
        self._low: int | None = None
        self._entered = False
        self._last: datetime | None = None
        self._closed: set[date] = set()

    def contract(self, day: date) -> Contract | None:
        """The contract traded in ``day``'s session; None if the session is not traded."""
        if day in self.skip or day not in self.held:
            return None
        return Contract(self.root, self.held[day])

    def on_bar(self, bar: MinuteBar) -> Order | None:
        """Take one completed minute bar; return the order it triggers, if any."""
        end = (bar.time + MINUTE).astimezone(NY)
        day, at = end.date(), end.time()
        held = self.contract(day)
        if held is None or bar.root != held.root or bar.month != held.month:
            return None
        if self._last is not None and bar.time <= self._last:
            raise ValueError("a minute bar out of order or repeated")
        self._last = bar.time
        if day != self._day:
            self._day, self._high, self._low, self._entered = day, None, None, False
        if RANGE_START < at <= self.range_end:
            self._high = bar.high if self._high is None else max(self._high, bar.high)
            self._low = bar.low if self._low is None else min(self._low, bar.low)
            return None
        if self._entered or self._high is None or self._low is None:
            return None
        if not self.range_end < at <= LAST_ENTRY or day in self._closed:
            return None
        if bar.close > self._high:
            side = 1
        elif bar.close < self._low:
            side = -1
        else:
            return None
        self._entered = True
        return Order(held, side)

    def on_time(self, now: datetime) -> CloseOut | None:
        """Call as the clock passes; from 15:45 New York, once a traded session, return
        the close."""
        if now.utcoffset() is None:
            raise ValueError("the clock needs a time zone")
        local = now.astimezone(NY)
        day = local.date()
        held = self.contract(day)
        if held is None or local.time() < CLOSE or day in self._closed:
            return None
        self._closed.add(day)
        return CloseOut(held)
