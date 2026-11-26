"""Synthetic data: reproducible, valid, and true to what it claims to contain.

Why it matters: phase 1's exit gate checks a textbook strategy against known answers
on this data (decision 0004). That only works if (a) a seed reproduces the data
exactly, (b) adjusted prices reproduce the generator's true returns, which ties the
generator to the independent adjustment code, (c) index membership is point in time,
recomputed here from scratch, and (d) the survivorship traps really occur.
"""

from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from pipeline.marketdata.adjust import adjusted_close
from pipeline.marketdata.snapshot import read_snapshot, validate
from pipeline.marketdata.synthetic import (
    SyntheticData,
    SyntheticParams,
    build_snapshot,
    generate,
    xnys_sessions,
)

START, END = date(2010, 1, 4), date(2014, 12, 31)
EVENTFUL = SyntheticParams(
    n_securities=60,
    index_size=15,
    late_listing_share=0.4,
    bankruptcy_share=0.2,
    acquisition_share=0.2,
    dividend_payer_share=0.5,
)


@pytest.fixture(scope="module")
def sessions() -> pd.DatetimeIndex:
    return xnys_sessions(START, END)


@pytest.fixture(scope="module")
def data(sessions: pd.DatetimeIndex) -> SyntheticData:
    return generate(np.random.default_rng(20261126), sessions, EVENTFUL)


def test_calendar_has_real_nyse_closures() -> None:
    s = xnys_sessions(date(2001, 9, 7), date(2001, 9, 21))
    closed = [pd.Timestamp(f"2001-09-{d}") for d in (11, 12, 13, 14)]  # September 11
    assert not any(c in s for c in closed)
    assert pd.Timestamp("2001-09-17") in s
    july = xnys_sessions(date(2019, 7, 1), date(2019, 7, 8))
    assert pd.Timestamp("2019-07-04") not in july
    assert pd.Timestamp("2019-07-05") in july


def test_generated_data_passes_every_snapshot_rule(data: SyntheticData) -> None:
    validate(data.tables)


def test_same_seed_same_data_and_other_seed_other_data(sessions: pd.DatetimeIndex) -> None:
    params = SyntheticParams(n_securities=10, index_size=3)
    a = generate(np.random.default_rng(1), sessions, params)
    b = generate(np.random.default_rng(1), sessions, params)
    c = generate(np.random.default_rng(2), sessions, params)
    for (name, x), (_, y) in zip(a.tables.items(), b.tables.items(), strict=True):
        pd.testing.assert_frame_equal(x, y, obj=name)
    assert not a.tables.prices.equals(c.tables.prices)


def test_adjusted_returns_reproduce_the_true_returns(data: SyntheticData) -> None:
    adj = adjusted_close(data.tables).sort_values(["security_id", "date"])
    adj["prev"] = adj.groupby("security_id")["adj_close"].shift(1)
    adj["prev_close_e4"] = adj.groupby("security_id")["close_e4"].shift(1)
    got = adj.dropna(subset=["prev"]).merge(data.true_log_returns, on=["security_id", "date"])
    assert len(got) == len(data.true_log_returns)

    observed = np.log(got["adj_close"] / got["prev"])
    # Closes are rounded to 0.0001 dollars: a relative error of at most 0.5 / close_e4.
    tolerance = 0.5 / got["close_e4"] + 1e-9
    worst = (observed - got["log_return"]).abs() / tolerance
    assert worst.max() <= 1.0


def test_membership_is_top_market_cap_on_the_previous_close(
    data: SyntheticData, sessions: pd.DatetimeIndex
) -> None:
    t = data.tables
    cap = (
        t.prices.merge(data.shares, on=["security_id", "date"])
        .assign(cap=lambda d: d["close_e4"] * d["shares"].astype(float))
        .pivot(index="date", columns="security_id", values="cap")
        .reindex(sessions)
    )
    months = pd.Series(sessions.year * 12 + sessions.month)
    rebalances = [1] + [k for k in range(2, len(sessions)) if months[k] != months[k - 1]]
    m = t.membership
    for k in rebalances:
        day = sessions[k]
        ranked = cap.iloc[k - 1][cap.iloc[k].notna()].dropna()
        expected = set(ranked.sort_values(ascending=False).index[: EVENTFUL.index_size])
        active = m[(m["from_date"] <= day) & (m["to_date"].isna() | (m["to_date"] > day))]
        assert set(active["security_id"]) == expected, day


def test_survivorship_traps_are_present(data: SyntheticData) -> None:
    t = data.tables
    first, last = t.sessions["date"].iloc[0], t.sessions["date"].iloc[-1]
    delisted = t.securities[t.securities["delisted_on"].notna()]
    assert len(delisted) >= 5
    assert (t.securities["listed_on"] > first).sum() >= 5
    assert (t.splits["ratio_to"] > t.splits["ratio_from"]).any()
    assert (t.splits["ratio_to"] < t.splits["ratio_from"]).any(), "no reverse split"
    assert len(t.dividends) > 0
    # A delisted security that was in the index: the trap for "today's members".
    assert t.membership["security_id"].isin(delisted["security_id"]).any()
    assert t.membership["to_date"].notna().any()
    assert (t.membership["to_date"].isna()).sum() <= EVENTFUL.index_size
    assert last == t.prices["date"].max()


def test_bankruptcies_end_far_below_where_they_started(data: SyntheticData) -> None:
    adj = adjusted_close(data.tables)
    delisted = data.tables.securities.dropna(subset=["delisted_on"])["security_id"]
    total = (
        adj[adj["security_id"].isin(delisted)]
        .groupby("security_id")["adj_close"]
        .agg(lambda s: s.iloc[-1] / s.iloc[0])
    )
    assert (total < 0.1).any(), "no delisting looks like a bankruptcy"


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"n_securities": 0}, "index_size"),
        ({"n_securities": 5, "index_size": 6}, "index_size"),
        ({"bankruptcy_share": 1.5}, "between 0 and 1"),
        ({"bankruptcy_share": 0.6, "acquisition_share": 0.6}, "must not exceed"),
    ],
)
def test_bad_params_are_refused(kwargs: dict[str, float], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        SyntheticParams(**kwargs)  # type: ignore[arg-type]


def test_too_few_sessions_are_refused() -> None:
    with pytest.raises(ValueError, match="sessions"):
        generate(
            np.random.default_rng(0), xnys_sessions(date(2020, 1, 2), date(2020, 6, 30)), EVENTFUL
        )


def test_build_snapshot_records_how_to_reproduce_it(tmp_path: Path) -> None:
    params = SyntheticParams(n_securities=8, index_size=3)
    kwargs = {"seed": 42, "start": START, "end": END, "params": params}
    snapshot_id = build_snapshot(tmp_path / "a", **kwargs)  # type: ignore[arg-type]
    snap = read_snapshot(tmp_path / "a")
    assert snap.snapshot_id == snapshot_id
    source = snap.manifest["source"]
    assert isinstance(source, dict)
    assert source["seed"] == 42
    assert source["calendar"] == "XNYS"
    assert source["params"] == params.as_json()
    assert {"numpy", "exchange_calendars", "generator_version"} <= source.keys()
    assert build_snapshot(tmp_path / "b", **kwargs) == snapshot_id  # type: ignore[arg-type]


def test_market_cap_moves_only_by_the_true_return_across_splits(data: SyntheticData) -> None:
    # Shares outstanding must scale with each split, or index ranks jump on split days.
    t = data.tables
    rows = (
        t.prices.merge(data.shares, on=["security_id", "date"])
        .sort_values(["security_id", "date"])
        .assign(cap=lambda d: d["close_e4"] * d["shares"].astype(float))
    )
    rows["prev_cap"] = rows.groupby("security_id")["cap"].shift(1)
    on_split = rows.merge(
        t.splits.rename(columns={"ex_date": "date"}), on=["security_id", "date"]
    ).merge(data.true_log_returns, on=["security_id", "date"])
    assert len(on_split) == len(t.splits)
    observed = np.log(on_split["cap"] / on_split["prev_cap"])
    # Rounding of the close, plus integer shares after a reverse split.
    tolerance = 0.5 / on_split["close_e4"] + 10 / on_split["shares"] + 1e-9
    assert ((observed - on_split["log_return"]).abs() <= tolerance).all()
