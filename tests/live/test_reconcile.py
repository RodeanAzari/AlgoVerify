"""Reconciliation (decision 0055): records written by the runner with the fake broker,
compared with the independent reference simulator standing in for LEAN. The reference
agrees with LEAN fill for fill (decision 0054); one test in
``tests/integration/test_live_reconcile.py`` runs LEAN itself.

The fake fills at the open of the next traded five-second bar, which is the minute's
open, so every live fill is the rerun's price less its 1 tick of slippage."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

from engine.futures_reference import simulate
from engine.runner import Fill, RunOutput
from live.bars import MinuteBar
from live.broker import BrokerMessage, Connection
from live.reconcile import (
    Missed,
    Reconciliation,
    RefusedError,
    RerunFill,
    compare,
    market_spec,
    recorded_bars,
    rerun_fills,
    split_sessions,
)
from live.record import Entry, RecordError
from pipeline.marketdata.futures import FuturesTables
from pipeline.marketdata.rolls import SessionsBeforeLastTrade, roll_schedule
from tests.live.test_runner import (
    END,
    MINUTE,
    ROOT,
    START,
    TICK,
    FakeBroker,
    _entered_day,
    _first_entry,
    at,
    play,
    synthetic_tables,
)


@pytest.fixture(autouse=True)
def _no_fsync(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("live.record.os.fsync", lambda fd: None)


@pytest.fixture(scope="module")
def tables() -> FuturesTables:
    return synthetic_tables()


LATE = "due before the deployment started (late start)"
CLOSES = "closes a position the deployment did not open"


def held(t: FuturesTables) -> dict[date, int]:
    s = roll_schedule(t, ROOT, SessionsBeforeLastTrade(8))
    return {d.date(): int(m) for d, m in zip(s["date"], s["month"], strict=True)}


Rerun = tuple[FuturesTables, list[date], list[date], list[RerunFill]]


def rerun_on(entries: list[Entry], t: FuturesTables, *, range_minutes: int = 30) -> Rerun:
    """What the command does, with the reference in LEAN's place."""
    recorded = replace(t, bars=recorded_bars(entries, ROOT))
    sessions, cut = split_sessions(recorded, ROOT, held(t))
    if not sessions:
        return recorded, sessions, cut, []
    # LEAN is told to skip the sessions cut short; the reference has no such switch.
    local = recorded.bars["time"].dt.tz_convert("America/New_York").dt.date
    run_on = replace(recorded, bars=recorded.bars[~local.isin(cut)])
    schedule = roll_schedule(t, ROOT, SessionsBeforeLastTrade(8))
    fills, _ = simulate(run_on, ROOT, schedule, start=sessions[0], end=sessions[-1],
                        slippage_ticks=1, commission=Decimal("2.25"),
                        range_minutes=range_minutes)  # fmt: skip
    rerun = [RerunFill(f.time_utc.to_pydatetime(), f.month, f.quantity, f.price) for f in fills]
    return recorded, sessions, cut, rerun


def reconcile_played(
    entries: list[Entry], t: FuturesTables, range_minutes: int = 30
) -> Reconciliation:
    recorded, sessions, cut, rerun = rerun_on(entries, t, range_minutes=range_minutes)
    return compare(entries, recorded, ROOT, rerun, sessions=sessions, not_rerun=cut, tick=TICK,
                   partial_end=False)  # fmt: skip


def test_a_faithful_deployment_matches_the_rerun_trade_for_trade(
    tmp_path: Path, tables: FuturesTables
) -> None:
    played = play(tmp_path, tables)
    r = reconcile_played(played.entries, tables)
    assert r.sessions == tuple(d for d in pd.bdate_range(START, END).date)
    assert r.not_rerun == ()
    assert len(r.matched) == len(played.broker.fills) > 10
    assert (r.missed, r.extra, r.unfilled, r.unexplained) == ((), (), (), 0)
    # Both rolls' contracts traded, and every live fill beat the rerun by its slippage.
    assert {m.order.month for m in r.matched} == {202403, 202406}
    assert {m.ticks for m in r.matched} == {Decimal(-1)}


def test_a_different_live_version_shows_as_unexplained(
    tmp_path: Path, tables: FuturesTables
) -> None:
    played = play(tmp_path, tables)
    r = reconcile_played(played.entries, tables, range_minutes=31)
    assert r.unexplained > 0
    assert all(m.why is None for m in r.missed) and all(e.why is None for e in r.extra)


def test_a_worse_live_price_shows_in_ticks(tmp_path: Path, tables: FuturesTables) -> None:
    played = play(tmp_path, tables, start=START, end=START + timedelta(days=3))
    recorded, sessions, cut, rerun = rerun_on(played.entries, tables)
    first = rerun[0]
    side = 1 if first.quantity > 0 else -1
    moved = [replace(first, price=first.price - 3 * TICK * side), *rerun[1:]]
    r = compare(played.entries, recorded, ROOT, moved, sessions=sessions, not_rerun=cut,
                tick=TICK, partial_end=False)  # fmt: skip
    assert r.matched[0].ticks == Decimal(2)  # live paid 2 ticks worse than this rerun
    assert r.unexplained == 0


def test_a_late_start_rebuilds_a_full_session_and_explains_the_entry_it_skipped(
    tmp_path: Path, tables: FuturesTables
) -> None:
    day = next(d for d in pd.bdate_range(START, END).date if _first_entry(tables, d) <
               at(d, 12, 0))  # fmt: skip
    played = play(tmp_path, tables, begin=at(day, 13, 0), start=day, end=day)
    r = reconcile_played(played.entries, tables)
    assert r.sessions == (day,)
    assert [m.why for m in r.missed] == [LATE,
                                        CLOSES]  # fmt: skip
    assert (r.matched, r.extra, r.unexplained) == ((), (), 0)


def test_a_session_cut_short_is_not_rerun_and_its_trades_are_explained(
    tmp_path: Path, tables: FuturesTables
) -> None:
    day, entry = _entered_day(tables)
    (tmp_path / "kill").write_text((entry + timedelta(minutes=10)).isoformat())
    played = play(tmp_path, tables, start=day, end=day)
    recorded = replace(tables, bars=recorded_bars(played.entries, ROOT))
    assert split_sessions(recorded, ROOT, held(tables)) == ([], [day])
    r = compare(played.entries, recorded, ROOT, [], sessions=[], not_rerun=[day], tick=TICK,
                partial_end=False)  # fmt: skip
    assert [e.why for e in r.extra] == ["its session was not rerun"] * 2
    assert r.unexplained == 0


def test_an_order_refused_while_disconnected_explains_the_rerun_trades(
    tmp_path: Path, tables: FuturesTables
) -> None:
    day = START

    def lose(b: FakeBroker) -> None:
        b.inject[at(day, 9, 45)] = lambda: [BrokerMessage(1100, "lost", None),
                                            Connection(connected=False)]  # fmt: skip

    played = play(tmp_path, tables, start=day, end=day, configure=lose)
    r = reconcile_played(played.entries, tables)
    assert [m.why for m in r.missed] == ["refused: runner: not connected to IBKR",
                                        CLOSES]  # fmt: skip
    assert r.unexplained == 0


def test_an_unexplained_close_is_not_hidden_by_an_earlier_explained_miss() -> None:
    """Only a close of the explained position is explained: an extra rerun fill in the
    same direction, or larger than the position, stays unexplained."""
    from live.reconcile import _closes_explained

    t = datetime(2024, 3, 1, 15, 0, tzinfo=at(START, 0, 0).tzinfo)
    fills = [RerunFill(t, 202403, 1, Decimal(1)), RerunFill(t + MINUTE, 202403, 1, Decimal(1)),
             RerunFill(t + 2 * MINUTE, 202403, -2, Decimal(1))]  # fmt: skip
    out = _closes_explained([Missed(fills[0], "x"), Missed(fills[1], None), Missed(fills[2], None)])
    assert [m.why for m in out] == ["x", None, None]


def test_the_session_needs_bars_from_the_open_to_the_close(tables: FuturesTables) -> None:
    day = START
    held_ = held(tables)
    local = tables.bars["time"].dt.tz_convert("America/New_York")
    one_day = tables.bars[(local.dt.date == day) & (tables.bars["month"] == held_[day])]

    def split(bars: pd.DataFrame) -> tuple[list[date], list[date]]:
        return split_sessions(replace(tables, bars=bars), ROOT, held_)

    assert split(one_day) == ([day], [])
    t = one_day["time"]
    assert split(one_day[t > at(day, 9, 30)]) == ([], [day])  # no 09:30 bar
    assert split(one_day[t < at(day, 15, 45)]) == ([], [day])  # ends before the close
    assert split(one_day[t <= at(day, 15, 45)]) == ([day], [])
    other = one_day.assign(month=held_[day] + 3)
    assert split(other) == ([], [day])  # bars of a contract not held that day


def test_a_minute_recorded_twice_is_an_error() -> None:
    bar = MinuteBar(ROOT, 202403, at(START, 10, 0), 1, 2, 0, 1, 5, 12)
    with pytest.raises(RecordError):
        recorded_bars([bar, bar], ROOT)


def test_lean_fills_are_read_with_their_contract_month() -> None:
    output = RunOutput([Fill(1, "NQ15H24", "2024-03-01T15:01:00Z", Decimal(1), Decimal("17000.25")),
                        Fill(2, "NQ15Z23", "2023-12-01T20:46:00Z", Decimal(-1), Decimal(1))],
                       [], "")  # fmt: skip
    a, b = rerun_fills(output)
    assert (a.month, a.quantity, a.time) == (202403, 1, at(date(2024, 3, 1), 10, 1))
    assert (b.month, b.quantity) == (202312, -1)
    with pytest.raises(ValueError):
        rerun_fills(RunOutput([Fill(1, "NQ", "2024-03-01T15:01:00Z", Decimal(1), Decimal(1))],
                              [], ""))  # fmt: skip


def test_a_session_cut_short_between_full_ones_is_skipped_by_the_rerun() -> None:
    from live.reconcile import rerun_parameters
    from live.schedule import calendar_tables
    from pipeline.futures_trial import opening_range_spec

    def with_bars(days: list[date]) -> FuturesTables:
        t = calendar_tables("NQ", date(2024, 11, 25), date(2024, 12, 6))
        times = [datetime(d.year, d.month, d.day, 15, tzinfo=UTC) for d in days]
        bars = pd.DataFrame({
            "root": pd.Series(["NQ"] * len(days), dtype="str"),
            "month": pd.Series([202412] * len(days), dtype="int64"),
            "time": pd.Series(pd.DatetimeIndex(times).as_unit("ns")),
            **{k: pd.Series([1] * len(days), dtype="int64")
               for k in ("open", "high", "low", "close", "volume")},
        })  # fmt: skip
        return replace(t, bars=bars)

    weekdays = [date(2024, 11, 25) + timedelta(days=i) for i in range(12)]
    weekdays = [d for d in weekdays if d.weekday() < 5]
    sessions = [date(2024, 11, 25), date(2024, 11, 27), date(2024, 12, 6)]
    cut = [date(2024, 11, 22), date(2024, 11, 26), date(2024, 12, 9)]
    p = rerun_parameters(with_bars(weekdays), opening_range_spec("NQ"), sessions, cut)
    assert (p["start"], p["end"]) == ("2024-11-25", "2024-12-06")
    # 29 November is the early close after Thanksgiving (the calendar marks the 28th).
    assert p["skip"].split(",") == ["2024-11-26", "2024-11-28", "2024-11-29"]
    assert p["missing_sessions"] == ""
    assert (p["range_minutes"], p["slippage_ticks"], p["commission"]) == ("30", "1", "2.25")
    # A session with no recorded bars at all (the deployment was not running) is named
    # and skipped, so LEAN may fail to load exactly that day (decision 0060).
    gap = date(2024, 12, 3)
    p = rerun_parameters(with_bars([d for d in weekdays if d != gap]), opening_range_spec("NQ"),
                         sessions, cut)  # fmt: skip
    assert p["missing_sessions"] == "2024-12-03"
    assert p["skip"].split(",") == ["2024-11-26", "2024-11-28", "2024-11-29", "2024-12-03"]


def test_a_different_size_at_the_same_minute_is_not_a_match(
    tmp_path: Path, tables: FuturesTables
) -> None:
    played = play(tmp_path, tables, start=START, end=START + timedelta(days=3))
    recorded, sessions, cut, rerun = rerun_on(played.entries, tables)
    doubled = [replace(rerun[0], quantity=2 * rerun[0].quantity), *rerun[1:]]
    r = compare(played.entries, recorded, ROOT, doubled, sessions=sessions, not_rerun=cut,
                tick=TICK, partial_end=False)  # fmt: skip
    assert len(r.matched) == len(rerun) - 1
    assert [m.rerun for m in r.missed] == [doubled[0]] and r.missed[0].why is None
    assert len(r.extra) == 1 and r.extra[0].why is None


def test_the_spec_follows_the_recorded_market_and_an_unknown_one_is_refused() -> None:
    nq, mnq = market_spec("NQ"), market_spec("MNQ")
    assert (nq.universe.root, nq.costs.commission_per_contract) == ("NQ", Decimal("2.25"))  # type: ignore[union-attr]
    assert (mnq.universe.root, mnq.costs.commission_per_contract) == ("MNQ", Decimal("0.614"))  # type: ignore[union-attr]
    for unknown in ("SYN_NQ", "ES", None, 5):
        with pytest.raises(RefusedError, match="knows no market"):
            market_spec(unknown)
