"""Gate 07 on futures: year share, crisis periods, volatility regimes (decision 0034).

Why it matters: gate 07 is what stops a strategy whose whole result came from one year
or one kind of market. A year share computed from the wrong baseline, a crisis measured
from the wrong close, or a volatility that looked at the session it classifies would
pass strategies the owner's mark is meant to stop, or describe them wrongly.
"""

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from engine.runner import RunOutput
from pipeline.gates.baseline_futures import Market, market
from pipeline.gates.regimes import (
    CRISIS_PERIODS_VERSION,
    VOLATILITY_LOOKBACK,
    CrisisPeriods,
    load_crisis_periods,
    market_volatility,
    measure_regimes,
)
from pipeline.gates.runner import Gate, Measurement, Mode, Outcome, run_gates
from pipeline.gates.thresholds import load_thresholds
from pipeline.marketdata.futures import FuturesTables
from pipeline.marketdata.rolls import SessionsBeforeLastTrade, roll_schedule
from pipeline.marketdata.synthetic_futures import generate

ROOT = "SYN_NQ"
CASH = Decimal(1000)


@pytest.fixture(scope="module")
def tables() -> FuturesTables:
    return generate(np.random.default_rng(2), date(2023, 11, 1), date(2024, 2, 28)).tables


@pytest.fixture(scope="module")
def mkt(tables: FuturesTables) -> Market:
    return market(tables, ROOT, roll_schedule(tables, ROOT, SessionsBeforeLastTrade(8)))


@pytest.fixture(scope="module")
def labels(tables: FuturesTables) -> list[date]:
    return [d.date() for d in pd.DatetimeIndex(tables.sessions.sort_values("date")["date"])]


def _output(mkt: Market, labels: list[date], values: dict[date, int]) -> RunOutput:
    """Equity at the close of each session in ``values`` (consecutive sessions)."""
    pos = {d: i for i, d in enumerate(labels)}
    return RunOutput([], [(int(mkt.closes[pos[d]]) * 60, Decimal(v)) for d, v in values.items()],
                     "")  # fmt: skip


def _periods(*rows: tuple[str, str, str]) -> CrisisPeriods:
    return CrisisPeriods.model_validate_json(json.dumps({"version": 1, "note": "", "periods": [
        {"name": n, "start": a, "end": b} for n, a, b in rows]}))  # fmt: skip


def _regimes(m: Measurement) -> tuple[int, dict[str, dict[str, str]]]:
    """(unclassified sessions, terciles with every value as a string)."""
    reg = m.details["volatility_regimes"]
    assert isinstance(reg, dict)
    unclassified, terciles = reg["unclassified_sessions"], reg["terciles"]
    assert isinstance(unclassified, int) and isinstance(terciles, dict)
    out: dict[str, dict[str, str]] = {}
    for name, t in terciles.items():
        assert isinstance(t, dict)
        out[name] = {k: str(v) for k, v in t.items()}
    return unclassified, out


NONE = _periods(("elsewhere", "2011-07-22", "2011-10-03"))


def _window(labels: list[date], first: str, last: str) -> list[date]:
    return [d for d in labels if date.fromisoformat(first) <= d <= date.fromisoformat(last)]


def test_year_share_counts_from_cash_and_includes_part_years(
    mkt: Market, labels: list[date]
) -> None:
    days = _window(labels, "2023-12-27", "2024-01-03")  # 27, 28, 29 Dec; 2, 3 Jan
    # 2023: 1000 -> 1100 (+100, the first session counted from the cash). 2024: +300.
    out = _output(mkt, labels, dict(zip(days, [1050, 1080, 1100, 1300, 1400], strict=True)))
    m = measure_regimes(out, mkt, labels, CASH, NONE)
    assert m.statistic == "largest_year_profit_share"
    assert m.value == Decimal("0.75")
    assert m.details["years"] == [{"year": 2023, "pnl": "100"}, {"year": 2024, "pnl": "300"}]
    assert m.details["total_pnl"] == "400" and m.details["total_not_positive"] is False


def test_a_losing_year_raises_the_share_above_one(mkt: Market, labels: list[date]) -> None:
    days = _window(labels, "2023-12-28", "2024-01-02")
    out = _output(mkt, labels, dict(zip(days, [1060, 1100, 1050], strict=True)))
    assert measure_regimes(out, mkt, labels, CASH, NONE).value == Decimal(2)  # 100 / 50


@pytest.mark.parametrize("final", [1000, 900])
def test_no_total_profit_is_a_share_of_one_and_fails(
    mkt: Market, labels: list[date], final: int
) -> None:
    days = _window(labels, "2023-12-28", "2024-01-02")
    out = _output(mkt, labels, dict(zip(days, [1100, 1050, final], strict=True)))
    m = measure_regimes(out, mkt, labels, CASH, NONE)
    assert m.value == Decimal(1) and m.details["total_not_positive"] is True
    verdict = run_gates([Gate("07", lambda: m)], load_thresholds(2), mode=Mode.STANDARD,
                        applies=lambda _g: True)  # fmt: skip
    assert verdict.results[0].result is Outcome.FAIL


@pytest.mark.parametrize(("pnl_2023", "outcome"), [(100, Outcome.FAIL), (150, Outcome.PASS)])
def test_judged_against_the_half_mark(
    mkt: Market, labels: list[date], pnl_2023: int, outcome: Outcome
) -> None:
    days = _window(labels, "2023-12-29", "2024-01-02")
    # 2024 earns 150; 2023 earns 100 (share 0.6, fails) or 150 (0.5, passes at <= 0.5).
    out = _output(mkt, labels, dict(zip(days, [1000 + pnl_2023, 1150 + pnl_2023], strict=True)))
    m = measure_regimes(out, mkt, labels, CASH, NONE)
    verdict = run_gates([Gate("07", lambda: m)], load_thresholds(2), mode=Mode.STANDARD,
                        applies=lambda _g: True)  # fmt: skip
    assert verdict.results[0].result is outcome


def test_crisis_periods_full_partial_and_absent(mkt: Market, labels: list[date]) -> None:
    days = _window(labels, "2024-01-08", "2024-01-19")  # ten sessions
    values = [1010, 1040, 1000, 960, 990, 1100, 1050, 1080, 1020, 1090]
    out = _output(mkt, labels, dict(zip(days, values, strict=True)))
    periods = _periods(("inside", "2024-01-10", "2024-01-12"),  # sessions 10, 11, 12
                       ("edge", "2024-01-03", "2024-01-09"),  # window starts on the 8th
                       ("before", "2023-12-01", "2023-12-05"))  # fmt: skip
    crises = measure_regimes(out, mkt, labels, CASH, periods).details["crisis_periods"]
    # inside: from the 9th's close 1040 to 1000, 960, 990: P&L -50, worst 960 / 1040.
    # edge: from the cash 1000 to 1010, 1040: P&L +40, no drawdown.
    assert crises == [
        {"name": "inside", "coverage": "full", "sessions": 3, "pnl": "-50",
         "max_drawdown": str(1 - Decimal(960) / Decimal(1040))},
        {"name": "edge", "coverage": "partial", "sessions": 2, "pnl": "40",
         "max_drawdown": "0"},
        {"name": "before", "coverage": "not_in_window"},
    ]  # fmt: skip


def test_volatility_uses_only_the_previous_sessions_of_the_held_contract(
    tables: FuturesTables, mkt: Market, labels: list[date]
) -> None:
    vol = market_volatility(mkt)
    # Independently: each session's close of the contract held that session, from the
    # bars, and the held contract's close the session before.
    sched = roll_schedule(tables, ROOT, SessionsBeforeLastTrade(8)).set_index("date")["month"]
    s = tables.sessions.sort_values("date").reset_index(drop=True)
    bars = tables.bars[tables.bars["root"] == ROOT]

    def close(month: int, k: int) -> float:
        b = bars[(bars["month"] == month) & (bars["time"] >= s["open"][k])
                 & (bars["time"] < s["close"][k])]  # fmt: skip
        return float(b.sort_values("time")["close"].iloc[-1])

    k = 40
    rets = []
    for j in range(k - VOLATILITY_LOOKBACK, k):
        month = int(sched[s["date"][j]])
        rets.append(np.log(close(month, j) / close(month, j - 1)))
    assert vol[k] == pytest.approx(float(np.std(rets, ddof=1)), rel=1e-12)
    assert np.all(np.isnan(vol[: VOLATILITY_LOOKBACK + 1]))
    assert not np.any(np.isnan(vol[VOLATILITY_LOOKBACK + 1 :]))


def test_regime_terciles_split_the_window(mkt: Market, labels: list[date]) -> None:
    days = labels[10:70]  # the first eleven sessions have no volatility yet
    rng = np.random.default_rng(3)
    values = [int(v) for v in 1000 + np.cumsum(rng.integers(-20, 25, len(days)))]
    out = _output(mkt, labels, dict(zip(days, values, strict=True)))
    unclassified, terciles = _regimes(measure_regimes(out, mkt, labels, CASH, NONE))
    assert unclassified == VOLATILITY_LOOKBACK + 1 - 10
    counts = [int(t["sessions"]) for t in terciles.values()]
    assert sum(counts) == len(days) - unclassified
    assert max(counts) - min(counts) <= 1
    first = values[VOLATILITY_LOOKBACK - 10] - 1000  # P&L of the first 11 sessions
    pnl = sum(Decimal(t["pnl"]) for t in terciles.values())
    assert pnl + first == values[-1] - 1000


def test_details_say_what_is_not_built(mkt: Market, labels: list[date]) -> None:
    out = _output(mkt, labels, {labels[30]: 1010})
    d = measure_regimes(out, mkt, labels, CASH, NONE).details
    assert d["related_markets"] == d["neighbouring_timeframes"] == "not built (decision 0034)"
    assert d["crisis_periods_version"] == 1


def test_equity_off_a_session_close_or_empty_is_an_error(mkt: Market, labels: list[date]) -> None:
    off = RunOutput([], [(int(mkt.closes[30]) * 60 - 60, Decimal(1))], "")
    with pytest.raises(ValueError, match="session close"):
        measure_regimes(off, mkt, labels, CASH, NONE)
    with pytest.raises(ValueError, match="no equity"):
        measure_regimes(RunOutput([], [], ""), mkt, labels, CASH, NONE)


def test_crisis_config_loads_and_refuses_bad_files(tmp_path: Path) -> None:
    v1 = load_crisis_periods(CRISIS_PERIODS_VERSION)
    assert len(v1.periods) == 8 and v1.periods[4].name == "covid_2020"
    bad = {
        "2.json": '{"version": 2, "note": "", "periods": [{"name": "a", "start": "2020-02-02",'
                  ' "end": "2020-02-01"}]}',
        "3.json": '{"version": 3, "note": "", "periods": [{"name": "a", "start": "2020-02-01",'
                  ' "end": "2020-02-01"}, {"name": "a", "start": "2021-02-01",'
                  ' "end": "2021-02-01"}]}',
        "4.json": '{"version": 5, "note": "", "periods": [{"name": "a", "start": "2020-02-01",'
                  ' "end": "2020-02-01"}]}',
        "6.json": '{"version": 6, "note": "", "periods": []}',
    }  # fmt: skip
    for name, text in bad.items():
        (tmp_path / name).write_text(text)
        with pytest.raises(ValueError):
            load_crisis_periods(int(name.split(".")[0]), tmp_path)


def test_regime_pnl_counts_the_first_session_from_the_cash(mkt: Market, labels: list[date]) -> None:
    days = labels[30:60]  # every session classified
    values = [1100 + 5 * i for i in range(len(days))]  # the first session earns 100
    out = _output(mkt, labels, dict(zip(days, values, strict=True)))
    unclassified, terciles = _regimes(measure_regimes(out, mkt, labels, CASH, NONE))
    assert unclassified == 0
    assert sum(Decimal(t["pnl"]) for t in terciles.values()) == values[-1] - 1000
