"""The live roll schedule (decision 0052, A4 step 2, piece 5).

Why it matters: the live version trades the contract this names. If it named a
different contract from the backtest's roll schedule on any day, paper trading would
trade something the gates never tested, and reconciliation would fail on every roll.
So it must agree with ``roll_schedule`` on a snapshot, and with the roll dates worked
out by hand from the exchange's calendar.
"""

from datetime import date

import numpy as np
import pytest

from engine.futures_reference import early_closes
from live.schedule import LISTINGS, live_schedule, third_friday
from pipeline.marketdata.rolls import SessionsBeforeLastTrade, roll_schedule
from pipeline.marketdata.synthetic_futures import generate

RULE = SessionsBeforeLastTrade(8)


def test_third_fridays_from_the_calendar() -> None:
    assert third_friday(2024, 3) == date(2024, 3, 15)  # 1 March 2024 was a Friday
    assert third_friday(2026, 12) == date(2026, 12, 18)  # 1 December 2026 was a Tuesday
    assert third_friday(2025, 6) == date(2025, 6, 20)  # 1 June 2025 was a Sunday
    assert third_friday(2027, 1) == date(2027, 1, 15)  # 1 January 2027 is a Friday


def test_the_roll_worked_by_hand() -> None:
    # NQ March 2024's last trade is Friday 15 March. Eight CME sessions after a day,
    # up to and including the 15th, leave March held; 4 March is the last such day
    # (5, 6, 7, 8, 11, 12, 13, 14, 15 are nine), so June is held from 5 March.
    s = live_schedule("NQ", date(2024, 2, 26), date(2024, 3, 8), RULE)
    assert s.held[date(2024, 3, 4)] == 202403
    assert s.held[date(2024, 3, 5)] == 202406
    assert date(2024, 3, 2) not in s.held  # a Saturday is no session
    # December 2026 (last trade 18 December) rolls to March 2027 eight sessions before.
    s = live_schedule("NQ", date(2026, 12, 1), date(2026, 12, 18), RULE)
    assert s.held[date(2026, 12, 7)] == 202612
    assert s.held[date(2026, 12, 8)] == 202703


def test_agrees_with_the_backtest_schedule_on_a_snapshot() -> None:
    start, end = date(2024, 2, 12), date(2024, 12, 31)
    tables = generate(np.random.default_rng(1), start, end).tables
    expected = roll_schedule(tables, "SYN_NQ", RULE)
    s = live_schedule("NQ", start, end, RULE)
    assert s.held == {d.date(): int(m) for d, m in zip(expected["date"], expected["month"],
                                                         strict=True)}  # fmt: skip
    assert s.skip == set(early_closes(tables, "CMES"))
    # CME Globex trades US holidays with an early halt; the calendar has them as early
    # closes, so they are skipped.
    assert date(2024, 7, 4) in s.skip
    assert date(2024, 11, 28) in s.skip


def test_mnq_lists_and_rolls_as_nq_does_at_two_dollars_a_point() -> None:
    # CME: MNQ lists March, June, September and December, last trade the third Friday,
    # as NQ; a point is $2 (NQ $20), a tick 0.25.
    assert (LISTINGS["MNQ"].multiplier, LISTINGS["NQ"].multiplier) == ("2", "20")
    assert LISTINGS["MNQ"].tick_size == LISTINGS["NQ"].tick_size == "0.25"
    start, end = date(2026, 12, 1), date(2027, 12, 31)
    assert live_schedule("MNQ", start, end, RULE) == live_schedule("NQ", start, end, RULE)


def test_holidays_are_not_sessions() -> None:
    s = live_schedule("NQ", date(2024, 12, 23), date(2024, 12, 27), RULE)
    assert date(2024, 12, 25) not in s.held


def test_bad_requests_are_refused() -> None:
    with pytest.raises(ValueError, match="no listing"):
        live_schedule("ES", date(2024, 3, 1), date(2024, 3, 8), RULE)
    with pytest.raises(ValueError, match="ends before"):
        live_schedule("NQ", date(2024, 3, 8), date(2024, 3, 1), RULE)
    with pytest.raises(ValueError, match="no CMES session"):
        live_schedule("NQ", date(2024, 3, 2), date(2024, 3, 3), RULE)
