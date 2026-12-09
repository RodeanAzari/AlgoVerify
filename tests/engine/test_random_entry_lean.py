"""The random-entry fixture trades exactly the rule in its header (A2 exit harness).

Why it matters: the harness claims the gates reject a strategy with no edge. That claim
is only as good as the fixture: if it peeked at prices, traded twice a session or let
``hold_minutes`` change its entries, a rejection would prove nothing, or gate 00's
look-ahead check would fail for the wrong reason. The reference below is written from
the header's rule, not from the algorithm's code, and LEAN must agree fill for fill.
The LEAN test needs Docker and is marked ``lean``.
"""

import random
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

from engine.lean_futures import LEAN_FUTURES, write_lean_futures
from engine.runner import FUTURES_CME_MOUNT, run_backtest
from pipeline.exit_harness import RANDOM_ENTRY, random_entry_spec
from pipeline.futures_trial import CASH, MARGIN, opening_range_parameters
from pipeline.gates.futures import roll_rule
from pipeline.marketdata.futures import FuturesTables, read_futures_snapshot
from pipeline.marketdata.rolls import roll_schedule
from pipeline.marketdata.synthetic_futures import build_futures_snapshot

NY = "America/New_York"
START, END = date(2024, 1, 3), date(2024, 2, 28)
TICK, SLIP = Decimal("0.25"), Decimal("0.25")  # the runs below set 1 tick of slippage


def _draws(seed: str, day: date) -> tuple[int, time]:
    rng = random.Random(f"{seed}:{day.isoformat()}")  # noqa: S311 (the fixture's rule)
    side = 1 if rng.random() < 0.5 else -1
    return side, (datetime.combine(day, time(9, 35)) + timedelta(minutes=rng.randrange(326))).time()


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


def _reference(tables: FuturesTables, skip: set[date], seed: str,
               hold: int) -> list[tuple[pd.Timestamp, int, Decimal]]:  # fmt: skip
    spec = random_entry_spec()
    schedule = roll_schedule(tables, "SYN_NQ", roll_rule(spec))
    held = dict(zip((d.date() for d in schedule["date"]), schedule["month"], strict=True))
    bars = tables.bars[tables.bars["root"] == "SYN_NQ"]
    end = (bars["time"] + pd.Timedelta(minutes=1)).dt.tz_convert(NY)
    bars = bars.assign(end=end, day=end.dt.date, at=end.dt.time)
    fills: list[tuple[pd.Timestamp, int, Decimal]] = []
    for day, month in held.items():
        if not START <= day <= END or day in skip:
            continue
        side, entry_at = _draws(seed, day)
        b = bars[(bars["month"] == month) & (bars["day"] == day)]
        entries = b[(b["at"] >= entry_at) & (b["at"] <= time(15, 30))]
        if entries.empty:
            continue
        sent = entries.iloc[0]["end"]
        fills.extend(_round_trip(b, day, sent, side, sent + pd.Timedelta(minutes=hold)))
    return fills


@pytest.fixture(scope="module")
def market(tmp_path_factory: pytest.TempPathFactory) -> tuple[FuturesTables, dict[str, str], Path]:
    root = tmp_path_factory.mktemp("random-entry")
    build_futures_snapshot(root / "snap", seed=3, start=date(2024, 1, 2), end=date(2024, 2, 29))
    tables = read_futures_snapshot(root / "snap").tables
    params = opening_range_parameters(tables, random_entry_spec(), start=START, end=END,
                                      cash=CASH, margin=MARGIN, lean_future="NQ")  # fmt: skip
    lean = write_lean_futures(tables, "SYN_NQ", LEAN_FUTURES["NQ"], root / "lean", margin=MARGIN)
    return tables, params, lean


@pytest.mark.lean
@pytest.mark.parametrize(("seed", "hold"), [("7", 30), ("7", 120), ("8", 30)])
def test_lean_trades_the_stated_rule(
    market: tuple[FuturesTables, dict[str, str], Path], tmp_path: Path, seed: str, hold: int
) -> None:
    tables, params, lean = market
    run = {**params, "entry_seed": seed, "hold_minutes": str(hold), "slippage_ticks": "1"}
    out = run_backtest(lean_data=lean, algorithm=RANDOM_ENTRY, parameters=run,
                       work=tmp_path / "run", data_mount=FUTURES_CME_MOUNT)  # fmt: skip
    skip = {date.fromisoformat(d) for d in params["skip"].split(",") if d}
    want = _reference(tables, skip, seed, hold)
    got = [(pd.Timestamp(f.time_utc), int(f.quantity), f.price) for f in out.fills]
    assert len(want) > 60  # about 39 sessions, two fills each
    assert got == want


def test_draws_are_per_session_and_both_directions_occur() -> None:
    days = [date(2024, 1, 2) + timedelta(days=i) for i in range(400)]
    draws = [_draws("0", d) for d in days]
    sides = [s for s, _ in draws]
    assert 150 < sides.count(1) < 250  # even odds
    times = [t for _, t in draws]
    assert min(times) >= time(9, 35) and max(times) <= time(15, 0)
    assert _draws("0", days[5]) == draws[5]  # no dependence on earlier sessions
    assert _draws("1", days[5]) != draws[5] or _draws("1", days[6]) != draws[6]
