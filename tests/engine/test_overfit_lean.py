"""The many-knob overfit fixture trades exactly the rule in its header (A2 exit harness).

Why it matters: the harness claims the gates reject the best of hundreds of settings
of a rule with no edge. If the fixture read a price from the future, gate 00 would
reject it for the wrong reason, and if its knobs did not do what they say, the search
would not be the search the harness reports. The reference is written from the header's
rule, not from the algorithm's code, and LEAN must agree fill for fill.
The LEAN test needs Docker and is marked ``lean``.
"""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

from engine.lean_futures import LEAN_FUTURES, write_lean_futures
from engine.runner import FUTURES_CME_MOUNT, run_backtest
from pipeline.exit_harness import OVERFIT, overfit_spec
from pipeline.futures_trial import CASH, MARGIN, opening_range_parameters
from pipeline.gates.futures import roll_rule
from pipeline.marketdata.futures import FuturesTables, read_futures_snapshot
from pipeline.marketdata.rolls import roll_schedule
from pipeline.marketdata.synthetic_futures import build_futures_snapshot

NY = "America/New_York"
START, END = date(2024, 1, 3), date(2024, 2, 28)
TICK, SLIP = Decimal("0.25"), Decimal("0.25")  # the runs below set 1 tick of slippage


def _round_trip(
    b: pd.DataFrame, day: date, sent: pd.Timestamp, side: int, due: pd.Timestamp
) -> list[tuple[pd.Timestamp, int, Decimal]]:
    """The header's fills for an entry sent on the bar ending ``sent``: each market
    order fills at the open of the next bar that traded, plus or minus the slippage.
    The exit is sent on the first bar ending at or after ``due`` and before 15:45, or
    at 15:45; an entry whose fill would come after 15:45 is cancelled."""
    close_out = pd.Timestamp.combine(day, time(15, 45)).tz_localize(NY)

    def fill(after: pd.Timestamp, quantity: int) -> tuple[pd.Timestamp, int, Decimal]:
        bar = b[b["end"] > after].iloc[0]
        return (bar["end"].tz_convert("UTC"), quantity,
                Decimal(int(bar["open"])) * TICK + quantity * SLIP)  # fmt: skip

    entry = fill(sent, side)
    if entry[0] > close_out:
        return []
    exits = b[(b["end"] >= due) & (b["end"] < close_out)]
    return [entry, fill(exits.iloc[0]["end"] if not exits.empty else close_out, -side)]


def _reference(
    tables: FuturesTables, skip: set[date], knobs: dict[str, int]
) -> list[tuple[pd.Timestamp, int, Decimal]]:
    schedule = roll_schedule(tables, "SYN_NQ", roll_rule(overfit_spec()))
    held = dict(zip((d.date() for d in schedule["date"]), schedule["month"], strict=True))
    bars = tables.bars[tables.bars["root"] == "SYN_NQ"]
    end = (bars["time"] + pd.Timedelta(minutes=1)).dt.tz_convert(NY)
    bars = bars.assign(end=end, day=end.dt.date, at=end.dt.time)
    decide_at = (datetime.combine(START, time(9, 30))
                 + timedelta(minutes=knobs["entry_minute"])).time()  # fmt: skip
    fills: list[tuple[pd.Timestamp, int, Decimal]] = []
    for day, month in held.items():
        if not START <= day <= END or day in skip:
            continue
        b = bars[(bars["month"] == month) & (bars["day"] == day) & (bars["at"] > time(9, 30))]
        decisions = b[(b["at"] >= decide_at) & (b["at"] <= time(15, 30))]
        if decisions.empty:
            continue
        bar = decisions.iloc[0]
        before = b[b["end"] <= bar["end"] - pd.Timedelta(minutes=knobs["lookback_minutes"])]
        if before.empty:
            continue
        move = int(bar["close"]) - int(before.iloc[-1]["close"])  # in ticks
        if move == 0 or abs(move) * 10 < knobs["threshold_tenths"]:
            continue
        side = 1 if move > 0 else -1
        due = bar["end"] + pd.Timedelta(minutes=knobs["hold_minutes"])
        fills.extend(_round_trip(b, day, bar["end"], side, due))
    return fills


@pytest.fixture(scope="module")
def market(tmp_path_factory: pytest.TempPathFactory) -> tuple[FuturesTables, dict[str, str], Path]:
    root = tmp_path_factory.mktemp("overfit")
    build_futures_snapshot(root / "snap", seed=4, start=date(2024, 1, 2), end=date(2024, 2, 29))
    tables = read_futures_snapshot(root / "snap").tables
    params = opening_range_parameters(tables, overfit_spec(), start=START, end=END,
                                      cash=CASH, margin=MARGIN, lean_future="NQ")  # fmt: skip
    lean = write_lean_futures(tables, "SYN_NQ", LEAN_FUTURES["NQ"], root / "lean", margin=MARGIN)
    return tables, params, lean


@pytest.mark.lean
@pytest.mark.parametrize(
    ("knobs", "trades"),
    [
        ({"entry_minute": 60, "lookback_minutes": 30, "threshold_tenths": 20,
          "hold_minutes": 60}, True),
        ({"entry_minute": 150, "lookback_minutes": 120, "threshold_tenths": 40,
          "hold_minutes": 10}, True),
        ({"entry_minute": 300, "lookback_minutes": 5, "threshold_tenths": 0,
          "hold_minutes": 120}, True),
        # The lookback reaches before the open: never trades.
        ({"entry_minute": 5, "lookback_minutes": 120, "threshold_tenths": 0,
          "hold_minutes": 10}, False),
    ],
)  # fmt: skip
def test_lean_trades_the_stated_rule(
    market: tuple[FuturesTables, dict[str, str], Path], tmp_path: Path,
    knobs: dict[str, int], trades: bool,
) -> None:  # fmt: skip
    tables, params, lean = market
    run = {**params, **{k: str(v) for k, v in knobs.items()}, "slippage_ticks": "1"}
    out = run_backtest(lean_data=lean, algorithm=OVERFIT, parameters=run,
                       work=tmp_path / "run", data_mount=FUTURES_CME_MOUNT)  # fmt: skip
    skip = {date.fromisoformat(d) for d in params["skip"].split(",") if d}
    want = _reference(tables, skip, knobs)
    got = [(pd.Timestamp(f.time_utc), int(f.quantity), f.price) for f in out.fills]
    assert len(want) > 30 if trades else want == []
    assert got == want
