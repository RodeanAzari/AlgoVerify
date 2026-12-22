"""The PUT calculation against hand-worked values from the methodology (decision 0077).

The hand-worked sequence uses zero bill rates so each step is plain arithmetic, done
with exact fractions outside the code:

- 16 Feb 2024, a third roll (the new put expires in March): $1,000 in cash, K 100, sold at
  2. N = 1000 / (100 - 2) = 10.2040816..., M3 = 1000 + 2N = 1020.408..., M1 = 0.
- 20 Feb: put mid 3, index 1020.408 - 3N = 989.7959...
- 15 Mar, a roll (April is not a quarter month): SOQ 95 settles the put at 5, paid wholly
  from M3 because M1 is empty: M3 = 969.3877...; new K 96 sold at 1.5:
  N = 969.3877 / (96 - 1.5) = 10.2580714..., M1 = 1.5 N.
- 19 Apr, a roll: SOQ 95.5 settles at 0.5, paid from M1 alone (A = M1 - 0.5 N > 0); new
  K 97 sold at 1: N = (A + M3) / (97 - 1) = 10.2046440..., M1 = A + N.
"""

from datetime import date

import pytest

from engine.put_reference import Roll, daily_rate, parity_spot, put_index, select_strike, vwap

D0, D1, D2, D3, D4 = (
    date(2024, 2, 16),
    date(2024, 2, 20),
    date(2024, 3, 15),
    date(2024, 4, 19),
    date(2024, 4, 22),
)
ROLLS = {
    D0: Roll(100.0, D2, 2.0),
    D2: Roll(96.0, D3, 1.5),
    D3: Roll(97.0, date(2024, 5, 17), 1.0),
}
SOQ = {D2: 95.0, D3: 95.5}
MIDS = {D0: 2.0, D1: 3.0, D2: 1.5, D3: 1.0, D4: 0.8}


def zero_rates(_: date) -> tuple[float, float]:
    return (0.0, 0.0)


def mid(d: date, expiry: date, strike: float) -> float:
    held = {
        D0: (D2, 100.0),
        D1: (D2, 100.0),
        D2: (D3, 96.0),
        D3: (date(2024, 5, 17), 97.0),
        D4: (date(2024, 5, 17), 97.0),
    }
    assert (expiry, strike) == held[d], "the index must value the put it holds"
    return MIDS[d]


def test_hand_worked_sequence() -> None:
    days = put_index([D0, D1, D2, D3, D4], ROLLS, SOQ, zero_rates, mid, 1000.0)
    got = {d.date: d for d in days}
    assert got[D0].n == pytest.approx(10.204081632653061, rel=1e-12)
    assert got[D0].m3 == pytest.approx(1020.4081632653061, rel=1e-12) and got[D0].m1 == 0
    assert got[D0].level == pytest.approx(1000.0, rel=1e-12)
    assert got[D1].level == pytest.approx(989.795918367347, rel=1e-12)
    assert got[D2].m3 == pytest.approx(969.3877551020408, rel=1e-12)
    assert got[D2].n == pytest.approx(10.258071482561279, rel=1e-12)
    assert got[D2].m1 == pytest.approx(15.387107223841918, rel=1e-12)
    assert got[D2].level == pytest.approx(969.3877551020408, rel=1e-12)
    assert got[D3].m3 == pytest.approx(969.3877551020408, rel=1e-12)  # untouched: M1 paid it
    assert got[D3].n == pytest.approx(10.204644026922939, rel=1e-12)
    assert got[D3].m1 == pytest.approx(20.462715509484216, rel=1e-12)
    assert got[D3].level == pytest.approx(979.6458265846021, rel=1e-12)
    assert got[D4].level == pytest.approx(981.6867553899867, rel=1e-12)


def test_bill_return_equation_4() -> None:
    # 5% bank discount, 91-day bill held 91 days: 1 / (1 - 91/360 * 0.05) - 1.
    assert daily_rate(5.0, 91, 91) == pytest.approx(0.012800675200450133, rel=1e-12)
    assert daily_rate(5.0, 0, 91) == 0.0
    # Compounding: three one-day steps equal one three-day step.
    assert (1 + daily_rate(4.0, 1, 28)) ** 3 == pytest.approx(1 + daily_rate(4.0, 3, 28), rel=1e-12)
    with pytest.raises(ValueError):
        daily_rate(5.0, -1, 91)


def test_bills_accrue_between_closes() -> None:
    def rates(d: date) -> tuple[float, float]:
        return {D0: (1.0, 2.0), D1: (9.0, 9.0)}[d]

    days = put_index([D0, D1], {D0: ROLLS[D0]}, {}, rates, mid, 1000.0)
    r3_to_next = daily_rate(2.0, (D2 - D0).days, 91)
    n = 1000.0 / (100.0 / (1 + r3_to_next) - 2.0)  # equation (6), at D0's 13-week rate
    assert days[0].n == pytest.approx(n, rel=1e-12)
    # Four calendar days, Friday to Tuesday, at D0's rates (the previous close's), not D1's.
    m3 = (1000.0 + 2.0 * n) * (1 + daily_rate(2.0, 4, 91))
    assert days[1].m3 == pytest.approx(m3, rel=1e-12)
    assert days[1].level == pytest.approx(m3 - 3.0 * n, rel=1e-12)


def test_refusals() -> None:
    with pytest.raises(ValueError, match="third roll"):
        put_index([D2, D3], ROLLS, SOQ, zero_rates, mid, 1000.0)  # D2 sells an April put
    with pytest.raises(ValueError, match="not settled"):
        put_index([D0, D1, D3], {D0: ROLLS[D0], D3: ROLLS[D3]}, SOQ, zero_rates, mid, 1000.0)
    with pytest.raises(ValueError, match="distinct and in order"):
        put_index([D0, D1, D1], ROLLS, SOQ, zero_rates, mid, 1000.0)
    wrong = {**ROLLS, D0: Roll(100.0, D3, 2.0)}  # claims the put expires in April
    with pytest.raises(ValueError):
        put_index([D0, D1, D2], wrong, SOQ, zero_rates, mid, 1000.0)


def test_strike_is_at_or_below_the_spot() -> None:
    strikes = [5480.0, 5485.0, 5490.0, 5495.0]
    assert select_strike(5489.99, strikes) == 5485.0
    assert select_strike(5490.0, strikes) == 5490.0  # "not greater than": equal is allowed
    with pytest.raises(ValueError):
        select_strike(5479.0, strikes)


def test_vwap_and_parity() -> None:
    assert vwap([(10.0, 1), (12.0, 3)]) == pytest.approx(11.5)
    with pytest.raises(ValueError):
        vwap([])
    # Smallest |C - P| at 5490: 5490 + 6.2 - 4.0.
    assert parity_spot(
        [(5485.0, 9.0, 3.0), (5490.0, 6.2, 4.0), (5495.0, 3.9, 6.6)]
    ) == pytest.approx(5492.2)


def test_an_ordinary_roll_with_bill_rates() -> None:
    """Equations (8)-(12) with rates: at 15 Mar the bills are worth what they will be at
    the next roll, (1 + R1) and (1 + R3), and the premium earns R1 until then."""
    rates = {D0: (0.0, 0.0), D1: (0.0, 0.0), D2: (3.0, 4.0)}
    days = put_index([D0, D1, D2], ROLLS, SOQ, rates.__getitem__, mid, 1000.0)
    n0 = 1000.0 / 98.0
    m3 = 1000.0 + 2.0 * n0 - 5.0 * n0  # the payoff comes out of M3: M1 is empty
    to_next = (D3 - D2).days  # 35 calendar days to 19 April
    r1, r3 = daily_rate(3.0, to_next, 28), daily_rate(4.0, to_next, 91)
    n1 = m3 * (1 + r3) / (96.0 - 1.5 * (1 + r1))
    assert days[2].n == pytest.approx(n1, rel=1e-12)
    assert days[2].m1 == pytest.approx(1.5 * n1, rel=1e-12)
    assert days[2].m3 == pytest.approx(m3, rel=1e-12)
