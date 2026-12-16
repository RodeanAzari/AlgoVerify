"""Minute bars from IBKR's five-second bars, in the snapshot's form (decision 0052).

IBKR streams trade bars every five seconds (``reqRealTimeBars``). The gates and the
LEAN rerun read one-minute trade bars whose time is the UTC start of the minute and
whose prices are whole ticks (``pipeline/marketdata/futures.py``), so live bars are
built the same way:

- A minute's bar is complete when its last five-second bar (starting at :55) arrives,
  or, if that one never comes, when the first five-second bar of a later minute does.
  So the strategy sees a minute as it ends, as in the backtest, not five seconds late.
- A five-second bar with no volume had no trades and adds nothing. A minute with no
  trades has no bar, as in the snapshot: gaps stay gaps.
- Each minute bar says how many five-second bars it was built from (``parts``, 12 when
  none was missed), so a gap in the feed is on the record, never hidden.
- A price off the tick grid, a bar out of order or repeated, or a naive time is an
  error: nothing is rounded or skipped silently.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

Price = Decimal | float
LAST_SECOND = 55  # the start of a minute's last five-second bar


@dataclass(frozen=True)
class MinuteBar:
    root: str
    month: int  # contract month, e.g. 202603
    time: datetime  # UTC start of the minute
    open: int  # prices in ticks
    high: int
    low: int
    close: int
    volume: int
    parts: int  # five-second bars received in the minute, traded or not


def to_ticks(price: Price, tick: Decimal) -> int:
    """``price`` as a whole number of ticks; raises if it is off the grid."""
    exact = Decimal(str(price)) / tick
    if exact != exact.to_integral_value():
        raise ValueError(f"a price off the {tick} tick grid")
    return int(exact)


@dataclass
class _Minute:
    start: datetime
    parts: int = 0
    open: int | None = None
    high: int = 0
    low: int = 0
    close: int = 0
    volume: int = 0


class MinuteBuilder:
    """Builds one contract's minute bars from its five-second bars, in order."""

    def __init__(self, root: str, month: int, tick: Decimal) -> None:
        self.root, self.month, self.tick = root, month, tick
        self._minute: _Minute | None = None
        self._last: datetime | None = None

    def add(
        self,
        start: datetime,
        open_: Price,
        high: Price,
        low: Price,
        close: Price,
        volume: Price,
    ) -> list[MinuteBar]:
        """Take one five-second bar (``start`` is its UTC start); return the minute bars it
        completes, oldest first: none, one, or two when a minute's last bar was missed and
        this is the last bar of the next."""
        if start.utcoffset() != timedelta(0):
            raise ValueError("five-second bars need UTC times")
        if self._last is not None and start <= self._last:
            raise ValueError("a five-second bar out of order or repeated")
        if start.second % 5 or start.microsecond:
            raise ValueError("a five-second bar not on a five-second boundary")
        if volume != int(volume):
            raise ValueError("a five-second bar with part of a contract traded")
        traded = volume > 0
        if traded:
            o, h, lo, c = (to_ticks(p, self.tick) for p in (open_, high, low, close))
            if not lo <= min(o, c) <= max(o, c) <= h:
                raise ValueError("a five-second bar whose high and low do not hold its prices")
        # Checked: from here on nothing raises, so a bad bar changes nothing.
        self._last = start
        minute_start = start.replace(second=0)
        done: list[MinuteBar] = []
        if self._minute is not None and minute_start != self._minute.start:
            done += self._finish(self._minute)
            self._minute = None
        if self._minute is None:
            self._minute = _Minute(minute_start)
        m = self._minute
        m.parts += 1
        if traded:
            if m.open is None:
                m.open, m.high, m.low = o, h, lo
            m.high, m.low, m.close = max(m.high, h), min(m.low, lo), c
            m.volume += int(volume)
        if start.second == LAST_SECOND:
            done += self._finish(m)
            self._minute = None
        return done

    def _finish(self, m: _Minute) -> list[MinuteBar]:
        if m.open is None:
            return []  # no trades in the minute: no bar
        return [MinuteBar(self.root, self.month, m.start, m.open, m.high, m.low, m.close,
                          m.volume, m.parts)]  # fmt: skip
