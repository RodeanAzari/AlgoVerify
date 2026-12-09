"""The Python risk guard (decisions 0051 and 0052).

Why it matters: paper and live trading no longer run in LEAN, so this guard is the only
thing between a strategy and the broker. It must refuse an order beyond a limit before
it is sent, always let a position be reduced so it can flatten, stop at a day's loss of
the limit or more measured from the CME session's open, and stop on the kill switch,
treating a kill file it cannot read as a kill.

The numbers repeat the hand-worked cases LEAN's guard was tested on (decision 0051):
NQ at $20 a point, 1 tick (0.25) of slippage, $2.25 a contract, $1,000,000 to start.
"""

from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from live.config import RiskLimits
from live.guard import Guard, Order, read_kill_time
from live.ledger import StopReason

NQ = "NQM4"
START = Decimal(1_000_000)
OPEN = datetime(2024, 3, 5, 14, 30, tzinfo=UTC)  # 09:30 New York (EST)


def _guard(position: int = 1, loss: int = 1000, orders: int = 2) -> Guard:
    return Guard(RiskLimits(max_position=position, max_daily_loss=loss, max_open_orders=orders))


def _at(hh_mm: str, day: int = 5) -> datetime:
    """A New York wall time on 2024-03-0<day>, as UTC (EST, five hours behind)."""
    h, m = map(int, hh_mm.split(":"))
    return datetime(2024, 3, day, h, m, tzinfo=timezone(timedelta(hours=-5))).astimezone(UTC)


# Orders: the order plan LEAN's guard was tested on, with limits of 1 contract and 2 open orders.


def test_a_buy_beyond_the_position_limit_is_refused() -> None:
    # Holding 1, buying 1 more would hold 2.
    assert _guard().refusal(Order(2, NQ, 1), held=1, open_orders=[]) == (
        "guard: position beyond 1 contracts"
    )


def test_a_first_buy_within_the_limit_is_allowed() -> None:
    assert _guard().refusal(Order(1, NQ, 1), held=0, open_orders=[]) is None


def test_open_orders_count_towards_the_position() -> None:
    # Flat, with a buy of 1 still open: a second buy of 1 would hold 2 if both filled.
    pending = [Order(1, NQ, 1)]
    assert _guard(orders=5).refusal(Order(2, NQ, 1), held=0, open_orders=pending) == (
        "guard: position beyond 1 contracts"
    )


def test_open_orders_in_another_contract_do_not_count() -> None:
    pending = [Order(1, "NQU4", 1)]
    assert _guard(orders=5).refusal(Order(2, NQ, 1), held=0, open_orders=pending) is None


def test_the_order_plan_from_decision_0051() -> None:
    # Holding 1 after 10:00.
    #   10:02 sell 1 -> allowed: it reduces
    #   10:03 sell 1 -> allowed: if both fill, short 1, within the limit (does not reduce:
    #                   the 10:02 sell already takes exposure to 0)
    #   10:04 sell 1 -> refused: exposure is -1, so it does not reduce, and 2 are open
    guard = _guard()
    assert guard.refusal(Order(3, NQ, -1), held=1, open_orders=[]) is None
    assert guard.refusal(Order(4, NQ, -1), held=1, open_orders=[Order(3, NQ, -1)]) is None
    both = [Order(3, NQ, -1), Order(4, NQ, -1)]
    assert guard.refusal(Order(5, NQ, -1), held=1, open_orders=both) == (
        "guard: more than 2 open orders"
    )


def test_the_open_order_limit_is_reached_not_passed() -> None:
    # Limit 2: with one open, a second is the second; with two open, a third is refused.
    guard = _guard(position=10)
    assert guard.refusal(Order(2, NQ, 1), held=0, open_orders=[Order(1, NQ, 1)]) is None
    two = [Order(1, NQ, 1), Order(2, NQ, 1)]
    assert guard.refusal(Order(3, NQ, 1), held=0, open_orders=two) == (
        "guard: more than 2 open orders"
    )


def test_the_order_being_checked_is_not_counted_twice() -> None:
    # A broker may already list the order being checked as open.
    assert _guard().refusal(Order(1, NQ, 1), held=0, open_orders=[Order(1, NQ, 1)]) is None


def test_reducing_is_allowed_beyond_every_limit() -> None:
    # Limits of 1 contract and 1 open order, already broken by a position of 3 (a limit
    # lowered under a running deployment): selling 2 of the 3 is still allowed.
    guard = _guard(position=1, orders=1)
    assert guard.refusal(Order(9, NQ, -2), held=3, open_orders=[Order(8, "NQU4", 1)]) is None


def test_selling_more_than_held_is_not_reducing() -> None:
    # Holding 1, selling 3 leaves short 2: beyond the limit, so refused.
    assert _guard().refusal(Order(1, NQ, -3), held=1, open_orders=[]) == (
        "guard: position beyond 1 contracts"
    )


def test_a_short_beyond_the_limit_is_refused() -> None:
    assert _guard().refusal(Order(1, NQ, -1), held=-1, open_orders=[]) == (
        "guard: position beyond 1 contracts"
    )


def test_an_order_for_no_contracts_is_refused() -> None:
    assert _guard().refusal(Order(1, NQ, 0), held=1, open_orders=[]) == (
        "guard: an order for no contracts"
    )


# The day's loss.


def test_a_loss_below_the_limit_does_nothing_and_at_the_limit_stops() -> None:
    # Bought at 17002.25 ($2.25 paid). At 11:48 the close is 16992.50: a loss of
    # 9.75 x $20 + $2.25 = $197.25. At 11:49 it is 16992.25: $202.25, past the $200 limit.
    guard = _guard(loss=200)
    assert guard.check(_at("09:31"), START, None) is None
    assert guard.check(_at("11:48"), START - Decimal("197.25"), None) is None
    assert guard.check(_at("11:49"), START - Decimal("202.25"), None) is StopReason.RISK_BREACH


def test_a_loss_of_exactly_the_limit_stops() -> None:
    guard = _guard(loss=200)
    guard.check(_at("09:31"), START, None)
    assert guard.check(_at("10:00"), START - Decimal("199.99"), None) is None
    assert guard.check(_at("10:01"), START - Decimal(200), None) is StopReason.RISK_BREACH


def test_a_gain_never_stops() -> None:
    guard = _guard(loss=200)
    guard.check(_at("09:31"), START, None)
    assert guard.check(_at("10:00"), START + Decimal(5000), None) is None


def test_the_loss_is_measured_from_the_sessions_first_value_not_the_days_best() -> None:
    # Up $500 then back to $250 below the start: a loss of $250 from the start, not $750
    # from the high, so a $300 limit is not reached.
    guard = _guard(loss=300)
    guard.check(_at("09:31"), START, None)
    guard.check(_at("10:00"), START + Decimal(500), None)
    assert guard.check(_at("11:00"), START - Decimal(250), None) is None


def test_a_new_session_starts_at_18_00_new_york() -> None:
    # Limit $300. At 17:59 on the 5th the day is $250 down: no stop. At 18:00 the next
    # session begins and its value becomes the new start, so a further $250 fall by 18:30
    # is $250 for that session, not $500, and does not stop.
    guard = _guard(loss=300)
    guard.check(_at("09:31"), START, None)
    assert guard.check(_at("17:59"), START - Decimal(250), None) is None
    assert guard.check(_at("18:00"), START - Decimal(250), None) is None
    assert guard.check(_at("18:30"), START - Decimal(500), None) is None
    assert guard.check(_at("18:31"), START - Decimal(550), None) is StopReason.RISK_BREACH


def test_17_59_belongs_to_the_session_that_began_the_evening_before() -> None:
    # Session start fixed at 18:00 on the 4th; a $350 fall by 17:59 on the 5th stops.
    guard = _guard(loss=300)
    guard.check(_at("18:00", day=4), START, None)
    assert guard.check(_at("17:59"), START - Decimal(350), None) is StopReason.RISK_BREACH


def test_the_session_boundary_follows_new_york_summer_time() -> None:
    # 18:00 New York in July is 22:00 UTC (EDT), not 23:00.
    guard = _guard(loss=300)
    guard.check(datetime(2024, 7, 9, 21, 59, tzinfo=UTC), START, None)
    guard.check(datetime(2024, 7, 9, 22, 0, tzinfo=UTC), START - Decimal(250), None)
    assert guard.check(datetime(2024, 7, 9, 22, 1, tzinfo=UTC), START - Decimal(500), None) is None


def test_a_naive_time_is_an_error() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        _guard().check(datetime(2024, 3, 5, 15), START, None)


# The kill switch and stopping.


def test_the_kill_switch_stops_once_the_clock_reaches_its_time() -> None:
    guard, kill = _guard(), _at("11:00")
    assert guard.check(_at("10:59"), START, kill) is None
    assert guard.check(_at("11:00"), START, kill) is StopReason.KILL_SWITCH


def test_once_stopping_the_reason_holds_and_only_reductions_pass() -> None:
    guard = _guard(loss=200)
    guard.check(_at("09:31"), START, None)
    guard.check(_at("11:49"), START - Decimal("202.25"), None)
    assert guard.check(_at("11:50"), START, _at("11:00")) is StopReason.RISK_BREACH
    assert guard.refusal(Order(7, NQ, -1), held=1, open_orders=[]) is None
    assert guard.refusal(Order(8, NQ, 1), held=0, open_orders=[]) == (
        "guard: stopping (risk_breach); only orders that reduce a position"
    )


def test_a_kill_file_holds_a_utc_time(tmp_path: Path) -> None:
    kill = tmp_path / "kill"
    assert read_kill_time(kill) is None
    kill.write_text("2024-03-05T16:00:00+00:00\n")
    assert read_kill_time(kill) == datetime(2024, 3, 5, 16, tzinfo=UTC)
    kill.write_text("2024-03-05T11:00:00-05:00")
    assert read_kill_time(kill) == datetime(2024, 3, 5, 16, tzinfo=UTC)
    kill.write_text("2024-03-05T16:00:00Z")
    assert read_kill_time(kill) == datetime(2024, 3, 5, 16, tzinfo=UTC)


@pytest.mark.parametrize("content", [b"", b"tomorrow", b"2024-03-05T16:00:00", b"\xff\xfe"])
def test_a_kill_file_that_cannot_be_read_as_a_utc_time_kills_now(
    tmp_path: Path, content: bytes
) -> None:
    kill = tmp_path / "kill"
    kill.write_bytes(content)
    when = read_kill_time(kill)
    assert when is not None and when <= OPEN
    assert _guard().check(OPEN, START, when) is StopReason.KILL_SWITCH


def test_a_kill_path_that_is_not_a_file_kills_now(tmp_path: Path) -> None:
    (tmp_path / "kill").mkdir()
    assert _guard().check(OPEN, START, read_kill_time(tmp_path / "kill")) is StopReason.KILL_SWITCH
