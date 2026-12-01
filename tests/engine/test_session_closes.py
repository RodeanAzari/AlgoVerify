"""LEAN's equity samples become one close per exchange session (decision 0018).

Why it matters: every return statistic (gate 05's PBO, gate 06's Sharpe and its T)
counts periods. LEAN samples equity at midnight New York on every calendar day,
weekends included, and at 16:00 on sessions with data. Taking every sample as a period
adds zero returns on weekends and roughly halves the per-period Sharpe. The sample
shapes below are the ones observed in LEAN on 1 December 2026: the midnight sample
repeats the previous close, a dividend appears in the ex-date's 16:00 sample, and on a
delisting's last session there is no 16:00 sample; that session's close, with the sale
at the last close, appears only in the following midnight sample.
"""

from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from engine.runner import EngineError, Fill, RunOutput, session_closes

NY = ZoneInfo("America/New_York")
UTC_HOUR = 3600
# XNYS sessions, 1 to 8 January 2020: New Year's Day and the weekend are not sessions.
SESSIONS = [date(2020, 1, d) for d in (2, 3, 6, 7, 8)]


def _t(day: int, hour: int, month: int = 1) -> int:
    return int(datetime(2020, month, day, hour, tzinfo=NY).timestamp())


# Thu 2 Jan to Wed 8 Jan. Tuesday is a delisting's last session: no 16:00 sample, and the
# sale at its close shows in Wednesday's midnight sample.
SAMPLES = [
    (_t(2, 0), Decimal(100)),  # closes Wed 1 Jan, a holiday: not a session
    (_t(2, 16), Decimal(101)),
    (_t(3, 0), Decimal(101)),
    (_t(3, 16), Decimal(102)),
    (_t(4, 0), Decimal(102)),  # Saturday's midnight closes Friday
    (_t(5, 0), Decimal(102)),
    (_t(6, 0), Decimal(102)),
    (_t(6, 16), Decimal(99)),
    (_t(7, 0), Decimal(99)),
    (_t(8, 0), Decimal("98.5")),
]
FILL = Fill(1, "S1", "2020-01-06T21:00:00Z", Decimal(10), Decimal("9.9"))


def _closes(samples: list[tuple[int, Decimal]]) -> list[tuple[int, Decimal]]:
    return session_closes(RunOutput([FILL], samples, "log"), SESSIONS).equity


def test_one_close_per_session_from_the_last_sample_of_its_day() -> None:
    assert _closes(SAMPLES) == [
        (_t(2, 16), Decimal(101)),
        (_t(3, 16), Decimal(102)),
        (_t(6, 16), Decimal(99)),
        (_t(7, 16), Decimal("98.5")),  # from Wednesday's midnight: the delisting sale
    ]


def test_fills_and_log_are_kept() -> None:
    out = session_closes(RunOutput([FILL], SAMPLES, "log"), SESSIONS)
    assert (out.fills, out.log) == ([FILL], "log")


def test_sample_order_does_not_matter() -> None:
    assert _closes(SAMPLES[::-1]) == _closes(SAMPLES)


@pytest.mark.parametrize("order", [1, -1])
def test_the_latest_sample_of_a_session_is_its_close(order: int) -> None:
    # A sale booked after the 16:00 sample (as at a delisting) must count on that session.
    samples = [(_t(6, 16), Decimal(99)), (_t(7, 0), Decimal("98.5"))][::order]
    assert _closes(samples) == [(_t(6, 16), Decimal("98.5"))]


def test_first_midnight_gives_the_previous_session_its_base_close() -> None:
    # A backtest starting on Tuesday is sampled at Tuesday's midnight with its starting
    # cash: that is Monday's close, the base of Tuesday's return.
    samples = [(_t(7, 0), Decimal(100)), (_t(7, 16), Decimal(103))]
    assert _closes(samples) == [(_t(6, 16), Decimal(100)), (_t(7, 16), Decimal(103))]


def test_closes_are_stamped_16_00_new_york_in_summer_and_winter() -> None:
    summer = session_closes(
        RunOutput([], [(_t(1, 16, month=7), Decimal(5))], ""), [date(2020, 7, 1)]
    ).equity
    winter = _closes([(_t(2, 16), Decimal(5))])
    assert summer[0][0] % 86_400 == 20 * UTC_HOUR  # EDT, UTC-4
    assert winter[0][0] % 86_400 == 21 * UTC_HOUR  # EST, UTC-5


def test_a_session_with_no_sample_is_an_error() -> None:
    # Friday's two samples (16:00, and Saturday's midnight) are missing: filling Friday
    # from Thursday would hide a gap and make Monday's return span two sessions.
    gap = [s for s in SAMPLES if s[0] not in (_t(3, 16), _t(4, 0))]
    with pytest.raises(EngineError, match="no equity on an exchange session"):
        _closes(gap)


def test_no_sample_on_any_session_is_an_error() -> None:
    with pytest.raises(EngineError, match="no equity on any exchange session"):
        _closes([(_t(5, 0), Decimal(1)), (_t(6, 0), Decimal(1))])  # close Sat and Sun
    with pytest.raises(EngineError, match="no equity on any exchange session"):
        _closes([])
