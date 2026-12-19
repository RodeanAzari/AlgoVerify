"""Round trips from fills, checked against hand-worked cases (decision 0039).

Why it matters: the viewer's trade list is the owner's view of what a strategy did. A
wrong pairing (a reversal counted as one trade, a roll's two contracts merged, a short's
points with the wrong sign) would misstate every trade.
"""

from decimal import Decimal

from api.reads import trades_from_fills, with_dollars
from engine.runner import Fill


def _f(i: int, symbol: str, t: str, q: int, p: str) -> Fill:
    return Fill(i, symbol, t, Decimal(q), Decimal(p))


def test_a_long_and_a_short_round_trip() -> None:
    trades = trades_from_fills(
        [
            _f(1, "NQH4", "t1", 1, "100.25"),
            _f(2, "NQH4", "t2", -1, "110.50"),
            _f(3, "NQH4", "t3", -2, "120"),
            _f(4, "NQH4", "t4", 2, "125.75"),
        ]
    )
    assert [(t.side, t.quantity, t.entry_price, t.exit_price, t.points) for t in trades] == [
        ("long", "1", "100.25", "110.50", "10.25"),
        ("short", "2", "120", "125.75", "-5.75"),
    ]
    assert [(t.n, t.entry_time, t.exit_time) for t in trades] == [(1, "t1", "t2"), (2, "t3", "t4")]


def test_a_reversal_closes_one_trade_and_opens_the_next() -> None:
    trades = trades_from_fills(
        [_f(1, "X", "t1", 1, "10"), _f(2, "X", "t2", -3, "12"), _f(3, "X", "t3", 2, "11")]
    )
    assert [(t.side, t.quantity, t.entry_price, t.exit_price, t.points) for t in trades] == [
        ("long", "1", "10", "12", "2"),
        ("short", "2", "12", "11", "1"),
    ]


def test_scaling_in_and_out_averages_each_side() -> None:
    # Buy 1 at 10 and 1 at 14 (average 12); sell 1 at 13 and 1 at 17 (average 15).
    trades = trades_from_fills(
        [
            _f(1, "X", "a", 1, "10"),
            _f(2, "X", "b", 1, "14"),
            _f(3, "X", "c", -1, "13"),
            _f(4, "X", "d", -1, "17"),
        ]
    )
    [t] = trades
    assert (t.quantity, t.entry_price, t.exit_price, t.points, t.exit_time) == (
        "2",
        "12",
        "15",
        "3",
        "d",
    )


def test_each_contract_of_a_roll_is_its_own_trade() -> None:
    trades = trades_from_fills(
        [
            _f(1, "NQH4", "a", 1, "100"),
            _f(2, "NQM4", "b", 1, "105"),
            _f(3, "NQH4", "c", -1, "101"),
            _f(4, "NQM4", "d", -1, "104"),
        ]
    )
    assert [(t.symbol, t.points) for t in trades] == [("NQH4", "1"), ("NQM4", "-1")]


def test_a_position_open_at_the_end_has_no_exit() -> None:
    [t] = trades_from_fills([_f(1, "X", "a", -1, "50")])
    assert (t.side, t.exit_time, t.exit_price, t.points) == ("short", None, None, None)


def test_no_fills_no_trades() -> None:
    assert trades_from_fills([]) == []


def test_net_dollars_use_the_contract_multiplier_and_both_sides_commission() -> None:
    trades = trades_from_fills(
        [
            _f(1, "NQH4", "t1", 2, "100.25"),
            _f(2, "NQH4", "t2", -2, "110.50"),
            _f(3, "NQH4", "t3", -1, "120"),
        ]
    )
    params = {"lean_future": "NQ", "commission": "2.25"}
    closed, still_open = with_dollars(trades, params)
    # 10.25 points x $20 x 2 contracts, less $2.25 on each of 2 bought and 2 sold.
    assert closed.net_dollars == str(Decimal("10.25") * 20 * 2 - Decimal("2.25") * 4)
    assert closed.net_dollars == "401.00"
    assert still_open.net_dollars is None
    # A run without its contract facts keeps points only.
    assert [t.net_dollars for t in with_dollars(trades, {"commission": "2.25"})] == [None, None]
    assert [t.net_dollars for t in with_dollars(trades, {"lean_future": "NQ"})] == [None, None]
