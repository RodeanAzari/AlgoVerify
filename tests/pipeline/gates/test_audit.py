"""Gate 00 on futures: independent trades, full years, look-ahead reruns (decision 0029).

Why it matters: gate 00 decides whether there is enough evidence to judge at all.
Independent trades are the owner's definition: sessions in which the strategy went from
flat to holding something, so same-day trades, multi-day holds, overlapping positions
and a one-minute roll each count once. Five full calendar years (decision 0010) keep
gate 07 meaningful; a year counts only if its first and last sessions are both in the
window, pinned here to dates worked out from the CME holiday rules. A strategy that
reads data it has not reached yet trades differently when that data is cut off, so
any difference before a cut must fail the gate, and a trial without reruns cannot pass.
"""

from datetime import date, datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

import exchange_calendars
import pandas as pd
import pytest

from engine.runner import Fill, RunOutput
from pipeline.gates.audit import (
    full_calendar_years,
    gate_00_futures,
    independent_trades,
    lookahead_match,
    measure_audit,
)
from pipeline.gates.runner import Mode, Outcome, run_gates
from pipeline.gates.thresholds import load_thresholds
from pipeline.marketdata.futures import FuturesTables, empty_table
from pipeline.runs import LookaheadRun

NY = ZoneInfo("America/New_York")


def _tables(start: str, end: str) -> FuturesTables:
    """CMES sessions only: gate 00 reads no bars."""
    cal = exchange_calendars.get_calendar("CMES", start=start, end=end)
    labels = cal.sessions_in_range(start, end)
    sessions = pd.DataFrame({
        "calendar": "CMES",
        "date": pd.DatetimeIndex(labels).tz_localize(None).astype("datetime64[ns]"),
        "open": pd.DatetimeIndex([cal.session_open(s) for s in labels]).tz_convert("UTC"),
        "close": pd.DatetimeIndex([cal.session_close(s) for s in labels]).tz_convert("UTC"),
    })  # fmt: skip
    roots = pd.DataFrame({"root": ["SYN_NQ"], "calendar": ["CMES"], "tick_size": ["0.25"],
                          "multiplier": ["20"], "currency": ["USD"]})  # fmt: skip
    return FuturesTables(roots, sessions, empty_table("contracts"), empty_table("bars"))


T = _tables("2024-01-02", "2024-03-28")
S = [d.date() for d in T.sessions["date"]]


def _fill(
    oid: int, day: date, at: time, qty: int, symbol: str = "NQ15H24", price: str = "1"
) -> Fill:
    utc = datetime.combine(day, at, NY).astimezone(ZoneInfo("UTC"))
    return Fill(oid, symbol, utc.strftime("%Y-%m-%dT%H:%M:%SZ"), Decimal(qty), Decimal(price))


def _n(fills: list[Fill]) -> int:
    return independent_trades(fills, T.sessions)


# --- Independent trades ----------------------------------------------------------------


def test_trades_in_one_session_count_once() -> None:
    fills = [_fill(1, S[3], time(10), 1), _fill(2, S[3], time(11), -1),
             _fill(3, S[3], time(13), -2), _fill(4, S[3], time(14), 2)]  # fmt: skip
    assert _n(fills) == 1
    assert _n([*fills, _fill(5, S[4], time(10), 1), _fill(6, S[4], time(11), -1)]) == 2


def test_a_position_held_over_several_sessions_counts_once() -> None:
    assert _n([_fill(1, S[3], time(10), 1), _fill(2, S[7], time(15), -1)]) == 1


def test_a_roll_in_one_minute_is_not_a_new_entry_but_a_gap_is() -> None:
    h, m = "NQ15H24", "NQ21M24"
    roll = [_fill(1, S[3], time(10), 1, h), _fill(2, S[9], time(10), -1, h),
            _fill(3, S[9], time(10), 1, m), _fill(4, S[12], time(10), -1, m)]  # fmt: skip
    assert _n(roll) == 1
    gap = [*roll[:2], _fill(3, S[9], time(10, 1), 1, "NQ21M24"), roll[3]]
    assert _n(gap) == 2  # flat for a minute on session 9, entered again on it


def test_overlapping_positions_and_a_reversal_count_once() -> None:
    h, m = "NQ15H24", "NQ21M24"
    fills = [_fill(1, S[3], time(10), 1, h), _fill(2, S[4], time(10), -1, m),
             _fill(3, S[5], time(10), -1, h), _fill(4, S[6], time(10), 1, m)]  # fmt: skip
    assert _n(fills) == 1
    reverse = [
        _fill(1, S[3], time(10), 1),
        _fill(2, S[5], time(10), -2),
        _fill(3, S[6], time(10), 1),
    ]
    assert _n(reverse) == 1


def test_a_session_starts_the_evening_before() -> None:
    # 19:00 New York on Wednesday 3 January belongs to Thursday's session.
    wed = date(2024, 1, 3)
    fills = [_fill(1, wed, time(10), 1), _fill(2, wed, time(11), -1),
             _fill(3, wed, time(19), 1), _fill(4, wed, time(20), -1)]  # fmt: skip
    assert _n(fills) == 2


def test_no_fills_count_zero_and_a_fill_outside_the_sessions_raises() -> None:
    assert _n([]) == 0
    with pytest.raises(ValueError, match="outside the root's sessions"):
        _n([_fill(1, S[3], time(17, 30), 1)])  # the daily break


# --- Full calendar years ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("first", "last", "years"),
    [
        # 2023: 1 Jan a Sunday, 2 Jan the observed holiday, so the first session is 3 Jan;
        # 29 Dec a Friday is the last.
        (date(2023, 1, 3), date(2023, 12, 29), 1),
        (date(2023, 1, 4), date(2023, 12, 29), 0),
        (date(2023, 1, 3), date(2023, 12, 28), 0),
        (date(2022, 6, 1), date(2024, 6, 3), 1),
        # The NQ purchase: June 2010 to November 2026 holds 2011 to 2025.
        (date(2010, 6, 7), date(2026, 11, 30), 15),
    ],
)
def test_full_calendar_years(first: date, last: date, years: int) -> None:
    assert full_calendar_years(first, last, "CMES") == years


# --- Look-ahead reruns -----------------------------------------------------------------

CUT = S[20]
CUT_CLOSE = pd.Timestamp(T.sessions.loc[T.sessions["date"] == pd.Timestamp(CUT), "close"].iloc[0])
FULL = [_fill(1, S[3], time(10), 1, price="10"), _fill(2, S[3], time(15), -1, price="11"),
        _fill(3, S[10], time(10), -1, price="12"), _fill(4, S[10], time(15), 1, price="9"),
        _fill(5, CUT, time(17), 1, price="5"),
        _fill(6, S[30], time(10), -1, price="6")]  # fmt: skip


def _match(rerun: list[Fill]) -> tuple[Decimal, dict[str, object]]:
    share, details = lookahead_match(
        RunOutput(FULL, [], ""), LookaheadRun(CUT, {}, RunOutput(rerun, [], "")), CUT_CLOSE
    )
    return share, dict(details)


def test_identical_fills_up_to_the_cut_match_fully() -> None:
    # Fill 5 is at 17:00 on the cut session, its close, so inside it; fill 6 is after.
    share, details = _match(FULL[:5])
    assert share == 1
    assert details == {"cut": CUT.isoformat(), "fills_full_run": 5, "fills_rerun": 5,
                       "fills_agreeing": 5}  # fmt: skip


@pytest.mark.parametrize(
    ("rerun", "share"),
    [
        (FULL[:4], Decimal(4) / 5),  # a fill missing at the end
        ([FULL[0], FULL[1], FULL[3], FULL[4]], Decimal(2) / 5),  # one missing in the middle
        ([*FULL[:2], _fill(3, S[10], time(10), -1, price="12.25"), *FULL[3:5]], Decimal(2) / 5),
        ([*FULL[:2], _fill(3, S[10], time(10), -2, price="12"), *FULL[3:5]], Decimal(2) / 5),
        ([*FULL[:2], _fill(3, S[10], time(10), -1, "NQ21M24", "12"), *FULL[3:5]], Decimal(2) / 5),
        ([*FULL[:2], _fill(3, S[10], time(10, 1), -1, price="12"), *FULL[3:5]], Decimal(2) / 5),
        ([*FULL[:5], FULL[5]], Decimal(5) / 6),  # a rerun cannot trade past its cut
        ([], Decimal(0)),
    ],
)
def test_any_difference_before_the_cut_lowers_the_match(rerun: list[Fill], share: Decimal) -> None:
    assert _match(rerun)[0] == share


def test_no_fills_before_the_cut_on_either_side_match() -> None:
    share, _ = lookahead_match(
        RunOutput(FULL[5:], [], ""), LookaheadRun(CUT, {}, RunOutput([], [], "")), CUT_CLOSE
    )
    assert share == 1


# --- The measurement and the owner's marks ---------------------------------------------

Y = _tables("2017-12-01", "2023-01-31")
YS = [d.date() for d in Y.sessions["date"]]
YC = Y.sessions.set_index("date")["close"]


def _window(first: date, last: date) -> list[tuple[int, Decimal]]:
    return [(int(YC[pd.Timestamp(d)].timestamp()), Decimal(1)) for d in (first, last)]


def _day_trades(n: int) -> list[Fill]:
    days = [d for d in YS if date(2018, 1, 2) <= d][:n]
    return [f for i, d in enumerate(days)
            for f in (_fill(2 * i, d, time(10), 1), _fill(2 * i + 1, d, time(15), -1))]  # fmt: skip


def _cuts(fills: list[Fill], first: date, last: date) -> list[LookaheadRun]:
    window = [d for d in YS if first <= d <= last]
    out = []
    for cut in (window[len(window) // 3], window[2 * len(window) // 3]):
        close = YC[pd.Timestamp(cut)]
        kept = [f for f in fills if pd.Timestamp(f.time_utc) <= close]
        out.append(LookaheadRun(cut, {}, RunOutput(kept, [], "")))
    return out


def _judge(
    fills: list[Fill], first: date, last: date, cuts: list[LookaheadRun] | None = None
) -> tuple[Outcome, dict[str, object]]:
    out = RunOutput(fills, _window(first, last), "")
    gate = gate_00_futures(out, _cuts(fills, first, last) if cuts is None else cuts, Y, "SYN_NQ", 4)
    r = run_gates([gate], load_thresholds(2), mode=Mode.STANDARD, applies=lambda _g: True).results[
        0
    ]
    return r.result, dict(r.details)


FIRST, LAST = date(2018, 1, 2), date(2022, 12, 30)  # exactly five full years


def test_two_hundred_entries_over_five_full_years_pass() -> None:
    result, details = _judge(_day_trades(200), FIRST, LAST)
    assert result is Outcome.PASS
    assert details["parameters"] == 4
    assert details["independent_trades_per_parameter"] == "50.00"
    checks = details["checks"]
    assert isinstance(checks, dict)
    assert checks["full_calendar_years"]["value"] == "5"
    assert checks["lookahead_trade_match"]["value"] == "1"


def test_each_shortfall_fails_the_gate() -> None:
    assert _judge(_day_trades(199), FIRST, LAST)[0] is Outcome.FAIL
    assert _judge(_day_trades(200), date(2018, 1, 3), LAST)[0] is Outcome.FAIL  # 4 years
    fills = _day_trades(200)
    cuts = _cuts(fills, FIRST, LAST)
    peeked = [cuts[0], LookaheadRun(cuts[1].cut, {}, RunOutput(cuts[1].output.fills[:-1], [], ""))]
    assert _judge(fills, FIRST, LAST, peeked)[0] is Outcome.FAIL


def test_a_trial_without_reruns_or_a_window_is_an_error() -> None:
    assert _judge(_day_trades(200), FIRST, LAST, [])[0] is Outcome.ERROR
    gate = gate_00_futures(
        RunOutput(_day_trades(200), [], ""), _cuts(_day_trades(200), FIRST, LAST), Y, "SYN_NQ", 4
    )
    assert (
        run_gates([gate], load_thresholds(2), mode=Mode.STANDARD, applies=lambda _g: True)
        .results[0]
        .result
        is Outcome.ERROR
    )


def test_measurement_details_hold_counts_and_cut_dates_only() -> None:
    fills = _day_trades(10)
    m = measure_audit(
        RunOutput(fills, _window(FIRST, LAST), ""), _cuts(fills, FIRST, LAST), Y, "SYN_NQ", 0
    )
    assert m.value == 10
    assert m.details["independent_trades_per_parameter"] is None  # no parameters declared
    assert set(m.details) == {"parameters", "independent_trades_per_parameter", "lookahead_reruns"}
    with pytest.raises(ValueError, match="session closes"):
        measure_audit(
            RunOutput(fills, [(0, Decimal(1))], ""), _cuts(fills, FIRST, LAST), Y, "SYN_NQ", 0
        )
    with pytest.raises(ValueError, match="no look-ahead reruns"):
        measure_audit(RunOutput(fills, _window(FIRST, LAST), ""), [], Y, "SYN_NQ", 0)
    with pytest.raises(ValueError, match="root"):
        measure_audit(
            RunOutput(fills, _window(FIRST, LAST), ""), _cuts(fills, FIRST, LAST), Y, "OTHER", 0
        )
