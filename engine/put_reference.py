"""An independent calculation of Cboe's S&P 500 PutWrite index (PUT), from its methodology
(decision 0077): Cboe S&P 500 PutWrite Indices Methodology, sections 2.2 and 3.

The index is a Treasury bill account (one-month bills ``m1``, three-month bills ``m3``)
less ``n`` short SPX puts valued at their closing mid:

    Index_t = M1_t + M3_t - N * P_t                                  (1a, 2a)

Each bill balance grows from one close to the next at the previous close's bank discount
rate USBR (percent; 4-week for one-month bills, n = 28 days; 13-week for three-month
bills, n = 91 days), over the calendar days between closes:

    r = (1 / (1 - n/360 * USBR)) ** (days / n) - 1                   (3), (4)

On a roll date the expiring put settles at max(0, K_old - SOQ) and a new one-month put is
sold at ``price`` (the 11:30-12:00 VWAP). On a third roll date (the new put expires in
March, June, September or December) everything is reinvested in three-month bills and

    N = (sum (1 + r_i) M_i - N_last * payoff) / (K_new / (1 + R3) - price)      (5)-(7)

On the other roll dates the payoff is paid from the one-month bills first, then the
three-month bills, and the premium is added to the one-month bills:

    A      = (1 + r1) M1 - N_last * payoff
    M1     = max(0, A) + N * price                                     (10)
    M3     = (1 + r3) M3 + min(0, A)                                   (12)
    N      = (max(0, A)(1 + R1) + M3 (1 + R3)) / (K_new - price (1 + R1))   (8), (9), (11)

R1 and R3 are the bill rates to the next roll date, compounded at the roll date's USBR.
The calculation starts on a third roll date from ``start_level`` in cash and no put, so it
is compared with Cboe's index rebased at that close.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date

ONE_MONTH_DAYS = 28
THREE_MONTH_DAYS = 91
QUARTER_MONTHS = (3, 6, 9, 12)


@dataclass(frozen=True)
class Roll:
    """What is decided on a roll date: the new put's strike and expiry, and its price."""

    strike: float
    expiry: date  # the new put's expiry: the next roll date
    price: float


@dataclass(frozen=True)
class Day:
    date: date
    level: float
    m1: float
    m3: float
    n: float
    strike: float


def daily_rate(usbr_percent: float, days: int, n: int) -> float:
    """Equation (4): the bill return over ``days`` calendar days at bank discount USBR."""
    if days < 0:
        raise ValueError("days must not be negative")
    discount = 1 - n / 360 * usbr_percent / 100
    if discount <= 0:
        raise ValueError("the bank discount rate is too large for the bill's term")
    return float((1 / discount) ** (days / n) - 1)


def put_index(
    sessions: Sequence[date],
    rolls: Mapping[date, Roll],
    soq: Mapping[date, float],
    rates: Callable[[date], tuple[float, float]],
    put_mid: Callable[[date, date, float], float],
    start_level: float,
) -> list[Day]:
    """The index on every session, from the first session (which must be a third roll
    date) to the last. ``rates(d)`` is the (4-week, 13-week) USBR in force at d's close;
    ``put_mid(d, expiry, strike)`` the closing mid of the SPX put; ``soq[d]`` the SET on a
    roll date. A roll date with no ``Roll``, or a held put expiring on a day that is not a
    roll date, raises."""
    if (
        not sessions
        or sessions[0] not in rolls
        or rolls[sessions[0]].expiry.month not in QUARTER_MONTHS
    ):
        raise ValueError("the calculation must start on a third roll date")
    if list(sessions) != sorted(set(sessions)):
        raise ValueError("sessions must be distinct and in order")
    m1, m3, n, strike, expiry = 0.0, float(start_level), 0.0, 0.0, sessions[0]
    out: list[Day] = []
    prev: date | None = None
    for d in sessions:
        g1 = g3 = 0.0
        if prev is not None:
            u1, u3 = rates(prev)
            days = (d - prev).days
            g1, g3 = daily_rate(u1, days, ONE_MONTH_DAYS), daily_rate(u3, days, THREE_MONTH_DAYS)
        if prev is not None and expiry < d:
            raise ValueError(f"the put expiring {expiry} was not settled on a roll date")
        if d in rolls:
            roll = rolls[d]
            if prev is not None and expiry != d:
                raise ValueError(f"roll on {d}, but the held put expires {expiry}")
            payoff = n * max(0.0, strike - soq[d]) if n else 0.0
            u1, u3 = rates(d)
            to_next = (roll.expiry - d).days
            big_r1 = daily_rate(u1, to_next, ONE_MONTH_DAYS)
            big_r3 = daily_rate(u3, to_next, THREE_MONTH_DAYS)
            if roll.expiry.month in QUARTER_MONTHS:
                cash = (1 + g1) * m1 + (1 + g3) * m3 - payoff
                n = cash / (roll.strike / (1 + big_r3) - roll.price)
                m1, m3 = 0.0, cash + n * roll.price
            else:
                a = (1 + g1) * m1 - payoff
                m3 = (1 + g3) * m3 + min(0.0, a)
                n = (max(0.0, a) * (1 + big_r1) + m3 * (1 + big_r3)) / (
                    roll.strike - roll.price * (1 + big_r1)
                )
                m1 = max(0.0, a) + n * roll.price
            strike, expiry = roll.strike, roll.expiry
        else:
            m1, m3 = (1 + g1) * m1, (1 + g3) * m3
        level = m1 + m3 - n * put_mid(d, expiry, strike)
        out.append(Day(d, level, m1, m3, n, strike))
        prev = d
    return out


def select_strike(spot: float, strikes: Sequence[float]) -> float:
    """The listed strike closest to but not greater than ``spot`` (section 2.2)."""
    below = [k for k in strikes if k <= spot]
    if not below:
        raise ValueError("no listed strike at or below the spot")
    return max(below)


def vwap(trades: Sequence[tuple[float, int]]) -> float:
    """Volume-weighted average of (price, size) trades."""
    volume = sum(q for _, q in trades)
    if not trades or volume <= 0:
        raise ValueError("no volume to average")
    return sum(p * q for p, q in trades) / volume


def parity_spot(pairs: Sequence[tuple[float, float, float]]) -> float:
    """S&P 500 from put-call parity on the nearest expiry, as the VIX does for its
    forward: at the strike where |call mid - put mid| is smallest, K + call - put.
    ``pairs`` are (strike, call mid, put mid). The expiry is hours or days away, so the
    carry to it is ignored (decision 0077 states the error this leaves)."""
    if not pairs:
        raise ValueError("no call-put pairs")
    k, c, p = min(pairs, key=lambda x: (abs(x[1] - x[2]), x[0]))
    return k + c - p
