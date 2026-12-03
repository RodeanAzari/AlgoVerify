"""Permuted futures markets for gate 06 (decision 0033).

Why it matters: the permutation test compares a strategy with itself on markets that
have the same price changes in random order. If the permuted market lost or invented
changes, moved bar times or volumes, broke a bar's high and low, or mixed overnight gaps
into the session, the test would compare against the wrong null.
"""

from collections import Counter
from datetime import date

import numpy as np
import pandas as pd
import pytest

from pipeline.marketdata.futures import FuturesTables
from pipeline.marketdata.permute import permute_futures
from pipeline.marketdata.synthetic_futures import generate

ROOT = "SYN_NQ"


@pytest.fixture(scope="module")
def tables() -> FuturesTables:
    return generate(np.random.default_rng(1), date(2024, 2, 12), date(2024, 2, 23)).tables


def _parts(t: FuturesTables, month: int) -> tuple[pd.DataFrame, np.ndarray, np.ndarray]:
    b = t.bars[(t.bars["root"] == ROOT) & (t.bars["month"] == month)].sort_values("time")
    closes = np.sort(pd.DatetimeIndex(t.sessions["close"]).asi8)
    session = np.searchsorted(closes, pd.DatetimeIndex(b["time"]).asi8, side="right")
    gap = b["open"].to_numpy()[1:] - b["close"].to_numpy()[:-1]
    return b.reset_index(drop=True), gap, session[1:] != session[:-1]


def test_changes_are_kept_in_a_new_order(tables: FuturesTables) -> None:
    permuted = permute_futures(tables, ROOT, np.random.default_rng(0))
    for month in sorted(set(tables.bars["month"])):
        before, gap0, opens = _parts(tables, month)
        after, gap1, opens1 = _parts(permuted, month)
        np.testing.assert_array_equal(opens, opens1)  # times unchanged, so sessions too
        assert (after[["time", "volume"]] == before[["time", "volume"]]).all().all()
        assert after.iloc[0].equals(before.iloc[0])
        assert after["close"].iloc[-1] == before["close"].iloc[-1]
        # Overnight gaps stay at session opens; in-session gaps stay in the session.
        assert Counter(gap1[opens]) == Counter(gap0[opens])
        assert Counter(gap1[~opens]) == Counter(gap0[~opens])

        def bodies(b: pd.DataFrame) -> Counter[tuple[int, int, int]]:
            rel = b[["high", "low", "close"]].sub(b["open"], axis=0).iloc[1:]
            return Counter(map(tuple, rel.to_numpy().tolist()))

        assert bodies(after) == bodies(before)
        assert (after["high"] >= after[["open", "close"]].max(axis=1)).all()
        assert (after["low"] <= after[["open", "close"]].min(axis=1)).all()
        if len(before) > 100:
            assert not after["close"].equals(before["close"])  # the order did change
    assert permuted.bars.dtypes.equals(tables.bars.dtypes)
    assert permuted.sessions is tables.sessions and permuted.contracts is tables.contracts


def test_is_reproducible_from_the_generator(tables: FuturesTables) -> None:
    a = permute_futures(tables, ROOT, np.random.default_rng(4)).bars
    b = permute_futures(tables, ROOT, np.random.default_rng(4)).bars
    c = permute_futures(tables, ROOT, np.random.default_rng(5)).bars
    assert a.equals(b) and not a.equals(c)


class _Reverse:
    """Stands in for the generator: every permutation reverses."""

    def permutation(self, n: int) -> np.ndarray:
        return np.arange(n)[::-1]


def test_hand_built_contract() -> None:
    # One contract, four bars: two in session 1 (opens 23:00), two in session 2.
    s = pd.DataFrame({
        "calendar": ["C", "C"], "date": pd.to_datetime(["2024-01-02", "2024-01-03"]),
        "open": pd.to_datetime(["2024-01-01 23:00", "2024-01-02 23:00"], utc=True),
        "close": pd.to_datetime(["2024-01-02 22:00", "2024-01-03 22:00"], utc=True),
    })  # fmt: skip
    times = pd.to_datetime(["2024-01-01 23:00", "2024-01-01 23:01",
                            "2024-01-02 23:00", "2024-01-02 23:01"], utc=True)  # fmt: skip
    bars = pd.DataFrame({"root": "R", "month": 202403, "time": times,
                         "open": [100, 102, 110, 111], "high": [101, 104, 112, 111],
                         "low": [99, 101, 109, 108], "close": [101, 103, 111, 109],
                         "volume": [1, 2, 3, 4]})  # fmt: skip
    roots = pd.DataFrame({"root": ["R"], "calendar": ["C"], "tick_size": ["1"],
                          "multiplier": ["1"], "currency": ["USD"]})  # fmt: skip
    t = FuturesTables(roots, s, pd.DataFrame(), bars)
    out = permute_futures(t, "R", _Reverse()).bars  # type: ignore[arg-type]
    # Gaps: bar 1 +1 (in session), bar 2 +7 (session open), bar 3 0 (in session). The
    # in-session pool [+1, 0] reversed: bar 1 gets 0, bar 3 gets +1; bar 2 keeps +7.
    # Bodies of bars 1-3 (h, l, c less open): (2,-1,1), (2,-1,1), (0,-3,-2), reversed.
    # Bar 1: open 101 + 0 = 101, body (0,-3,-2): 101/98/99. Bar 2: open 99 + 7 = 106,
    # body (2,-1,1): 108/105/107. Bar 3: open 107 + 1 = 108, body (2,-1,1): 110/107/109.
    assert out["open"].tolist() == [100, 101, 106, 108]
    assert out["high"].tolist() == [101, 101, 108, 110]
    assert out["low"].tolist() == [99, 98, 105, 107]
    assert out["close"].tolist() == [101, 99, 107, 109]
    assert out["volume"].tolist() == [1, 2, 3, 4]


def test_a_price_at_or_below_zero_raises(tables: FuturesTables) -> None:
    bars = tables.bars.copy()
    first = bars["month"] == bars["month"].min()
    bars.loc[first, ["open", "high", "low", "close"]] -= int(bars.loc[first, "low"].min()) - 1
    t = FuturesTables(tables.roots, tables.sessions, tables.contracts, bars)
    with pytest.raises(ValueError, match="zero"):
        for seed in range(20):
            permute_futures(t, ROOT, np.random.default_rng(seed))


def test_unknown_root_raises(tables: FuturesTables) -> None:
    with pytest.raises(ValueError, match="root"):
        permute_futures(tables, "OTHER", np.random.default_rng(0))
