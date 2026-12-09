"""Gate 02 on futures: the strategy against random entries at the same time of day (0028).

Why it matters: the gate asks whether choosing the day and the direction beats chance,
for a strategy that trades at fixed hours. Both sides must be priced by the same rules
as LEAN's futures fills (decision 0054: the open of the next bar that traded plus
slippage in ticks, commission per contract), so the repricer must reproduce hand
arithmetic and the independent reference simulator, which matches LEAN fill for fill.
Draws keep time of day, holding sessions, direction and size, and may land only where
the trade can be priced honestly: inside the backtest window, inside the session, and
never on a contract's last trading session or later, where its price would be stale. p =
(k+1)/(n+1) with ties against the strategy (decision 0010). A strategy with no edge must
pass only about 5% of the time, and one that sees the future must fail to look random.
Anything the gate cannot price honestly must raise, so the runner reports an error,
never a pass (rule 5).
"""

from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from engine.futures_reference import early_closes, simulate
from engine.runner import Fill, RunOutput
from pipeline.gates.baseline_futures import (
    Market,
    gate_02_futures,
    market,
    measure_random_entries,
    opens_from,
    trade_net_pnl,
    trades_from_fills,
)
from pipeline.gates.runner import Mode, Outcome, run_gates
from pipeline.gates.thresholds import load_thresholds
from pipeline.marketdata.futures import FuturesTables
from pipeline.marketdata.rolls import SessionsBeforeLastTrade, roll_schedule
from pipeline.marketdata.synthetic_futures import generate

NY = ZoneInfo("America/New_York")
ROOT, LEAN = "SYN_NQ", "NQ"
RULE = SessionsBeforeLastTrade(8)
BASE = 68_000  # 17000.00 in ticks of 0.25
H24, M24 = 202403, 202406
PRESIDENTS_DAY = date(2024, 2, 19)  # CME closes at 13:00 New York
H24_LAST = date(2024, 3, 15)  # the March contract's last trading session


@pytest.fixture(scope="module")
def raw() -> FuturesTables:
    return generate(np.random.default_rng(1), date(2024, 2, 12), date(2024, 3, 22)).tables


@pytest.fixture
def flat(raw: FuturesTables) -> FuturesTables:
    b = raw.bars.copy()
    b[["open", "high", "low", "close"]] = BASE
    return replace(raw, bars=b)


def _sessions(tables: FuturesTables) -> list[date]:
    return [d.date() for d in tables.sessions.sort_values("date")["date"]]


def _held(tables: FuturesTables, day: date) -> int:
    s = roll_schedule(tables, ROOT, RULE)
    return int(s.loc[s["date"] == pd.Timestamp(day), "month"].iloc[0])


def _ends(tables: FuturesTables) -> pd.Series:
    return (tables.bars["time"] + pd.Timedelta(minutes=1)).dt.tz_convert(NY)


def _set(
    tables: FuturesTables, month: int, day: date, at: time, ticks: int, close: int | None = None
) -> FuturesTables:
    """The bar of ``month`` ending at ``at`` New York on ``day`` set to open at ``ticks``
    and close at ``close`` (``ticks`` if not given)."""
    b, end = tables.bars.copy(), _ends(tables)
    hit = (b["month"] == month) & (end.dt.date == day) & (end.dt.time == at)
    assert hit.sum() == 1
    last = ticks if close is None else close
    b.loc[hit, ["open", "high", "low", "close"]] = [ticks, max(ticks, last), min(ticks, last), last]
    return replace(tables, bars=b)


def _set_day(tables: FuturesTables, month: int, day: date, ticks: int) -> FuturesTables:
    """Every bar of ``month`` ending on ``day`` (New York) set to ``ticks``."""
    b, end = tables.bars.copy(), _ends(tables)
    hit = (b["month"] == month) & (end.dt.date == day)
    assert hit.any()
    b.loc[hit, ["open", "high", "low", "close"]] = ticks
    return replace(tables, bars=b)


def _symbol(tables: FuturesTables, month: int) -> str:
    c = tables.contracts.set_index("month").loc[month]
    return (
        f"{LEAN}{c['last_trade'].day:02d}{'FGHJKMNQUVXZ'[month % 100 - 1]}{month // 100 % 100:02d}"
    )


def _fill(
    tables: FuturesTables, oid: int, month: int, day: date, at: time, qty: int, ticks: int
) -> Fill:
    utc = datetime.combine(day, at, NY).astimezone(ZoneInfo("UTC"))
    return Fill(oid, _symbol(tables, month), utc.strftime("%Y-%m-%dT%H:%M:%SZ"), Decimal(qty),
                Decimal(ticks) * Decimal("0.25"))  # fmt: skip


def _window(tables: FuturesTables, first: date, last: date) -> list[tuple[int, Decimal]]:
    s = tables.sessions.set_index("date")["close"]
    return [(int(s[pd.Timestamp(d)].timestamp()), Decimal(1)) for d in (first, last)]


def _market(tables: FuturesTables) -> Market:
    return market(tables, ROOT, roll_schedule(tables, ROOT, RULE))


def _day_trade(
    tables: FuturesTables, day: date, first: date, last: date, *, exit_ticks: int = BASE
) -> RunOutput:
    """Long one contract of the held month at 10:00, out at 15:45, no costs."""
    m = _held(tables, day)
    fills = [_fill(tables, 1, m, day, time(10), 1, BASE),
             _fill(tables, 2, m, day, time(15, 45), -1, exit_ticks)]  # fmt: skip
    return RunOutput(fills, _window(tables, first, last), "")


def _measure(
    out: RunOutput, tables: FuturesTables, seed: int = 1, slippage: int = 0, fee: str = "0",
    n_draws: int = 10_000,
) -> Decimal:  # fmt: skip
    meas = measure_random_entries(out, _market(tables), LEAN, slippage, Decimal(fee),
                                  np.random.default_rng(seed), n_draws)  # fmt: skip
    assert meas.value is not None
    return meas.value


# --- Pricing ---------------------------------------------------------------------------

DAY = date(2024, 2, 27)  # a regular session, March contract held


def _pnls(tables: FuturesTables, fills: list[Fill], slippage: int, fee: str) -> list[float]:
    m = _market(tables)
    last = _sessions(tables).index(date(2024, 3, 22))
    trades = trades_from_fills(fills, m, LEAN, slippage, last)
    return [trade_net_pnl(m, t, slippage, Decimal(fee)) for t in trades]


def test_short_two_contracts_with_slippage_and_commission_by_hand(flat: FuturesTables) -> None:
    t = _set(_set(flat, H24, DAY, time(11), BASE), H24, DAY, time(15, 45), BASE - 40)
    # Sell 2 at 17000.00 less 1 tick = 16999.75; buy back at 16990.00 plus 1 tick.
    fills = [_fill(t, 1, H24, DAY, time(11), -2, BASE - 1),
             _fill(t, 2, H24, DAY, time(15, 45), 2, BASE - 39)]  # fmt: skip
    # 2 x $20 x 9.50 points = $380, less 4 contract-sides x $2.25 = $371.
    assert _pnls(t, fills, 1, "2.25") == [371.0]


def test_a_fill_is_its_bars_open_never_its_close(flat: FuturesTables) -> None:
    # A fill timed 10:00 traded in the bar ending 10:00, at its open (decision 0054).
    t = _set(flat, H24, DAY, time(10), BASE + 4, close=BASE + 12)
    t = _set(t, H24, DAY, time(15, 45), BASE - 8, close=BASE + 20)
    fills = [_fill(t, 1, H24, DAY, time(10), 1, BASE + 4),
             _fill(t, 2, H24, DAY, time(15, 45), -1, BASE - 8)]  # fmt: skip
    assert _pnls(t, fills, 0, "0") == [-12 * 5.0]
    at_close = [_fill(t, 1, H24, DAY, time(10), 1, BASE + 12), fills[1]]
    with pytest.raises(ValueError, match="open of its bar"):
        _pnls(t, at_close, 0, "0")


def _offset(m: Market, session: int, day: date, at: time) -> int:
    minute = pd.Timestamp(datetime.combine(day, at, NY)).value // (60 * 10**9)
    return int(minute - m.opens[session])


def test_a_quiet_minute_takes_the_next_bar_that_traded_in_its_session(
    flat: FuturesTables,
) -> None:
    # June is thin in February. A draw landing on a minute June did not trade is priced
    # at the open of June's next bar, as a market order sent then would fill; after
    # June's last bar of the session there is no price, though June trades again in
    # the next session.
    end = _ends(flat)
    june = flat.bars[flat.bars["month"] == M24].assign(end=end)
    s = _sessions(flat)
    for day in s[1:]:
        own = june[(june["end"].dt.date == day) & (june["end"].dt.time > time(10))]
        own = own[own["end"].dt.time <= time(16)]["end"].dt.time.tolist()
        quiet = [q for q in own[1:] if (datetime.combine(day, q) - timedelta(minutes=1)).time()
                 not in own]  # fmt: skip
        if quiet:
            break
    else:
        pytest.fail("no February session with a quiet June minute")
    nxt = quiet[0]
    q = (datetime.combine(day, nxt) - timedelta(minutes=1)).time()
    t = _set(flat, M24, day, nxt, BASE + 12, close=BASE - 5)
    m, i, c = _market(t), s.index(day), _market(t).months.index(M24)
    priced, open_, ends = opens_from(m, np.array([c]), np.array([i]),
                                     np.array([_offset(m, i, day, q)]))  # fmt: skip
    assert priced[0] and open_[0] == BASE + 12 and ends[0] == _offset(m, i, day, nxt)
    last = june[
        (june["end"] > pd.Timestamp(m.opens[i] * 60 * 10**9, tz="UTC"))
        & (june["end"] <= pd.Timestamp(m.closes[i] * 60 * 10**9, tz="UTC"))
    ]["end"].max()
    after = int(last.value // (60 * 10**9) - m.opens[i]) + 1
    assert after <= m.closes[i] - m.opens[i]  # still inside the session
    priced, _, _ = opens_from(m, np.array([c]), np.array([i]), np.array([after]))
    assert not priced[0]


def test_a_fill_through_zero_closes_one_trade_and_opens_the_next(flat: FuturesTables) -> None:
    t = _set(_set(flat, H24, DAY, time(12), BASE + 4), H24, DAY, time(14), BASE - 4)
    fills = [_fill(t, 1, H24, DAY, time(10), 1, BASE),
             _fill(t, 2, H24, DAY, time(12), -2, BASE + 4),
             _fill(t, 3, H24, DAY, time(14), 1, BASE - 4)]  # fmt: skip
    # Long 10:00 to 12:00, +4 ticks; short 12:00 to 14:00, +8 ticks; $5 a tick.
    assert _pnls(t, fills, 0, "0") == [20.0, 40.0]


def test_a_position_open_at_the_end_is_valued_at_the_last_close_with_costs(
    flat: FuturesTables,
) -> None:
    last = date(2024, 3, 22)
    m = _held(flat, last)
    # The bar ending at the session's close: valued at its close, not its open.
    t = _set(flat, m, last, time(17), BASE - 30, close=BASE + 8)
    out = RunOutput([_fill(t, 1, m, last, time(10), 1, BASE + 1)], _window(t, DAY, last), "")
    assert _pnls(t, out.fills, 1, "1") == [(8 - 2) * 5.0 - 2.0]
    meas = measure_random_entries(out, _market(t), LEAN, 1, Decimal(1), np.random.default_rng(1))
    assert meas.details["positions_open_at_end"] == 1


def test_repriced_trades_add_up_to_the_reference_result(raw: FuturesTables) -> None:
    # engine/futures_reference.py matches LEAN fill for fill (decision 0026).
    schedule = roll_schedule(raw, ROOT, RULE)
    ref, fees = simulate(raw, ROOT, schedule, start=date(2024, 2, 13), end=date(2024, 3, 21),
                         slippage_ticks=1, commission=Decimal("2.25"))  # fmt: skip
    fills = [Fill(i, _symbol(raw, r.month), r.time_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                  Decimal(r.quantity), r.price) for i, r in enumerate(ref)]  # fmt: skip
    want = float(sum((-r.quantity * r.price * 20 for r in ref), Decimal(0)) - fees)
    got = _pnls(raw, fills, 1, "2.25")
    assert len(got) == len(ref) // 2 > 15
    assert {r.month for r in ref} == {H24, M24}  # across the March roll
    assert sum(got) == pytest.approx(want, abs=1e-6)


def _bad(t: FuturesTables) -> list[tuple[list[Fill], str]]:
    # At 1 tick of slippage a buy at 10:00 fills at BASE + 1 and a sell at BASE - 1.
    ok = _fill(t, 2, H24, DAY, time(15, 45), -1, BASE - 1)
    buy = _fill(t, 1, H24, DAY, time(10), 1, BASE + 1)
    return [
        ([_fill(t, 1, H24, DAY, time(10), 1, BASE + 2), ok], "slippage"),  # off by a tick
        ([_fill(t, 1, H24, DAY, time(10), 1, BASE - 1), ok], "slippage"),  # wrong direction
        ([replace(buy, time_utc=buy.time_utc.replace(":00Z", ":30Z")), ok], "minute boundary"),
        ([replace(buy, symbol="ES15H24"), ok], "not a contract of the trial's root"),
        ([replace(buy, symbol="NQ14H24"), ok], "not in the snapshot"),
        ([_fill(t, 1, H24, DAY, time(17, 30), 1, BASE + 1), ok], "outside the root's sessions"),
        ([replace(buy, quantity=Decimal("0.5")), ok], "whole number"),
        ([buy, _fill(t, 2, H24, DAY, time(11), 1, BASE + 1), ok], "adding to or reducing"),
    ]


def test_valid_fills_for_the_refusal_cases_are_accepted(flat: FuturesTables) -> None:
    # So each refusal below is caused by the one thing changed, not by the rest.
    buy = _fill(flat, 1, H24, DAY, time(10), 1, BASE + 1)
    ok = _fill(flat, 2, H24, DAY, time(15, 45), -1, BASE - 1)
    assert _pnls(flat, [buy, ok], 1, "0") == [-2 * 5.0]


@pytest.mark.parametrize("case", range(8))
def test_fills_that_cannot_be_priced_honestly_raise(flat: FuturesTables, case: int) -> None:
    fills, message = _bad(flat)[case]
    with pytest.raises(ValueError, match=message):
        _pnls(flat, fills, 1, "0")


# --- Draws -----------------------------------------------------------------------------


@pytest.mark.parametrize("best", [3, 15, 26])  # the window's first, a middle, its last
def test_best_session_inside_the_window_gives_p_near_one_over_the_eligible_sessions(
    flat: FuturesTables, best: int
) -> None:
    s = _sessions(flat)
    lo, hi = 3, 26
    t = flat
    for i, ticks in ((best, BASE + 10), (lo - 1, BASE + 50), (hi + 1, BASE + 50)):
        t = _set(t, _held(t, s[i]), s[i], time(15, 45), ticks)
    # Eligible: every session in the window except the early close, which ends at 13:00.
    window = s[lo : hi + 1]
    eligible = len(window) - len(set(window) & set(early_closes(flat, "CMES")))
    assert PRESIDENTS_DAY in window and eligible == len(window) - 1
    out = _day_trade(t, s[best], s[lo], s[hi], exit_ticks=BASE + 10)
    meas = measure_random_entries(out, _market(t), LEAN, 0, Decimal(0), np.random.default_rng(1))
    k = meas.details["n_draws_at_or_above"]
    # k ~ Binomial(10,000, 1/23): mean 435, standard deviation about 20.
    assert isinstance(k, int) and abs(k - 10_000 / eligible) <= 4.5 * 20
    assert meas.value == Decimal(k + 1) / Decimal(10_001)


def test_no_draw_lands_where_its_price_would_be_dishonest(flat: FuturesTables) -> None:
    # Every exit a draw must not use is priced far below the strategy's flat result, so
    # one leaked draw would put k below n. Ties count against the strategy: p = 1.
    s = _sessions(flat)
    lo, hi, low = 2, len(s) - 3, BASE - 400
    t = flat
    for i in (0, 1, len(s) - 2, len(s) - 1):  # outside the window
        t = _set(t, _held(t, s[i]), s[i], time(15, 45), low)
    # Presidents' Day closes at 13:00: a 15:45 exit would take the bar ending at 13:00.
    t = _set(t, _held(t, PRESIDENTS_DAY), PRESIDENTS_DAY, time(13), low)
    # The March contract stops at 09:30 on its last session; later exits would be stale.
    t = _set_day(t, H24, H24_LAST, low)
    assert _measure(_day_trade(t, s[6], s[lo], s[hi]), t) == 1

    # A nine-session hold from 4 March, the March contract's last session held, would
    # exit on 15 March, its last trading session: not eligible.
    i = s.index(date(2024, 3, 4))
    assert s[i + 9] == H24_LAST and _held(t, s[i]) == H24
    fills = [_fill(t, 1, M24, s[lo + 15], time(10), 1, BASE),
             _fill(t, 2, M24, s[lo + 24], time(15, 45), -1, BASE)]  # fmt: skip
    assert _measure(RunOutput(fills, _window(t, s[lo], s[hi]), ""), t) == 1


def test_draws_trade_the_contract_the_roll_rule_holds(flat: FuturesTables) -> None:
    # The strategy trades March after the roll to June, flat: P&L 0. June, the held
    # contract, exits low on every session, so every draw loses and p = 1 / (n + 1).
    # Draws on the strategy's own contract would tie at 0 instead.
    s = _sessions(flat)
    lo, hi = s.index(date(2024, 3, 6)), len(s) - 3
    t = flat
    for d in s[lo : hi + 1]:
        assert _held(t, d) == M24
        t = _set(t, M24, d, time(15, 45), BASE - 40)
    end = _ends(t)
    h24 = (t.bars["month"] == H24) & (end.dt.date == s[lo])
    first, last = (end[h24 & (end.dt.time >= time(10))].min().time(),
                   end[h24 & (end.dt.time <= time(15, 45))].max().time())  # fmt: skip
    fills = [_fill(t, 1, H24, s[lo], first, 1, BASE),
             _fill(t, 2, H24, s[lo], time(15, 45), -1, BASE)]  # fmt: skip
    assert first < last
    assert _measure(RunOutput(fills, _window(t, s[lo], s[hi]), ""), t) == Decimal(1) / 10_001


def test_a_bar_from_the_previous_session_never_prices_a_fill(flat: FuturesTables) -> None:
    # June is thin in February: find a session whose first June bar comes after the
    # open. A fill before that bar has no price in its session, even though June traded
    # in the session before.
    end = _ends(flat)
    june = flat.bars[flat.bars["month"] == M24].assign(end=end)
    sessions = flat.sessions.sort_values("date")
    for d, opened in zip(sessions["date"][1:], sessions["open"][1:], strict=True):
        own = june[(june["end"] > opened) & (june["end"].dt.date <= d.date())]
        if not own.empty and own["end"].min() > opened + pd.Timedelta(minutes=2):
            break
    else:
        pytest.fail("no session without an early June bar")
    at = (opened + pd.Timedelta(minutes=1)).tz_convert(NY)
    before = june[june["end"] < opened]["close"].iloc[-1]
    fills = [_fill(flat, 1, M24, at.date(), at.time(), 1, int(before)),
             _fill(flat, 2, M24, d.date(), time(15, 45), -1, BASE)]  # fmt: skip
    with pytest.raises(ValueError, match="open of its bar"):
        _pnls(flat, fills, 0, "0")


def test_ties_count_against_the_strategy(flat: FuturesTables) -> None:
    s = _sessions(flat)
    assert _measure(_day_trade(flat, s[10], s[3], s[26]), flat) == 1


def test_measurement_is_reproducible_from_the_seed(flat: FuturesTables) -> None:
    s = _sessions(flat)
    t = flat
    for i, ticks in ((8, BASE + 6), (12, BASE + 3), (20, BASE + 9)):
        t = _set(t, _held(t, s[i]), s[i], time(15, 45), ticks)
    out = _day_trade(t, s[12], s[3], s[26], exit_ticks=BASE + 3)
    assert _measure(out, t, seed=7) == _measure(out, t, seed=7)
    assert _measure(out, t, seed=7) != _measure(out, t, seed=8)


def test_details_hold_counts_and_stated_costs_only(flat: FuturesTables) -> None:
    s = _sessions(flat)
    m = _held(flat, s[10])
    fills = [_fill(flat, 1, m, s[10], time(10), 1, BASE + 1),
             _fill(flat, 2, m, s[10], time(15, 45), -1, BASE - 1)]  # fmt: skip
    out = RunOutput(fills, _window(flat, s[3], s[26]), "")
    meas = measure_random_entries(out, _market(flat), LEAN, 1, Decimal("2.25"),
                                  np.random.default_rng(1))  # fmt: skip
    assert meas.details == {
        "n_trades": 1, "n_draws": 10_000, "n_draws_at_or_above": 10_000,
        "positions_open_at_end": 0, "slippage_ticks": 1, "commission_per_contract": "2.25",
    }  # fmt: skip


def test_no_trades_no_window_or_a_trade_outside_it_raise(flat: FuturesTables) -> None:
    s = _sessions(flat)
    rng = np.random.default_rng(1)
    m = _market(flat)
    with pytest.raises(ValueError, match="no trades"):
        measure_random_entries(RunOutput([], _window(flat, s[3], s[26]), ""), m, LEAN, 0,
                               Decimal(0), rng)  # fmt: skip
    with pytest.raises(ValueError, match="window is unknown"):
        out = _day_trade(flat, s[10], s[3], s[26])
        measure_random_entries(RunOutput(out.fills, [], ""), m, LEAN, 0, Decimal(0), rng)
    with pytest.raises(ValueError, match="outside the backtest window"):
        measure_random_entries(_day_trade(flat, s[2], s[3], s[26]), m, LEAN, 0, Decimal(0), rng)


def test_runner_judges_it_against_the_owners_mark(flat: FuturesTables) -> None:
    s = _sessions(flat)

    def judge(output: RunOutput, tables: FuturesTables) -> Outcome:
        gate = gate_02_futures(output, tables, ROOT, RULE, LEAN, 0, Decimal(0),
                               np.random.default_rng(1))  # fmt: skip
        verdict = run_gates([gate], load_thresholds(2), mode=Mode.STANDARD,
                            applies=lambda _g: True)  # fmt: skip
        return verdict.results[0].result

    assert judge(_day_trade(flat, s[10], s[3], s[26]), flat) is Outcome.FAIL  # p = 1
    assert judge(RunOutput([], _window(flat, s[3], s[26]), ""), flat) is Outcome.ERROR
    no_root = replace(flat, roots=flat.roots.assign(root="OTHER"))
    assert judge(_day_trade(flat, s[10], s[3], s[26]), no_root) is Outcome.ERROR


# --- Calibration and power on synthetic data -------------------------------------------


@dataclass(frozen=True)
class Year:
    tables: FuturesTables
    m: Market
    held: dict[date, int]  # the roll schedule
    opens: dict[tuple[int, int], int]  # (month, bar end in ns) -> open in ticks
    days: list[date]  # sessions without an early close
    window: list[tuple[int, Decimal]]


@pytest.fixture(scope="module")
def year() -> Year:
    tables = generate(np.random.default_rng(11), date(2023, 1, 3), date(2023, 12, 29)).tables
    schedule = roll_schedule(tables, ROOT, RULE)
    end = _ends(tables).astype("int64")
    s = _sessions(tables)
    return Year(
        tables, _market(tables),
        {d.date(): int(m) for d, m in zip(schedule["date"], schedule["month"], strict=True)},
        dict(zip(zip(tables.bars["month"], end, strict=True), tables.bars["open"], strict=True)),
        [d for d in s if d not in set(early_closes(tables, "CMES"))],
        _window(tables, s[0], s[-1]),
    )  # fmt: skip


def _strategy(y: Year, rng: np.random.Generator, *, peek: bool = False) -> RunOutput:
    """Day trades on the held contract every one to three sessions (60 to 80 kept with
    ``peek``, still below gate 00's minimum), at random times and directions, with
    1 tick slippage. With ``peek`` a trade is kept only if it moves its way by the exit:
    a strategy that sees the future."""
    fills: list[Fill] = []
    i = int(rng.integers(0, 5))
    while i < len(y.days):
        day = y.days[i]
        month = y.held[day]
        a, b = sorted(rng.choice(np.arange(10 * 60, 16 * 60), size=2, replace=False))
        side = int(rng.choice([-1, 1]))
        points = [pd.Timestamp(datetime.combine(day, time(int(x) // 60, int(x) % 60), NY))
                  for x in (a, b)]  # fmt: skip
        entry, exit_ = (y.opens[(month, p.value)] for p in points)
        if not peek or side * (exit_ - entry) > 0:
            for p, q, c in ((points[0], side, entry), (points[1], -side, exit_)):
                fills.append(Fill(len(fills), _symbol(y.tables, month),
                                  p.tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%SZ"),
                                  Decimal(q), Decimal(int(c) + q) * Decimal("0.25")))  # fmt: skip
        i += int(rng.integers(1, 4))
    return RunOutput(fills, y.window, "")


def _p(out: RunOutput, m: Market, rng: np.random.Generator, n_draws: int = 2_000) -> float:
    meas = measure_random_entries(out, m, LEAN, 1, Decimal("2.25"), rng, n_draws)
    assert meas.value is not None
    return float(meas.value)


def test_a_strategy_with_no_edge_passes_at_most_about_five_percent_of_the_time(
    year: Year,
) -> None:
    # Entries, times and directions are random, the null hypothesis itself, so p centres
    # on 0.5 (sd of the mean over 200 strategies about 0.02) and about 5% pass.
    ps = []
    for seed in range(200):
        rng = np.random.default_rng(seed)
        ps.append(_p(_strategy(year, rng), year.m, rng))
    assert np.mean(np.array(ps) <= 0.05) <= 0.08
    assert 0.45 <= np.mean(ps) <= 0.55


def test_a_strategy_that_sees_the_future_is_not_random(
    year: Year,
) -> None:
    for seed in range(5):
        rng = np.random.default_rng(seed)
        assert _p(_strategy(year, rng, peek=True), year.m, rng, 10_000) <= 0.001
