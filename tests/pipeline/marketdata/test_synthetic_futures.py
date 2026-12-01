"""Synthetic futures: the properties roll rules and the LEAN converter will rely on.

Why it matters: until the owner picks a vendor, A1's roll rules and data converter are
built on this data (decision 0022). The generator must therefore have the shape of real
quarterly index futures: contracts that list early and stop at a known time, a most
active contract that moves to the next one a fixed number of sessions before expiry,
thin back months with real gaps, and calendar spreads that converge at expiry. The
expected values below come from the contract rules in the module docstring and from
exchange_calendars, not from the generator's output.
"""

from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

import exchange_calendars
import numpy as np
import pandas as pd
import pytest

from pipeline.marketdata.futures import read_futures_snapshot, validate
from pipeline.marketdata.synthetic_futures import (
    SyntheticFutures,
    build_futures_snapshot,
    generate,
    third_friday,
)

NY = ZoneInfo("America/New_York")
# Covers the March 2024 roll (5 March) and expiry (15 March).
START, END = date(2024, 2, 20), date(2024, 3, 20)


@pytest.fixture(scope="module")
def data() -> SyntheticFutures:
    return generate(np.random.default_rng(7), START, END)


def _bounds(data: SyntheticFutures) -> dict[pd.Timestamp, tuple[pd.Timestamp, pd.Timestamp]]:
    s = data.tables.sessions
    return {
        pd.Timestamp(d): (pd.Timestamp(o), pd.Timestamp(c))
        for d, o, c in zip(s["date"], s["open"], s["close"], strict=True)
    }


def _days(expiry: np.datetime64, labels: np.ndarray) -> list[int]:
    return [int(x) for x in (expiry - labels).astype("timedelta64[D]").astype("int64")]


def test_third_fridays() -> None:
    assert [third_friday(2024, m) for m in (3, 6, 9, 12)] == [
        date(2024, 3, 15), date(2024, 6, 21), date(2024, 9, 20), date(2024, 12, 20)
    ]  # fmt: skip
    assert third_friday(2025, 3) == date(2025, 3, 21)
    assert third_friday(2026, 5) == date(2026, 5, 15)  # the 1st is a Friday


def test_tables_are_valid_and_follow_the_seed(data: SyntheticFutures) -> None:
    validate(data.tables)
    again = generate(np.random.default_rng(7), START, END)
    for name, df in data.tables.items():
        pd.testing.assert_frame_equal(getattr(again.tables, name), df)
    other = generate(np.random.default_rng(8), START, END)
    assert not other.tables.bars.equals(data.tables.bars)


def test_every_quarterly_contract_trading_in_the_window_is_present(
    data: SyntheticFutures,
) -> None:
    # Listed on the third Friday 15 months before expiry: June 2025 lists 15 March 2024.
    c = data.tables.contracts
    assert list(c["month"]) == [202403, 202406, 202409, 202412, 202503, 202506]
    assert c.set_index("month").loc[202403, "last_trade"] == pd.Timestamp("2024-03-15")
    assert c.set_index("month").loc[202506, "first_trade"] == pd.Timestamp("2024-03-15")
    assert c.set_index("month").loc[202406, "first_trade"] == pd.Timestamp("2023-03-17")


def test_expiring_contract_stops_before_0930_on_its_last_session(data: SyntheticFutures) -> None:
    b = data.tables.bars
    march = b[b["month"] == 202403]["time"].dt.tz_convert(NY)
    assert march.max() < pd.Timestamp("2024-03-15 09:30", tz=NY)
    assert march.max() >= pd.Timestamp("2024-03-15 00:00", tz=NY)  # still traded that day


def test_no_bar_at_or_after_0930_on_the_last_session_for_any_seed() -> None:
    # The expiring contract is thin on its last session, so whether 09:30 would have a
    # bar is random (probability 0.3); twenty seeds make a missed cutoff near certain to show.
    for seed in range(20):
        b = generate(np.random.default_rng(seed), date(2024, 3, 14), date(2024, 3, 15)).tables.bars
        march = b[b["month"] == 202403]["time"].dt.tz_convert(NY)
        assert march.max() < pd.Timestamp("2024-03-15 09:30", tz=NY)


def test_a_holiday_third_friday_moves_the_last_session_back() -> None:
    # 21 March 2008 was Good Friday; CME's March 2008 E-minis last traded on 20 March.
    c = generate(np.random.default_rng(0), date(2008, 3, 10), date(2008, 3, 20)).tables.contracts
    assert c.set_index("month").loc[200803, "last_trade"] == pd.Timestamp("2008-03-20")


def test_a_contract_listing_on_the_last_session_is_included() -> None:
    c = generate(np.random.default_rng(0), date(2024, 3, 13), date(2024, 3, 15)).tables.contracts
    assert c["month"].iloc[-1] == 202506  # lists 15 March 2024, the window's last session


def test_most_active_moves_eight_sessions_before_expiry(data: SyntheticFutures) -> None:
    cal = exchange_calendars.get_calendar("CMES", start="2024-01-01", end="2024-04-30")
    sessions = pd.DatetimeIndex(cal.sessions_in_range("2024-02-20", "2024-03-20"))
    # 15 March is the last trading session; 8 sessions before it is 5 March.
    roll = sessions[list(sessions).index(pd.Timestamp("2024-03-15")) - 8]
    assert roll == pd.Timestamp("2024-03-05")
    expected = pd.Series([202403 if s < roll else 202406 for s in sessions], index=sessions)
    pd.testing.assert_series_equal(data.most_active, expected, check_names=False, check_freq=False)


def test_most_active_has_every_minute_and_the_most_volume(data: SyntheticFutures) -> None:
    b = data.tables.bars
    bounds = _bounds(data)
    for label, month in data.most_active.items():
        o, c = bounds[pd.Timestamp(str(label))]
        in_session = b[(b["time"] >= o) & (b["time"] < c)]
        minutes = (c - o) // pd.Timedelta(minutes=1)
        assert (in_session["month"] == month).sum() == minutes
        volume = in_session.groupby("month")["volume"].sum()
        assert volume.idxmax() == month


def test_thin_contracts_have_gaps(data: SyntheticFutures) -> None:
    t = data.tables
    o, c = _bounds(data)[pd.Timestamp("2024-02-21")]
    minutes = (c - o) // pd.Timedelta(minutes=1)
    b = t.bars[(t.bars["time"] >= o) & (t.bars["time"] < c) & (t.bars["month"] == 202409)]
    assert 0.2 * minutes < len(b) < 0.4 * minutes  # each minute kept with probability 0.3


def test_calendar_spread_is_the_carry_and_converges(data: SyntheticFutures) -> None:
    b = data.tables.bars
    s = data.tables.sessions
    session_of = pd.Series(s["date"].to_numpy(), index=pd.DatetimeIndex(s["open"]))
    both = b[b["month"] == 202403].merge(b[b["month"] == 202406], on="time", suffixes=("_h", "_m"))
    labels = session_of.reindex(both["time"], method="ffill").to_numpy()
    days_h = _days(np.datetime64("2024-03-15"), labels)
    days_m = _days(np.datetime64("2024-06-21"), labels)
    expected = [round(1.4 * m) - round(1.4 * h) for h, m in zip(days_h, days_m, strict=True)]
    assert len(both) > 1000
    assert list(both["close_m"] - both["close_h"]) == expected
    # On its last session the March contract has no carry left.
    last = both[labels == np.datetime64("2024-03-15")]
    assert len(last) and (last["close_m"] - last["close_h"] == round(1.4 * 98)).all()


def test_snapshot_records_its_seed_and_round_trips(tmp_path: Path) -> None:
    sid = build_futures_snapshot(tmp_path / "s", seed=3, start=START, end=date(2024, 2, 23))
    snap = read_futures_snapshot(tmp_path / "s")
    assert snap.snapshot_id == sid
    source = snap.manifest["source"]
    assert isinstance(source, dict)
    assert source["seed"] == 3 and source["kind"] == "synthetic"
    assert snap.manifest["as_of"] == "2024-02-23"
