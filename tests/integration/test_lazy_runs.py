"""A trial's extra runs are made only when their gate is reached (decision 0041).

Why each test matters: a standard run stops at its first failed gate (rule 4), so the
grid, neighbour, look-ahead and permutation runs of the gates after it are hours of LEAN
time spent on nothing. A diagnostic run reports every gate through 08, so it must still
make them all. Whatever is made must be on the record, and a run that fails while its
gate is being measured is that gate's error, never a pass (rule 5).
"""

import itertools
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest

from pipeline.gates.overfitting import gate_05
from pipeline.gates.runner import Gate, Measurement, Mode, Outcome
from pipeline.gates.thresholds import load_thresholds
from pipeline.ledger.chain import EventKind
from pipeline.ledger.store import load_chain, set_workspace
from pipeline.marketdata.synthetic import SyntheticParams, build_snapshot
from pipeline.runs import GateInputs, TrialResult, run_trial
from tests.integration.conftest import Databases
from tests.integration.test_grid_runs import GRID, _Backtest


@pytest.fixture(scope="module")
def snapshot_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("snap") / "s"
    build_snapshot(root, seed=1, start=date(2001, 1, 2), end=date(2003, 1, 31),
                   params=SyntheticParams(n_securities=3, index_size=2))  # fmt: skip
    return root


@pytest.fixture(scope="module")
def algorithm(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("algo")
    (root / "main.py").write_text("# stand-in\n")
    return root


def _failing_04() -> Gate:
    """Gate 04 failing on its own mark (0 < 0.7), reading no runs."""
    return Gate("04", lambda: Measurement("profitable_neighbours_share", Decimal(0)))


def _trial(dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path,
           bt: _Backtest, mode: Mode, read_twice: bool = False) -> TrialResult:  # fmt: skip
    ticks = itertools.count()

    def gates(inputs: GateInputs) -> list[Gate]:
        later = [gate_05(inputs.grid)]
        return [_failing_04(), *later, *([Gate("06", lambda: gate_05(inputs.grid).measure())]
                                         if read_twice else [])]  # fmt: skip

    return run_trial(
        dbs.app, workspace_id=ws, strategy_id="s", algorithm=algorithm,
        snapshot_dir=snapshot_dir, parameters={"fast": "7"}, seed=0, pipeline_version="test",
        work=tmp_path / uuid4().hex,
        clock=lambda: datetime(2026, 12, 1, tzinfo=UTC) + timedelta(seconds=next(ticks)),
        thresholds=load_thresholds(2), mode=mode, gates=gates, applies=lambda _g: True,
        backtest=bt, grid=GRID,
    )  # fmt: skip


def _kinds(dbs: Databases, ws: str) -> list[EventKind]:
    """The trial's ledger events, leaving out its gate results."""
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        return [r.kind for r in load_chain(conn, ws) if r.kind is not EventKind.GATE_RESULT]


def test_a_standard_run_never_makes_the_runs_of_gates_after_its_failure(
    dbs: Databases, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    ws, bt = f"ws-{uuid4()}", _Backtest()
    result = _trial(dbs, ws, snapshot_dir, algorithm, tmp_path, bt, Mode.STANDARD)
    assert result.verdict.first_failed == "04"
    assert [r.result for r in result.verdict.results] == [Outcome.FAIL, Outcome.NOT_RUN]
    assert [p for p, _ in bt.calls] == [{"fast": "7"}]  # the trial's own run only
    assert _kinds(dbs, ws) == [EventKind.TRIAL_STARTED, EventKind.RUN_FINISHED]


def test_a_diagnostic_run_makes_and_records_them(
    dbs: Databases, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    ws, bt = f"ws-{uuid4()}", _Backtest()
    result = _trial(dbs, ws, snapshot_dir, algorithm, tmp_path, bt, Mode.DIAGNOSTIC)
    assert result.verdict.first_failed == "04"
    assert result.verdict.results[1].after_rejection
    assert result.verdict.results[1].result is not Outcome.NOT_RUN
    assert [p for p, _ in bt.calls] == [{"fast": "7"}, *GRID]
    assert _kinds(dbs, ws) == [EventKind.TRIAL_STARTED, *[EventKind.ROBUSTNESS_RUN] * 3,
                               EventKind.RUN_FINISHED]  # fmt: skip


def test_runs_read_by_two_gates_are_made_once(
    dbs: Databases, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    ws, bt = f"ws-{uuid4()}", _Backtest()
    _trial(dbs, ws, snapshot_dir, algorithm, tmp_path, bt, Mode.DIAGNOSTIC, read_twice=True)
    assert len(bt.calls) == 1 + len(GRID)
    assert _kinds(dbs, ws).count(EventKind.ROBUSTNESS_RUN) == len(GRID)


def test_a_run_failing_inside_its_gate_is_that_gates_error_and_the_rest_are_recorded(
    dbs: Databases, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    ws, bt = f"ws-{uuid4()}", _Backtest(fail_on=GRID[2])
    result = _trial(dbs, ws, snapshot_dir, algorithm, tmp_path, bt, Mode.DIAGNOSTIC)
    g05 = result.verdict.results[1]
    assert (g05.gate, g05.result, g05.details) == ("05", Outcome.ERROR, {"error": "RuntimeError"})
    assert g05.value is None  # an error keeps no value
    assert _kinds(dbs, ws) == [EventKind.TRIAL_STARTED, *[EventKind.ROBUSTNESS_RUN] * 2,
                               EventKind.RUN_FINISHED]  # fmt: skip
