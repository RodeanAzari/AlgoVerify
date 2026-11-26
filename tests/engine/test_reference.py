"""The reference simulation on a case small enough to work out by hand.

Why it matters: the reference is what LEAN is judged against at the exit gate, so it
is itself checked against hand-computed trades: fill at the next open, split while
held, dividend while held, no order on the end date, sale at the last close on
delisting.
"""

from datetime import date
from decimal import Decimal

import pandas as pd

from engine.reference import RefFill, simulate_sma_crossover
from pipeline.marketdata.snapshot import SnapshotTables, empty_table

DAYS = pd.to_datetime([f"2020-01-{d:02d}" for d in (2, 3, 6, 7, 8, 9, 10, 13, 14, 15)]).as_unit(
    "ns"
)


def _tables(opens: list[int], closes: list[int], *, delisted: bool = False,
            splits: list[tuple[int, int, int]] | None = None,
            dividends: list[tuple[int, int]] | None = None) -> SnapshotTables:  # fmt: skip
    n = len(closes)
    securities = pd.DataFrame({
        "security_id": pd.Series(["X1"], dtype="str"), "symbol": pd.Series(["X"], dtype="str"),
        "listed_on": [DAYS[0]], "delisted_on": pd.DatetimeIndex([DAYS[n] if delisted else pd.NaT]),
    })  # fmt: skip
    prices = pd.DataFrame({
        "security_id": pd.Series(["X1"] * n, dtype="str"), "date": DAYS[:n],
        "open_e4": [o * 10_000 for o in opens], "high_e4": [0] * n, "low_e4": [0] * n,
        "close_e4": [c * 10_000 for c in closes], "volume": [0] * n,
    })  # fmt: skip
    split_df = pd.DataFrame(
        [("X1", DAYS[i], t, f) for i, t, f in splits or []],
        columns=["security_id", "ex_date", "ratio_to", "ratio_from"],
    )
    div_df = pd.DataFrame(
        [("X1", DAYS[i], a) for i, a in dividends or []],
        columns=["security_id", "ex_date", "amount_e4"],
    )
    return SnapshotTables(
        sessions=pd.DataFrame({"date": DAYS}), securities=securities, prices=prices,
        splits=split_df if len(split_df) else empty_table("splits"),
        dividends=div_df if len(div_df) else empty_table("dividends"),
        membership=empty_table("membership"),
    )  # fmt: skip


def _run(t: SnapshotTables, end: date = date(2020, 1, 15)) -> tuple[list[RefFill], Decimal]:
    r = simulate_sma_crossover(
        t, symbol="X", start=date(2020, 1, 2), end=end, cash=1000, fast=1, slow=3, lot=10
    )
    return r.fills, r.final_equity


def test_buy_on_cross_up_fill_next_open_sell_on_cross_down() -> None:
    # fast = last close, slow = mean of the last 3. Days 0-2: closes 10, 10, 10, equal,
    # no signal. Day 3: close 12 > mean(10, 10, 12) = 10.67: buy.
    # Size: floor(1000*0.95/12/10)*10 = 70, filled at day 4 open 13.
    # Day 5 close 9 < mean(12,13,9)=11.33 with 70 held: sell at day 6 open 8.
    opens = [10, 10, 10, 11, 13, 12, 8, 8, 8, 8]
    closes = [10, 10, 10, 12, 13, 9, 8, 8, 8, 8]
    fills, equity = _run(_tables(opens, closes))
    assert fills == [
        RefFill(date(2020, 1, 8), Decimal(70), Decimal(13)),
        RefFill(date(2020, 1, 10), Decimal(-70), Decimal(8)),
    ]
    assert equity == Decimal(1000 - 70 * 13 + 70 * 8)


def test_split_and_dividend_while_held() -> None:
    # Bought 70 at 13 on day 4. Day 5: 2:1 split ex (holding 140, window rescaled by 0.5)
    # and close 7 > mean(6, 6.5, 7). Day 6: dividend 0.50 ex: +70 cash. Hold to the end.
    opens = [10, 10, 10, 11, 13, 7, 7, 7, 7, 7]
    closes = [10, 10, 10, 12, 13, 7, 7, 7, 7, 7]
    t = _tables(opens, closes, splits=[(5, 2, 1)], dividends=[(6, 5_000)])
    fills, equity = _run(t)
    assert fills == [RefFill(date(2020, 1, 8), Decimal(70), Decimal(13))]
    assert equity == Decimal(1000) - 70 * 13 + Decimal(140) * Decimal("0.5") + 140 * 7


def test_no_order_on_the_end_date() -> None:
    opens = [10, 10, 10, 11]
    closes = [10, 10, 10, 12]  # the buy signal falls on the last day
    fills, equity = _run(_tables(opens, closes), end=date(2020, 1, 7))
    assert fills == []
    assert equity == 1000


def test_delisting_sells_at_the_last_close_and_stops_new_orders() -> None:
    # Bought 70 at 13 on day 4; last session is day 6 (no new orders); sold at its close.
    opens = [10, 10, 10, 11, 13, 14, 15]
    closes = [10, 10, 10, 12, 13, 14, 15]
    fills, equity = _run(_tables(opens, closes, delisted=True))
    assert fills == [
        RefFill(date(2020, 1, 8), Decimal(70), Decimal(13)),
        RefFill(date(2020, 1, 11), Decimal(-70), Decimal(15)),
    ]
    assert equity == Decimal(1000 - 70 * 13 + 70 * 15)
