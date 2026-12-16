"""Minute bars from IBKR's five-second bars (decision 0052).

Why it matters: reconciliation reruns LEAN on the bars recorded while trading, so the
recorded bars must be what the snapshot would hold for the same trades: the UTC start
of the minute, prices in whole ticks, no bar for a minute with no trades. A gap in the
feed must show in the record, and bad input must stop the feed loudly without losing a
bar that was already complete.

NQ's tick is 0.25, so 17002.25 is 68009 ticks.
"""

from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from live.bars import MinuteBar, MinuteBuilder, to_ticks

TICK = Decimal("0.25")
T0 = datetime(2024, 3, 5, 14, 30, tzinfo=UTC)


def _builder() -> MinuteBuilder:
    return MinuteBuilder("NQ", 202406, TICK)


def _five(n: int) -> datetime:
    return T0 + timedelta(seconds=5 * n)


def test_prices_become_ticks() -> None:
    assert to_ticks(17002.25, TICK) == 68009
    assert to_ticks(Decimal("17002.00"), TICK) == 68008
    with pytest.raises(ValueError, match=r"off the 0\.25 tick grid"):
        to_ticks(17002.1, TICK)


def test_a_full_minute_is_one_bar_as_its_last_five_seconds_arrive() -> None:
    # Twelve five-second bars from 14:30:00. Open is the first bar's open (17000.00),
    # high the highest high (17003.00 at :25), low the lowest low (16998.50 at :40),
    # close the last bar's close (17001.75), volume the sum (12 x 3 = 36). The bar
    # starting 14:30:55 ends the minute, so it completes the minute bar at once.
    b = _builder()
    for n in range(11):
        high = 17003.00 if n == 5 else 17002.00
        low = 16998.50 if n == 8 else 16999.50
        assert b.add(_five(n), 17000.00, high, low, 17000.50, 3) == []
    done = b.add(_five(11), 17000.00, 17002.00, 16999.50, 17001.75, 3)
    assert done == [MinuteBar("NQ", 202406, T0, open=68000, high=68012, low=67994,
                              close=68007, volume=36, parts=12)]  # fmt: skip
    # The next minute starts afresh: nothing is repeated.
    assert b.add(_five(12), 17001.75, 17002.00, 17001.50, 17002.00, 1) == []


def test_a_missed_last_bar_and_a_lone_last_bar_complete_two_minutes_at_once() -> None:
    # 14:30 gets only its first bar; 14:31 only its last (14:31:55), which ends both.
    b = _builder()
    b.add(_five(0), 17000.00, 17000.00, 17000.00, 17000.00, 1)
    done = b.add(_five(23), 17001.00, 17001.00, 17001.00, 17001.00, 2)
    assert done == [
        MinuteBar("NQ", 202406, T0, 68000, 68000, 68000, 68000, 1, parts=1),
        MinuteBar("NQ", 202406, T0 + timedelta(minutes=1), 68004, 68004, 68004, 68004, 2, parts=1),
    ]


def test_bars_with_no_volume_add_nothing_but_are_counted() -> None:
    # IBKR may send untraded bars with prices that mean nothing (here 0.1, off the grid);
    # they must not move the bar or raise.
    b = _builder()
    b.add(_five(0), 0.1, 0.1, 0.1, 0.1, 0)
    b.add(_five(1), 17000.25, 17000.50, 17000.00, 17000.25, 2)
    b.add(_five(2), 0.1, 0.1, 0.1, 0.1, 0)
    done = b.add(_five(12), 17000.00, 17000.00, 17000.00, 17000.00, 1)
    assert done == [MinuteBar("NQ", 202406, T0, 68001, 68002, 68000, 68001, 2, parts=3)]


def test_a_minute_with_no_trades_has_no_bar() -> None:
    b = _builder()
    for n in range(12):
        b.add(_five(n), 0, 0, 0, 0, 0)
    assert b.add(_five(12), 17000.00, 17000.00, 17000.00, 17000.00, 1) == []
    [nxt] = b.add(_five(24), 17000.00, 17000.00, 17000.00, 17000.00, 1)
    assert nxt.time == T0 + timedelta(minutes=1) and nxt.volume == 1


def test_a_gap_in_the_feed_shows_in_parts_and_a_missing_minute_stays_missing() -> None:
    # Only 4 of 14:30's twelve bars arrive, then nothing until 14:33.
    b = _builder()
    for n in (0, 1, 2, 7):
        b.add(_five(n), 17000.00, 17000.00, 17000.00, 17000.00, 1)
    [done] = b.add(_five(36), 17001.00, 17001.00, 17001.00, 17001.00, 1)
    assert done.time == T0 and done.parts == 4 and done.volume == 4
    [later] = b.add(_five(48), 17001.00, 17001.00, 17001.00, 17001.00, 1)
    assert later.time == T0 + timedelta(minutes=3)


def test_a_bad_bar_changes_nothing_and_loses_no_finished_minute() -> None:
    # 14:30 has one trade. The first bar of 14:31 is off the grid: it raises, and the
    # 14:30 bar is still returned by the next good bar.
    b = _builder()
    b.add(_five(0), 17000.00, 17000.00, 17000.00, 17000.00, 1)
    with pytest.raises(ValueError, match="tick grid"):
        b.add(_five(12), 17000.10, 17000.10, 17000.10, 17000.10, 1)
    done = b.add(_five(12), 17000.25, 17000.25, 17000.25, 17000.25, 1)
    assert done == [MinuteBar("NQ", 202406, T0, 68000, 68000, 68000, 68000, 1, parts=1)]


@pytest.mark.parametrize(
    ("start", "prices", "volume", "message"),
    [
        (datetime(2024, 3, 5, 14, 30), (17000.0,) * 4, 1, "UTC times"),
        (datetime(2024, 3, 5, 9, 30, tzinfo=timezone(timedelta(hours=-5))), (17000.0,) * 4, 1,
         "UTC times"),
        (T0 + timedelta(seconds=3), (17000.0,) * 4, 1, "five-second boundary"),
        (T0, (17000.0,) * 4, 1.5, "part of a contract"),
        (T0, (17000.0, 17000.0, 17000.0, 17001.0), 1, "high and low"),
        (T0, (17000.0, 17000.0, 17000.5, 17000.5), 1, "high and low"),
    ],
)  # fmt: skip
def test_bad_five_second_bars_are_refused(
    start: datetime, prices: tuple[float, float, float, float], volume: float, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        _builder().add(start, *prices, volume)


@pytest.mark.parametrize("again", [0, -1])
def test_a_repeated_or_earlier_bar_is_refused(again: int) -> None:
    b = _builder()
    b.add(_five(1), 17000.0, 17000.0, 17000.0, 17000.0, 1)
    with pytest.raises(ValueError, match="out of order or repeated"):
        b.add(_five(1 + again), 17000.0, 17000.0, 17000.0, 17000.0, 1)
