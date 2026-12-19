"""The chart's price bars (decision 0066).

Why it matters: the owner reads where a strategy traded off this chart. Each session
must show the contract the run actually held (the pipeline's own roll schedule says
which), only that session's bars, and candles that sum the minutes exactly. It must
never show holdout prices, and never more bars than a browser can draw.
"""

from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from api.bars import (
    MAX_BARS,
    SESSION,
    BarsError,
    SnapshotIndex,
    held_bars,
    resolution_for,
    rolls_of,
    summed,
    view,
    window_of,
)
from pipeline.futures_trial import opening_range_spec, opening_range_window
from pipeline.gates.futures import roll_rule
from pipeline.holdout import HoldoutWindows
from pipeline.ledger.canonical import sha256_hex
from pipeline.marketdata.futures import FuturesTables
from pipeline.marketdata.rolls import roll_schedule
from pipeline.marketdata.synthetic_futures import build_futures_snapshot, generate

ROOT = "SYN_NQ"
START, END = date(2024, 2, 26), date(2024, 3, 8)  # across the roll in early March
FAR = HoldoutWindows(version=1, note="t", starts={ROOT: date(2030, 1, 1)})


@pytest.fixture(scope="module")
def tables() -> FuturesTables:
    return generate(np.random.default_rng(5), date(2024, 2, 20), date(2024, 3, 15)).tables


@pytest.fixture(scope="module")
def params(tables: FuturesTables) -> dict[str, str]:
    return {**opening_range_window(tables, opening_range_spec(), start=START, end=END),
            "root": ROOT}  # fmt: skip


def test_each_session_shows_the_contract_the_roll_schedule_held(
    tables: FuturesTables, params: dict[str, str]
) -> None:
    bars = held_bars(tables, ROOT, params["contracts"], START, END)
    schedule = roll_schedule(tables, ROOT, roll_rule(opening_range_spec()))
    want = {d.date(): int(m) for d, m in zip(schedule["date"], schedule["month"], strict=True)
            if START <= d.date() <= END}  # fmt: skip
    got = bars.groupby("session")["month"].agg(set).to_dict()
    assert {d: m for d, ms in got.items() for m in ms} == want
    assert all(len(ms) == 1 for ms in got.values())
    assert len(set(want.values())) == 2  # the window crosses a roll


def test_every_held_bar_of_each_session_and_nothing_else(
    tables: FuturesTables, params: dict[str, str]
) -> None:
    bars = held_bars(tables, ROOT, params["contracts"], START, END)
    s = tables.sessions
    hours = {d.date(): (o, c) for d, o, c in zip(s["date"], s["open"], s["close"], strict=True)}
    for day, rows in bars.groupby("session"):
        opens, closes = hours[day]
        assert (rows["time"] >= opens).all() and (rows["time"] < closes).all()
        month = int(rows["month"].iloc[0])
        b = tables.bars
        everything = b[(b["month"] == month) & (b["time"] >= opens) & (b["time"] < closes)]
        assert len(rows) == len(everything)
    assert bars["time"].is_monotonic_increasing


def test_a_bar_at_the_session_s_close_belongs_to_no_session(
    tables: FuturesTables, params: dict[str, str]
) -> None:
    # A session runs from its open up to, not including, its close (the daily break
    # follows), so a bar stamped at the close is never drawn as that session's last minute.
    held = held_bars(tables, ROOT, params["contracts"], START, END)
    day = tables.sessions[tables.sessions["date"].dt.date == date(2024, 3, 4)].iloc[0]
    month = int(held[held["session"] == date(2024, 3, 4)]["month"].iloc[0])
    at_close = pd.DataFrame({"root": [ROOT], "month": [month], "time": [day["close"]],
                             "open": [1], "high": [1], "low": [1], "close": [1],
                             "volume": [1]})  # fmt: skip
    t = replace(tables, bars=pd.concat([tables.bars, at_close], ignore_index=True))
    got = held_bars(t, ROOT, params["contracts"], START, END)
    assert len(got) == len(held)
    assert day["close"] not in set(got["time"])


def _minutes(rows: list[tuple[str, int, int, int, int]]) -> pd.DataFrame:
    return pd.DataFrame({
        "time": pd.to_datetime([r[0] for r in rows], utc=True),
        "session": [date(2024, 3, 4)] * len(rows), "month": [202403] * len(rows),
        "open": [r[1] for r in rows], "high": [r[2] for r in rows],
        "low": [r[3] for r in rows], "close": [r[4] for r in rows],
    })  # fmt: skip


def test_candles_sum_the_minutes_exactly() -> None:
    m = _minutes([
        ("2024-03-04 14:30", 100, 104, 99, 101), ("2024-03-04 14:31", 101, 103, 97, 102),
        ("2024-03-04 14:34", 102, 108, 100, 105), ("2024-03-04 14:35", 105, 106, 104, 104),
    ])  # fmt: skip
    five = summed(m, 5, Decimal("0.25"))
    at = int(datetime(2024, 3, 4, 14, 30, tzinfo=UTC).timestamp())
    assert [(b.time, b.open, b.high, b.low, b.close) for b in five] == [
        (at, 25.0, 27.0, 24.25, 26.25),
        (at + 300, 26.25, 26.5, 26.0, 26.0),
    ]
    [day] = summed(m, SESSION, Decimal("0.25"))
    midnight = int(datetime(2024, 3, 4, tzinfo=UTC).timestamp())  # labelled by its session date
    assert (day.time, day.open, day.high, day.low, day.close) == (midnight, 25.0, 27.0, 24.25, 26.0)
    assert summed(m.iloc[0:0], 5, Decimal("0.25")) == []


def test_the_finest_resolution_under_the_limit() -> None:
    def n(rows: int) -> pd.DataFrame:
        return pd.DataFrame({"time": range(rows)})

    assert resolution_for(n(MAX_BARS)) == 1
    assert resolution_for(n(MAX_BARS + 1)) == 5
    assert resolution_for(n(MAX_BARS * 240)) == 240
    assert resolution_for(n(MAX_BARS * 240 + 1)) == SESSION


def test_rolls_are_marked_at_the_first_bar_of_the_new_contract(
    tables: FuturesTables, params: dict[str, str]
) -> None:
    bars = held_bars(tables, ROOT, params["contracts"], START, END)
    [roll] = rolls_of(bars)
    first_new = bars[bars["month"] == roll.month].iloc[0]
    assert roll.time == int(first_new["time"].timestamp())
    assert roll.month == int(bars["month"].iloc[-1]) != int(bars["month"].iloc[0])


def test_the_window_never_reaches_the_holdout_or_past_the_data() -> None:
    p = {"root": ROOT, "start": "2024-01-02", "end": "2024-06-28"}
    cut = HoldoutWindows(version=1, note="t", starts={ROOT: date(2024, 4, 1)})
    assert window_of(p, None, cut) == (ROOT, date(2024, 1, 2), date(2024, 3, 31))
    assert window_of(p, date(2024, 2, 15), FAR)[2] == date(2024, 2, 15)
    with pytest.raises(BarsError, match="all holdout"):
        window_of(p, None, HoldoutWindows(version=1, note="t", starts={ROOT: date(2024, 1, 2)}))
    none = HoldoutWindows(version=1, note="t", starts={})
    with pytest.raises(BarsError, match="no holdout window"):
        window_of(p, None, none)
    # With no window, only what the run itself saw.
    assert window_of(p, date(2024, 2, 15), none) == (ROOT, date(2024, 1, 2), date(2024, 2, 15))
    with pytest.raises(BarsError, match="futures window"):
        window_of({"root": ROOT}, None, FAR)


def test_a_view_fits_and_zooming_in_gets_finer(
    tables: FuturesTables, params: dict[str, str]
) -> None:
    whole = view(tables, params, None, FAR)
    assert len(whole.bars) <= MAX_BARS and whole.resolution > 1
    assert whole.bars[0].time >= whole.first and len(whole.rolls) == 1
    day = datetime(2024, 3, 4, 14, tzinfo=UTC), datetime(2024, 3, 4, 21, tzinfo=UTC)
    close = view(tables, params, None, FAR, frm=day[0], to=day[1])
    assert close.resolution == 1
    assert all(day[0].timestamp() <= b.time < day[1].timestamp() for b in close.bars)
    # The holdout cuts the view even inside the run's own window.
    cut = HoldoutWindows(version=1, note="t", starts={ROOT: date(2024, 3, 1)})
    last = view(tables, params, None, cut).last
    assert datetime.fromtimestamp(last, UTC) < datetime(2024, 3, 1, tzinfo=UTC)


def test_an_unknown_contract_or_root_is_refused(
    tables: FuturesTables, params: dict[str, str]
) -> None:
    with pytest.raises(BarsError, match="no SYN_NQ contract expires"):
        held_bars(tables, ROOT, "2024-02-26:2024-03-14", START, END)
    with pytest.raises(BarsError, match="not in session order"):
        held_bars(tables, ROOT, "2024-03-06:2024-06-21,2024-02-26:2024-03-15", START, END)
    with pytest.raises(BarsError, match="not in the run's snapshot"):
        held_bars(replace(tables), "ES", params["contracts"], START, END)


def test_snapshots_are_found_by_id_and_never_in_the_holdout_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = tmp_path / "holdout"
    store.mkdir()
    monkeypatch.setenv("ALGOVERIFY_HOLDOUT_DIR", str(store))
    build_futures_snapshot(tmp_path / "snaps" / "a", seed=1, start=START, end=END)
    build_futures_snapshot(store / "b", seed=2, start=START, end=END)
    a_id = sha256_hex((tmp_path / "snaps" / "a" / "manifest.json").read_bytes())
    b_id = sha256_hex((store / "b" / "manifest.json").read_bytes())
    index = SnapshotIndex([tmp_path / "snaps", store, tmp_path / "missing"])
    assert index.find(a_id) == tmp_path / "snaps" / "a"
    assert index.find(b_id) is None
    assert SnapshotIndex([tmp_path]).find(b_id) is None  # not even one level down
