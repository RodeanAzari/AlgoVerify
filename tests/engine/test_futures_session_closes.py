"""LEAN's equity samples become one close per CME futures session.

Why it matters: return statistics count periods (decision 0018). CME equity futures
sessions run 18:00 to 17:00 New York, so the stock rule, which reads a session's close
from the following midnight, would hand a midnight sample (already inside the next
session) to the wrong day once extended hours are traded. The shape below is the one
LEAN produced for the NQ minute-data run on 1 December 2026
(tests/engine/test_futures_reference.py): a sample every 14 minutes from 09:31 to 16:59,
one at midnight on every calendar day, a 17:00 sample on the last day, and none after
12:47 on the Presidents' Day early close (13:00).
"""

from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from engine.runner import EngineError, RunOutput, futures_session_closes

NY = ZoneInfo("America/New_York")


def _t(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2024, 2, day, hour, minute, tzinfo=NY)


def _s(day: int, hour: int, minute: int = 0) -> int:
    return int(_t(day, hour, minute).timestamp())


# Fri 16, Mon 19 (early close 13:00), Tue 20 February 2024.
SESSIONS = [(date(2024, 2, 16), _t(16, 17)), (date(2024, 2, 19), _t(19, 13)),
            (date(2024, 2, 20), _t(20, 17))]  # fmt: skip
SAMPLES = [
    (_s(16, 0), Decimal(100)),
    (_s(16, 9, 31), Decimal(100)),
    (_s(16, 16, 59), Decimal(103)),
    (_s(17, 0), Decimal(104)),  # Saturday midnight: after Friday's close, so Monday's
    (_s(18, 0), Decimal(104)),
    (_s(19, 0), Decimal(104)),
    (_s(19, 12, 47), Decimal(106)),
    (_s(20, 0), Decimal(106)),
    (_s(20, 9, 31), Decimal(106)),
    (_s(20, 17), Decimal(99)),  # exactly at the close: counts
]


def _closes(samples: list[tuple[int, Decimal]]) -> list[tuple[int, Decimal]]:
    return futures_session_closes(RunOutput([], samples, ""), SESSIONS).equity


def test_one_close_per_session_stamped_at_its_close() -> None:
    assert _closes(SAMPLES) == [
        (_s(16, 17), Decimal(103)),
        (_s(19, 13), Decimal(106)),  # the early close
        (_s(20, 17), Decimal(99)),
    ]


def test_a_midnight_sample_belongs_to_the_session_it_falls_in() -> None:
    # Only the Saturday midnight sample changes; Friday's close must not see it.
    shifted = [(t, Decimal(1) if t == _s(17, 0) else v) for t, v in SAMPLES]
    assert _closes(shifted)[0] == (_s(16, 17), Decimal(103))


def test_order_of_samples_does_not_matter() -> None:
    assert _closes(list(reversed(SAMPLES))) == _closes(SAMPLES)


def test_sessions_without_samples_at_either_end_are_dropped() -> None:
    first_only = [p for p in SAMPLES if p[0] <= _s(16, 17)]
    assert _closes(first_only) == [(_s(16, 17), Decimal(103))]
    late = [p for p in SAMPLES if p[0] > _s(19, 13)]
    assert _closes(late) == [(_s(20, 17), Decimal(99))]


def test_a_session_without_samples_inside_the_window_is_an_error() -> None:
    gap = [p for p in SAMPLES if not _s(16, 17) < p[0] <= _s(19, 13)]
    with pytest.raises(EngineError, match="an exchange session"):
        _closes(gap)
    with pytest.raises(EngineError, match="any exchange session"):
        _closes([])
