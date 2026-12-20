"""Gate 03 on futures: the trial's own trades repriced at higher costs and one bar late.

Why it matters: the gate asks whether the edge survives costs being underestimated
(decision 0010: Sharpe at 2x cost > 0). docs/03 doubles both slippage ticks and
commission for futures. The owner chose repricing over engine reruns (decision 0030),
which is exact only when the trades do not depend on costs: the stressed equity must
equal the trial's equity less each fill's extra cost from the moment it is paid, worked
out here by hand and, in LEAN, against an actual run at twice the costs. One bar late
means the same contract's next traded bar, so a quiet minute is no free delay. A
sizing rule the repricing cannot honour, or a fill it cannot price, is an error.
"""

import itertools
import math
from dataclasses import replace
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from engine.futures_reference import early_closes
from engine.lean_futures import LEAN_FUTURES, contracts_parameter, write_lean_futures
from engine.runner import FUTURES_CME_MOUNT, Fill, RunOutput, futures_session_closes, run_backtest
from pipeline.gates.baseline_futures import Market, market
from pipeline.gates.costs import gate_03_futures, measure_costs
from pipeline.gates.runner import Mode, Outcome, run_gates
from pipeline.gates.thresholds import load_thresholds
from pipeline.marketdata.futures import FuturesTables
from pipeline.marketdata.rolls import SessionsBeforeLastTrade, roll_schedule
from pipeline.marketdata.synthetic_futures import generate

NY = ZoneInfo("America/New_York")
ROOT, LEAN = "SYN_NQ", "NQ"
RULE = SessionsBeforeLastTrade(8)
BASE = 68_000
H24, M24 = 202403, 202406
SYMBOL = {H24: "NQ15H24", M24: "NQ21M24"}
DAY = date(2024, 2, 27)
ALGORITHM = Path(__file__).resolve().parents[3] / "engine/algorithms/nq_opening_range"


@pytest.fixture(scope="module")
def raw() -> FuturesTables:
    return generate(np.random.default_rng(1), date(2024, 2, 12), date(2024, 3, 22)).tables


@pytest.fixture
def flat(raw: FuturesTables) -> FuturesTables:
    b = raw.bars.copy()
    b[["open", "high", "low", "close"]] = BASE
    return replace(raw, bars=b)


def _ends(t: FuturesTables) -> pd.Series:
    return (t.bars["time"] + pd.Timedelta(minutes=1)).dt.tz_convert(NY)


def _set(
    t: FuturesTables, month: int, day: date, at: time, ticks: int, close: int | None = None
) -> FuturesTables:
    """The bar ending ``at`` opens at ``ticks`` and closes at ``close`` (or ``ticks``)."""
    b, end = t.bars.copy(), _ends(t)
    hit = (b["month"] == month) & (end.dt.date == day) & (end.dt.time == at)
    assert hit.sum() == 1
    last = ticks if close is None else close
    b.loc[hit, ["open", "high", "low", "close"]] = [ticks, max(ticks, last), min(ticks, last), last]
    return replace(t, bars=b)


def _fill(oid: int, month: int, day: date, at: time, qty: int, ticks: int) -> Fill:
    utc = datetime.combine(day, at, NY).astimezone(ZoneInfo("UTC"))
    return Fill(oid, SYMBOL[month], utc.strftime("%Y-%m-%dT%H:%M:%SZ"), Decimal(qty),
                Decimal(ticks) * Decimal("0.25"))  # fmt: skip


def _closes(t: FuturesTables, days: list[date]) -> list[int]:
    c = t.sessions.set_index("date")["close"]
    return [int(c[pd.Timestamp(d)].timestamp()) for d in days]


def _m(t: FuturesTables) -> Market:
    return market(t, ROOT, roll_schedule(t, ROOT, RULE))


def _sharpe(values: list[float]) -> float:
    """Annualised Sharpe by hand: simple returns, mean / sd (ddof 1) x sqrt(252), 0013."""
    r = [b / a - 1 for a, b in itertools.pairwise(values)]
    mean = sum(r) / len(r)
    sd = math.sqrt(sum((x - mean) ** 2 for x in r) / (len(r) - 1))
    return mean / sd * math.sqrt(252)


DAYS = [date(2024, 2, 23), date(2024, 2, 26), DAY, date(2024, 2, 28), date(2024, 2, 29)]
EQUITY = [100_000.0, 100_400.0, 100_200.0, 101_000.0, 100_900.0]


def _out(t: FuturesTables, fills: list[Fill]) -> RunOutput:
    eq = [(s, Decimal(repr(v))) for s, v in zip(_closes(t, DAYS), EQUITY, strict=True)]
    return RunOutput(fills, eq, "")


def _round_trip(t: FuturesTables, qty: int = 1) -> list[Fill]:
    # Long at 10:00 and out at 15:45 on DAY, at 1 tick of slippage.
    return [
        _fill(1, H24, DAY, time(10), qty, BASE + 1),
        _fill(2, H24, DAY, time(15, 45), -qty, BASE - 1),
    ]


def test_twice_and_three_times_the_costs_by_hand(flat: FuturesTables) -> None:
    m = measure_costs(_out(flat, _round_trip(flat, 2)), _m(flat), LEAN, 1, Decimal("2.25"))
    # Per contract per fill: 1 tick x $5 + $2.25 = $7.25. Two fills of 2 contracts: $29
    # more at 2x, paid on DAY before its close; $58 more at 3x.
    at_2x = EQUITY[:2] + [v - 29 for v in EQUITY[2:]]
    at_3x = EQUITY[:2] + [v - 58 for v in EQUITY[2:]]
    assert float(m.value or 0) == pytest.approx(_sharpe(at_2x), rel=1e-12)
    assert float(m.details["sharpe_at_3x_cost"]) == pytest.approx(_sharpe(at_3x), rel=1e-12)  # type: ignore[arg-type]
    assert m.details["n_fills"] == 2


def test_one_bar_late_takes_the_next_bars_open(flat: FuturesTables) -> None:
    t = _set(flat, H24, DAY, time(10, 1), BASE + 4, close=BASE + 30)
    t = _set(t, H24, DAY, time(15, 46), BASE - 2, close=BASE - 30)
    m = measure_costs(_out(t, _round_trip(t)), _m(t), LEAN, 1, Decimal("2.25"))
    # The buy fills at 10:01's open + 1 tick: 4 ticks worse, $20. The sell at 15:46's
    # open - 1 tick: 2 ticks worse, $10 (decision 0054). Costs stay at 1x.
    late = EQUITY[:2] + [v - 30 for v in EQUITY[2:]]
    assert float(m.details["sharpe_one_bar_late"]) == pytest.approx(_sharpe(late), rel=1e-12)  # type: ignore[arg-type]
    assert m.details["fills_not_delayed"] == 0


def test_a_quiet_minute_is_no_free_delay(flat: FuturesTables) -> None:
    # June is thin in February. Find a session where its last bar at or before 15:45 and
    # its next bar are more than a minute apart: an exit filled in the first, one bar
    # late, is the next traded bar.
    end = _ends(flat)
    june = flat.bars[flat.bars["month"] == M24].assign(end=end)

    def gap(d: date) -> tuple[pd.Timestamp, pd.Timestamp, time] | None:
        day = june[june["end"].dt.date == d]
        before = day[day["end"].dt.time <= time(15, 45)]["end"]
        after = day[day["end"].dt.time > time(15, 45)]["end"]
        opening = day[day["end"].dt.time >= time(10)]["end"]
        if before.empty or after.empty or opening.empty:
            return None
        if after.min() - before.max() <= pd.Timedelta(minutes=1):
            return None
        return before.max(), after.min(), opening.min().time()

    found = [(d, g) for d in DAYS[1:4] if (g := gap(d)) is not None]
    assert found, "no quiet minute after 15:45 in the test data"
    day, (before, after, entry) = found[0]
    days = list(DAYS)
    t = _set(flat, M24, day, after.time(), BASE + 8)
    fills = [_fill(1, M24, day, entry, -1, BASE), _fill(2, M24, day, before.time(), 1, BASE)]
    m = measure_costs(_out(t, fills), _m(t), LEAN, 0, Decimal(0))
    # Bought back 8 ticks higher, $40, from that session's close on.
    late = [v - (40 if d >= day else 0) for d, v in zip(days, EQUITY, strict=True)]
    assert float(m.details["sharpe_one_bar_late"]) == pytest.approx(_sharpe(late), rel=1e-12)  # type: ignore[arg-type]


def test_a_fill_with_no_later_bar_in_its_session_stays_and_is_counted(flat: FuturesTables) -> None:
    fills = [_fill(1, H24, DAY, time(10), 1, BASE), _fill(2, H24, DAY, time(17), -1, BASE)]
    m = measure_costs(_out(flat, fills), _m(flat), LEAN, 0, Decimal("2.25"))
    assert m.details["fills_not_delayed"] == 1
    # The 17:00 fill is at the session's close, so its extra $2.25 at 2x is in that
    # session's equity, as is the 10:00 fill's.
    at_2x = EQUITY[:2] + [v - 4.5 for v in EQUITY[2:]]
    assert float(m.value or 0) == pytest.approx(_sharpe(at_2x), rel=1e-12)


def test_break_even_multiple_by_hand(flat: FuturesTables) -> None:
    # Net over the window: 100,900 - 100,000 = $900. Stated costs of the window's fills:
    # two fills x $7.25 = $14.50. Break-even at 1 + 900 / 14.5 = 63.07 times the costs.
    m = measure_costs(_out(flat, _round_trip(flat)), _m(flat), LEAN, 1, Decimal("2.25"))
    assert m.details["break_even_cost_multiple"] == "63.07"
    # A fill before the first close is already in the first equity value: not counted.
    early = [
        _fill(1, H24, DAYS[0], time(10), 1, BASE + 1),
        _fill(2, H24, DAYS[0], time(15, 45), -1, BASE - 1),
    ]
    m = measure_costs(_out(flat, early), _m(flat), LEAN, 1, Decimal("2.25"))
    assert m.details["break_even_cost_multiple"] is None


def test_details_hold_statistics_counts_and_stated_costs(flat: FuturesTables) -> None:
    m = measure_costs(_out(flat, _round_trip(flat)), _m(flat), LEAN, 1, Decimal("2.25"))
    assert set(m.details) == {
        "sharpe_at_3x_cost", "sharpe_one_bar_late", "break_even_cost_multiple", "n_fills",
        "fills_not_delayed", "slippage_ticks", "commission_per_contract",
    }  # fmt: skip
    assert (m.details["slippage_ticks"], m.details["commission_per_contract"]) == (1, "2.25")


def _judge(
    t: FuturesTables, out: RunOutput, scheme: object = "fixed_contracts", slip: int = 1
) -> Outcome:
    gate = gate_03_futures(out, t, ROOT, RULE, LEAN, slip, Decimal("2.25"), scheme)
    return (
        run_gates([gate], load_thresholds(2), mode=Mode.STANDARD, applies=lambda _g: True)
        .results[0]
        .result
    )


def test_runner_judges_it_against_the_owners_mark(flat: FuturesTables) -> None:
    assert _judge(flat, _out(flat, _round_trip(flat))) is Outcome.PASS  # rising equity
    # An equity curve that just beats 1x costs loses at 2x: per-session gains of $15
    # against $14.50 extra cost a session.
    days = [d.date() for d in flat.sessions["date"]][3:13]
    fills, equity, value = [], [], 100_000.0
    for i, d in enumerate(days):
        fills += [
            _fill(2 * i, H24, d, time(10), 1, BASE + 1),
            _fill(2 * i + 1, H24, d, time(11), -1, BASE - 1),
        ]
        value += 15.0 if i % 2 else 13.0
        equity.append((_closes(flat, [d])[0], Decimal(repr(value))))
    assert _judge(flat, RunOutput(fills, equity, "")) is Outcome.FAIL


def test_what_cannot_be_repriced_honestly_is_an_error(flat: FuturesTables) -> None:
    out = _out(flat, _round_trip(flat))
    assert _judge(flat, out, scheme="equal_weight") is Outcome.ERROR
    assert _judge(flat, out, slip=2) is Outcome.ERROR  # fills not at the stated slippage
    assert _judge(flat, RunOutput(out.fills, out.equity[:2], "")) is Outcome.ERROR


@pytest.mark.lean
def test_repricing_equals_a_lean_run_at_twice_the_costs(raw: FuturesTables, tmp_path: Path) -> None:
    # The opening-range strategy's trades do not depend on costs, so LEAN at 2 ticks and
    # $4.50 must give, session by session, the 1x equity less the repriced extra costs.
    start, end = date(2024, 2, 13), date(2024, 3, 21)
    schedule = roll_schedule(raw, ROOT, RULE)
    cme = write_lean_futures(
        raw, ROOT, LEAN_FUTURES["NQ"], tmp_path / "data", margin=(20_000, 18_000)
    )
    s = raw.sessions[
        (raw.sessions["date"].dt.date >= start) & (raw.sessions["date"].dt.date <= end)
    ]
    sessions = [(d.date(), c.to_pydatetime()) for d, c in zip(s["date"], s["close"], strict=True)]

    def run(slippage: str, fee: str, name: str) -> RunOutput:
        params = {
            "start": start.isoformat(), "end": end.isoformat(), "cash": "1000000",
        "range_minutes": "30",
            "slippage_ticks": slippage, "commission": fee, "lean_future": "NQ",
            "contracts": contracts_parameter(raw, ROOT, schedule, start, end),
            "skip": ",".join(d.isoformat() for d in early_closes(raw, "CMES") if start <= d <= end),
        }  # fmt: skip
        out = run_backtest(lean_data=cme, algorithm=ALGORITHM, parameters=params,
                           work=tmp_path / name, data_mount=FUTURES_CME_MOUNT)  # fmt: skip
        return futures_session_closes(out, sessions)

    once, twice = run("1", "2.25", "x1"), run("2", "4.50", "x2")
    assert len(once.fills) == len(twice.fills) > 30
    m = measure_costs(once, _m(raw), LEAN, 1, Decimal("2.25"))
    lean_2x = [float(v) for _, v in twice.equity]
    assert float(m.value or 0) == pytest.approx(_sharpe(lean_2x), rel=1e-9)
