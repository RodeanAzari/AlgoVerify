"""Backward adjustment against hand-computed values.

Why it matters: returns are computed on adjusted prices (docs/07). The convention is
the standard one (CRSP, most vendors): latest price as traded; earlier prices times
``ratio_from / ratio_to`` for a split and ``1 - D / previous close`` for a dividend.
"""

import pandas as pd
import pytest

from pipeline.marketdata.adjust import adjusted_close
from pipeline.marketdata.snapshot import SnapshotTables, empty_table

DAYS = pd.to_datetime(["2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07"])


def _tables(
    closes: dict[str, list[float]],
    splits: list[tuple[str, int, int, int]] = (),  # type: ignore[assignment]
    dividends: list[tuple[str, int, float]] = (),  # type: ignore[assignment]
) -> SnapshotTables:
    rows = [
        (sid, DAYS[i], round(c * 10_000)) for sid, cs in closes.items() for i, c in enumerate(cs)
    ]
    prices = pd.DataFrame(rows, columns=["security_id", "date", "close_e4"])
    splits_df = pd.DataFrame(
        [(s, DAYS[i], t, f) for s, i, t, f in splits],
        columns=["security_id", "ex_date", "ratio_to", "ratio_from"],
    )
    div_df = pd.DataFrame(
        [(s, DAYS[i], round(a * 10_000)) for s, i, a in dividends],
        columns=["security_id", "ex_date", "amount_e4"],
    )
    return SnapshotTables(
        sessions=empty_table("sessions"),
        securities=empty_table("securities"),
        prices=prices,
        splits=splits_df if len(splits_df) else empty_table("splits"),
        dividends=div_df if len(div_df) else empty_table("dividends"),
        membership=empty_table("membership"),
    )


def _adj(tables: SnapshotTables, sid: str = "A") -> list[float]:
    out = adjusted_close(tables)
    return list(out[out["security_id"] == sid]["adj_close"])


def test_no_actions_leaves_prices_as_traded() -> None:
    assert _adj(_tables({"A": [10, 11, 12, 13]})) == [10, 11, 12, 13]


def test_two_for_one_split_halves_earlier_prices() -> None:
    # 100 -> 52 across a 2:1 split is a 4% gain, not a 48% loss.
    adj = _adj(_tables({"A": [98, 100, 52, 53]}, splits=[("A", 2, 2, 1)]))
    assert adj == pytest.approx([49, 50, 52, 53])


def test_three_for_two_split() -> None:
    adj = _adj(_tables({"A": [90, 60, 61, 62]}, splits=[("A", 1, 3, 2)]))
    assert adj == pytest.approx([60, 60, 61, 62])


def test_one_for_ten_reverse_split_raises_earlier_prices() -> None:
    adj = _adj(_tables({"A": [0.5, 5.2, 5.3, 5.4]}, splits=[("A", 1, 1, 10)]))
    assert adj == pytest.approx([5.0, 5.2, 5.3, 5.4])


def test_dividend_uses_the_previous_close() -> None:
    # $1 on a $50 previous close: factor 0.98 for every earlier price.
    adj = _adj(_tables({"A": [40, 50, 49.5, 50]}, dividends=[("A", 2, 1.0)]))
    assert adj == pytest.approx([40 * 0.98, 50 * 0.98, 49.5, 50])


def test_factors_compound_across_actions() -> None:
    tables = _tables(
        {"A": [100, 51, 50, 25]},
        splits=[("A", 1, 2, 1), ("A", 3, 2, 1)],
        dividends=[("A", 2, 1.0)],
    )
    f_div = 1 - 1.0 / 51
    assert _adj(tables) == pytest.approx([100 * 0.5 * f_div * 0.5, 51 * f_div * 0.5, 50 * 0.5, 25])


def test_split_and_dividend_on_the_same_day_multiply() -> None:
    tables = _tables({"A": [80, 100, 49, 50]}, splits=[("A", 2, 2, 1)], dividends=[("A", 2, 2.0)])
    f = 0.5 * (1 - 2.0 / 100)
    assert _adj(tables) == pytest.approx([80 * f, 100 * f, 49, 50])


def test_securities_are_adjusted_independently() -> None:
    tables = _tables({"A": [98, 100, 52, 53], "B": [10, 11, 12, 13]}, splits=[("A", 2, 2, 1)])
    assert _adj(tables, "B") == [10, 11, 12, 13]
    assert _adj(tables, "A") == pytest.approx([49, 50, 52, 53])
