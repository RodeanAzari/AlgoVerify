"""Phase 1 exit gate: LEAN, in the sandbox, matches the textbook rules exactly.

Why it matters: docs/08 sets the exit gate as "a hand-coded textbook strategy behaves as
expected". The moving-average crossover runs in LEAN on synthetic data converted by
engine/lean_data.py, and every fill (date, quantity, price) and the final equity must
equal the independent simulation in engine/reference.py. The cases are checked to
include a split, a dividend and a delisting while a position is held, so the test
cannot quietly lose its teeth if the generator changes.

Needs Docker and the pinned LEAN image (about 42 GB). Marked ``lean``.
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from engine.lean_data import write_lean_data
from engine.reference import RefResult, simulate_sma_crossover
from engine.runner import EngineError, run_backtest, session_closes
from pipeline.marketdata.snapshot import Snapshot, read_snapshot
from pipeline.marketdata.synthetic import SyntheticParams, build_snapshot

pytestmark = pytest.mark.lean

ALGORITHM = Path(__file__).resolve().parents[2] / "engine/algorithms/sma_crossover"
NEW_YORK = ZoneInfo("America/New_York")
START, END = date(2000, 1, 3), date(2009, 12, 31)
RULES = {"cash": 100_000, "fast": 50, "slow": 200, "lot": 10}
# Seed 3 below: S0001 split while held, S0005 reverse split, S0040 held at delisting.
CASES = ["S0001", "S0005", "S0033", "S0040"]


@dataclass(frozen=True)
class Market:
    snapshot: Snapshot
    lean_data: Path


@pytest.fixture(scope="module")
def market(tmp_path_factory: pytest.TempPathFactory) -> Market:
    root = tmp_path_factory.mktemp("market")
    params = SyntheticParams(
        n_securities=40, index_size=10, bankruptcy_share=0.2, acquisition_share=0.2
    )
    build_snapshot(root / "snap", seed=3, start=START, end=END, params=params)
    snapshot = read_snapshot(root / "snap")
    write_lean_data(snapshot, root / "lean")
    return Market(snapshot, root / "lean/equity/usa")


def _reference(market: Market, symbol: str) -> RefResult:
    return simulate_sma_crossover(market.snapshot.tables, symbol=symbol, start=START, end=END,
                                  **RULES)  # fmt: skip


def _held_periods(ref: RefResult) -> list[tuple[date, date]]:
    periods, opened = [], None
    for f in ref.fills:
        if f.quantity > 0:
            opened = f.day
        elif opened is not None:
            periods.append((opened, f.day))
            opened = None
    if opened is not None:
        periods.append((opened, END))
    return periods


def _during(day: date, periods: list[tuple[date, date]]) -> bool:
    return any(a < day <= b for a, b in periods)


def test_cases_cover_split_dividend_and_delisting_while_held(market: Market) -> None:
    t = market.snapshot.tables
    covered = {"split": False, "dividend": False, "delisting": False}
    for symbol in CASES:
        sid = t.securities.loc[t.securities["symbol"] == symbol, "security_id"].iloc[0]
        held = _held_periods(_reference(market, symbol))
        ex = t.splits.loc[t.splits["security_id"] == sid, "ex_date"]
        covered["split"] |= any(_during(d.date(), held) for d in ex)
        ex = t.dividends.loc[t.dividends["security_id"] == sid, "ex_date"]
        covered["dividend"] |= any(_during(d.date(), held) for d in ex)
        last = t.prices.loc[t.prices["security_id"] == sid, "date"].max().date()
        sold = [f for f in _reference(market, symbol).fills if f.day > last]
        covered["delisting"] |= bool(sold)
    assert covered == {"split": True, "dividend": True, "delisting": True}


@pytest.mark.parametrize("symbol", CASES)
def test_lean_matches_the_reference_exactly(market: Market, symbol: str, tmp_path: Path) -> None:
    params = {"ticker": symbol, "start": START.isoformat(), "end": END.isoformat()}
    params |= {k: str(v) for k, v in RULES.items()}
    out = run_backtest(
        lean_data=market.lean_data, algorithm=ALGORITHM, parameters=params, work=tmp_path / "run"
    )
    ref = _reference(market, symbol)

    lean_fills = [
        (
            datetime.fromisoformat(f.time_utc.replace("Z", "+00:00")).astimezone(NEW_YORK).date(),
            f.quantity,
            f.price,
        )
        for f in out.fills
    ]
    assert lean_fills == [(f.day, f.quantity, f.price) for f in ref.fills]
    assert len(lean_fills) >= 4
    assert out.equity[-1][1] == ref.final_equity

    # Every session's close (decision 0018): the starting cash before the stock lists,
    # then the reference's equity. LEAN ends the backtest when its only stock delists,
    # so the series ends on the last listed session, whose close includes the sale.
    sessions = [d.date() for d in market.snapshot.tables.sessions["date"]]
    closes = session_closes(out, sessions).equity
    days = [datetime.fromtimestamp(t, NEW_YORK).date() for t, _ in closes]
    listed = dict(ref.closes)
    first, last = ref.closes[0][0], ref.closes[-1][0]
    assert days == [d for d in sessions if START <= d <= last]
    for day, (_, value) in zip(days, closes, strict=True):
        assert value == listed.get(day, Decimal(RULES["cash"])), day
    if symbol == "S0001":
        assert first > START  # lists late, so the cash-only start is covered
    assert closes[-1][1] == ref.final_equity


def test_an_algorithm_that_crashes_is_an_error(market: Market, tmp_path: Path) -> None:
    algo = tmp_path / "algo"
    algo.mkdir()
    (algo / "main.py").write_text(
        "from AlgorithmImports import *\n"
        "class Strategy(QCAlgorithm):\n"
        "    def initialize(self):\n"
        "        self.set_start_date(2002, 1, 2)\n"
        "        self.set_end_date(2002, 3, 1)\n"
        "        self.add_equity('S0001', Resolution.DAILY)\n"
        "        self.set_benchmark(lambda _t: 1)\n"
        "    def on_data(self, data):\n"
        "        raise ValueError('boom')\n"
    )
    # LEAN exits non-zero on an exception in on_data; the result-file checks cover the
    # cases where it does not (tests/engine/test_runner.py).
    with pytest.raises(EngineError, match="exited with code"):
        run_backtest(lean_data=market.lean_data, algorithm=algo, parameters={},
                     work=tmp_path / "run")  # fmt: skip


def test_a_backtest_that_reads_no_data_is_an_error(market: Market, tmp_path: Path) -> None:
    # S0001 lists in August 2001: a window before that has no data, and LEAN still
    # reports the run as "Completed".
    params = {"ticker": "S0001", "start": "2001-01-02", "end": "2001-03-01"}
    params |= {k: str(v) for k, v in RULES.items()}
    with pytest.raises(EngineError, match="read no data"):
        run_backtest(lean_data=market.lean_data, algorithm=ALGORITHM, parameters=params,
                     work=tmp_path / "run")  # fmt: skip
