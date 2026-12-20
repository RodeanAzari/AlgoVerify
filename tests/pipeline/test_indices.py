"""Daily index closes as a strategy sees them (decision 0073).

Why it matters: a filter on yesterday's VIX is honest only if the strategy can never see
today's. So each session is given the latest close dated before it, worked out by hand
below; the holdout cut and every look-ahead rerun's cut drop index values after the cut,
as they drop bars; permuted markets keep them; and LEAN reads the file where the
algorithm looks for it, without changing how it trades.
"""

from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from engine.futures_reference import early_closes, simulate
from engine.lean_futures import (
    INDICES_FILE,
    LEAN_FUTURES,
    contracts_parameter,
    previous_closes,
    write_lean_futures,
)
from engine.runner import FUTURES_CME_MOUNT, run_backtest
from pipeline.holdout import HoldoutWindows
from pipeline.marketdata.futures import FuturesSnapshot, FuturesTables
from pipeline.marketdata.permute import permute_futures
from pipeline.marketdata.rolls import SessionsBeforeLastTrade, roll_schedule
from pipeline.marketdata.synthetic_futures import generate
from pipeline.runs import futures_trial_data
from tests.pipeline.marketdata.test_futures_snapshot import valid

ROOT = "SYN_NQ"
ALGORITHM = Path(__file__).resolve().parents[2] / "engine/algorithms/nq_opening_range"


def _indices(rows: list[tuple[str, str, str]]) -> pd.DataFrame:
    return pd.DataFrame({
        "index": pd.Series([r[0] for r in rows], dtype="str"),
        "date": pd.Series(pd.to_datetime([r[1] for r in rows]).as_unit("ns")),
        "close": pd.Series([r[2] for r in rows], dtype="str"),
    })  # fmt: skip


def test_each_session_sees_the_latest_close_before_it_never_its_own() -> None:
    # Sessions 2, 3 and 4 January 2024; 1 January was a holiday, so the 2nd's latest
    # earlier close is Friday 29 December. VXN starts on the 3rd: nothing before that.
    tables = replace(valid(), indices=_indices([
        ("VIX", "2023-12-29", "12.45"), ("VIX", "2024-01-02", "13.2"),
        ("VIX", "2024-01-03", "14.04"), ("VIX", "2024-01-04", "14.13"),
        ("VXN", "2024-01-03", "16"),
    ]))  # fmt: skip
    got = previous_closes(tables, "ES")
    assert got.to_dict("records") == [
        {"session": "2024-01-02", "VIX": "12.45", "VXN": ""},
        {"session": "2024-01-03", "VIX": "13.2", "VXN": ""},
        {"session": "2024-01-04", "VIX": "14.04", "VXN": "16"},
    ]


@pytest.fixture(scope="module")
def tables() -> FuturesTables:
    t = generate(np.random.default_rng(1), date(2024, 2, 12), date(2024, 3, 21)).tables
    days = pd.bdate_range("2024-02-01", "2024-03-29")
    rows = [(i, d.date().isoformat(), f"{10 + k % 7}.{n}") for n, i in enumerate(["VIX", "VXN"])
            for k, d in enumerate(days)]  # fmt: skip
    return replace(t, indices=_indices(rows))


def _csv(folder: Path) -> pd.DataFrame:
    return pd.read_csv(folder / INDICES_FILE, dtype=str, keep_default_na=False)


def test_lean_data_carries_the_file_only_when_the_snapshot_has_indices(
    tables: FuturesTables, tmp_path: Path
) -> None:
    cme = write_lean_futures(tables, ROOT, LEAN_FUTURES["NQ"], tmp_path / "a", margin=(2, 1))
    pd.testing.assert_frame_equal(_csv(cme), previous_closes(tables, ROOT))
    plain = write_lean_futures(replace(tables, indices=None), ROOT, LEAN_FUTURES["NQ"],
                               tmp_path / "b", margin=(2, 1))  # fmt: skip
    assert not (plain / INDICES_FILE).exists()


def _snapshot(tables: FuturesTables) -> FuturesSnapshot:
    return FuturesSnapshot("0" * 64, {}, tables)


PARAMS = {"root": ROOT, "lean_future": "NQ", "margin_initial": "2", "margin_maintenance": "1"}


def test_the_holdout_cut_and_each_lookahead_cut_drop_later_index_values(
    tables: FuturesTables, tmp_path: Path
) -> None:
    holdout = HoldoutWindows(version=1, note="test", starts={ROOT: date(2024, 3, 11)})
    data = futures_trial_data(_snapshot(tables), PARAMS, holdout)
    assert data.data_until == date(2024, 3, 8)
    assert isinstance(data.tables, FuturesTables)
    kept = data.tables.indices
    assert kept is not None and kept["date"].max() == pd.Timestamp("2024-03-08")
    assert data.tables.bars["time"].max() < pd.Timestamp("2024-03-09", tz="UTC")
    # The LEAN data and a look-ahead rerun's: no session sees a close after its cut.
    full = _csv(data.write_lean(tmp_path / "full"))
    assert full["session"].max() == "2024-03-08"
    assert data.write_lean_until is not None and kept is not None
    cut = _csv(data.write_lean_until(tmp_path / "cut", date(2024, 2, 20)))
    until = kept[kept["date"] <= pd.Timestamp("2024-02-20")]
    pd.testing.assert_frame_equal(cut, previous_closes(replace(data.tables, indices=until), ROOT))

    def vix(frame: pd.DataFrame, session: str) -> str:
        return str(frame.loc[frame["session"] == session, "VIX"].item())

    # The session after the cut sees the cut day's close, as the full data has it; a
    # later session sees nothing newer than that.
    assert vix(cut, "2024-02-21") == vix(full, "2024-02-21")
    assert vix(cut, "2024-02-23") == vix(cut, "2024-02-21") != vix(full, "2024-02-23")


def test_a_permuted_market_keeps_the_indices(tables: FuturesTables) -> None:
    permuted = permute_futures(tables, ROOT, np.random.default_rng(2))
    assert permuted.indices is tables.indices


READER = """\
from AlgorithmImports import *  # noqa: F403


class Strategy(QCAlgorithm):  # noqa: F405
    def initialize(self) -> None:
        self.set_start_date(2024, 2, 26)
        self.set_end_date(2024, 2, 27)
        with open("/Lean/Data/future/cme/indices.csv") as f:
            for line in f.read().splitlines():
                self.log("INDICES " + line)
"""


@pytest.mark.lean
def test_lean_reads_the_file_and_trades_as_before_with_it_mounted(
    tables: FuturesTables, tmp_path: Path
) -> None:
    reader = tmp_path / "reader"
    reader.mkdir()
    (reader / "main.py").write_text(READER)
    cme = write_lean_futures(tables, ROOT, LEAN_FUTURES["NQ"], tmp_path / "data",
                             margin=(20_000, 18_000))  # fmt: skip
    out = run_backtest(lean_data=cme, algorithm=reader, parameters={},
                       work=tmp_path / "read", data_mount=FUTURES_CME_MOUNT)  # fmt: skip
    logged = [line.split("INDICES ", 1)[1] for line in out.log.splitlines() if "INDICES " in line]
    assert logged == (cme / INDICES_FILE).read_text().splitlines()
    # The opening-range strategy, which reads no index, fills as the reference says with
    # the file beside its data.
    start, end = date(2024, 2, 13), date(2024, 3, 21)
    schedule = roll_schedule(tables, ROOT, SessionsBeforeLastTrade(8))
    params = {
        "start": start.isoformat(), "end": end.isoformat(), "cash": "1000000",
        "range_minutes": "30", "slippage_ticks": "1", "commission": "2.25", "lean_future": "NQ",
        "contracts": contracts_parameter(tables, ROOT, schedule, start, end),
        "skip": ",".join(d.isoformat() for d in early_closes(tables, "CMES") if start <= d <= end),
    }  # fmt: skip
    run = run_backtest(lean_data=cme, algorithm=ALGORITHM, parameters=params,
                       work=tmp_path / "orb", data_mount=FUTURES_CME_MOUNT)  # fmt: skip
    ref, _ = simulate(tables, ROOT, schedule, start=start, end=end, slippage_ticks=1,
                      commission=Decimal("2.25"), range_minutes=30)  # fmt: skip
    assert [(pd.Timestamp(f.time_utc), f.price) for f in run.fills] == [
        (r.time_utc, r.price) for r in ref
    ]
