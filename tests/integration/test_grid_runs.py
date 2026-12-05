"""Gate 05's grid runs are part of the trial and logged in the ledger (decision 0017).

Why each test matters: grid runs are backtests of other parameter sets, so they must be
on the record (rule 1's spirit: nothing runs unseen), but they must not count as trials,
or gate 06 would compare every strategy against hundreds of chance results. If a grid run
fails, the ones that finished are still recorded. Nothing is half-recorded.
"""

import itertools
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import Connection, text

import pipeline.runs as runs
from engine.runner import EQUITY_MOUNT, RunOutput
from pipeline.gates.runner import Gate, Mode
from pipeline.gates.thresholds import load_thresholds
from pipeline.ledger.canonical import payload_hash
from pipeline.ledger.chain import EventKind, LedgerEntry, LedgerRecord, verify_chain
from pipeline.ledger.store import append_event, load_chain, next_trial_number, set_workspace
from pipeline.marketdata.snapshot import SnapshotTables
from pipeline.marketdata.synthetic import SyntheticParams, build_snapshot
from pipeline.runs import GateInputs, GridRun, TrialResult, robustness_payload, run_trial
from tests.integration.conftest import Databases, session_close_times

GRID = [{"fast": "5"}, {"fast": "10"}, {"fast": "15"}]


def _output(p: dict[str, str]) -> RunOutput:
    step = Decimal(p.get("fast", "1"))
    return RunOutput([], [(t, Decimal(100) + step * i * (-1) ** i)
                          for i, t in enumerate(session_close_times(6))], "")  # fmt: skip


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


@pytest.fixture
def ws() -> str:
    return f"ws-{uuid4()}"


class _Backtest:
    """Returns an output determined by the parameters; can fail on one parameter set."""

    def __init__(self, fail_on: dict[str, str] | None = None) -> None:
        self.calls: list[tuple[dict[str, str], Path]] = []
        self.fail_on = fail_on

    def __call__(self, *, lean_data: Path, algorithm: Path, parameters: dict[str, str],
                 work: Path, data_mount: str = EQUITY_MOUNT) -> RunOutput:  # fmt: skip
        self.calls.append((parameters, work))
        if parameters == self.fail_on:
            raise RuntimeError("engine crashed")
        # As LEAN reports it (decision 0018): each 16:00 close is followed by a midnight
        # sample repeating it. run_trial must reduce this to _output(parameters).
        closes = _output(parameters).equity
        samples = sorted(closes + [(t + 8 * 3600, v) for t, v in closes])
        return RunOutput([], samples, "")


def _read_grid(inputs: GateInputs) -> list[Gate]:
    """A stand-in gate builder that makes the grid runs as the gates are built, as a run
    reaching gate 05 would (decision 0041); lazy reads are tested in test_lazy_runs.py."""
    len(inputs.grid)
    return []


def _run(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path,
    backtest: _Backtest, gates: Callable[[GateInputs], list[Gate]] = _read_grid,
) -> TrialResult:  # fmt: skip
    ticks = itertools.count()
    return run_trial(
        dbs.app, workspace_id=ws, strategy_id="s", algorithm=algorithm,
        snapshot_dir=snapshot_dir, parameters={"fast": "7"}, seed=0, pipeline_version="test",
        work=tmp_path / uuid4().hex,
        clock=lambda: datetime(2026, 12, 1, tzinfo=UTC) + timedelta(seconds=next(ticks)),
        thresholds=load_thresholds(2), mode=Mode.STANDARD, gates=gates,
        applies=lambda _g: True, backtest=backtest, grid=GRID,
    )  # fmt: skip


def _chain(dbs: Databases, ws: str) -> list[LedgerRecord]:
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        return load_chain(conn, ws)


def test_grid_runs_are_backtested_and_given_to_the_gates(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    seen: list[GateInputs] = []
    bt = _Backtest()

    def record(inputs: GateInputs) -> list[Gate]:
        seen.append(inputs)
        return _read_grid(inputs)

    _run(dbs, ws, snapshot_dir, algorithm, tmp_path, bt, record)
    assert [p for p, _ in bt.calls] == [{"fast": "7"}, *GRID]
    assert len({w for _, w in bt.calls}) == 4  # each run in its own work folder
    assert tuple(seen[0].grid) == tuple(GridRun(p, _output(p)) for p in GRID)
    # Gate 02 reprices trades from the snapshot and draws from the recorded seed.
    assert seen[0].seed == 0
    tables = seen[0].tables
    assert isinstance(tables, SnapshotTables)
    assert set(tables.prices["security_id"]) == {"SYN0001", "SYN0002", "SYN0003"}


def test_grid_runs_are_ledger_records_but_not_trials(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    result = _run(dbs, ws, snapshot_dir, algorithm, tmp_path, _Backtest())
    chain = _chain(dbs, ws)
    assert [r.kind for r in chain] == [EventKind.TRIAL_STARTED] + [EventKind.ROBUSTNESS_RUN] * 3 + [
        EventKind.RUN_FINISHED
    ]
    assert verify_chain(chain).ok
    for i, (record, params) in enumerate(zip(chain[1:4], GRID, strict=True)):
        expected = robustness_payload(result.record.run_id, i, GridRun(params, _output(params)))
        assert record.payload_hash == payload_hash(expected)
        assert (record.run_id, record.trial_number) == (result.record.run_id, 1)
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        assert next_trial_number(conn, ws, "s") == 2  # one trial, not four
        assert conn.execute(text("SELECT count(*) FROM trial_sharpes")).scalar_one() == 1


def test_payload_carries_hashes_not_parameters() -> None:
    run = GridRun({"fast": "5"}, _output({"fast": "5"}))
    assert robustness_payload("r", 0, run) == {
        "run_id": "r",
        "purpose": "gate_05_grid",
        "index": 0,
        "parameters_hash": payload_hash({"fast": "5"}),
        "result_hash": payload_hash(runs.result_payload(run.output)),
    }


def test_a_failed_grid_run_keeps_the_finished_ones_on_record(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    with pytest.raises(RuntimeError):
        _run(dbs, ws, snapshot_dir, algorithm, tmp_path, _Backtest(fail_on=GRID[2]))
    chain = _chain(dbs, ws)
    assert [r.kind for r in chain] == [EventKind.TRIAL_STARTED] + [EventKind.ROBUSTNESS_RUN] * 2 + [
        EventKind.RUN_FINISHED
    ]
    assert chain[-1].payload_hash == payload_hash(
        {"run_id": chain[0].run_id, "status": "error", "error": "RuntimeError"}
    )


def test_grid_records_commit_with_the_closing_record(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    real = append_event

    def failing(conn: Connection, entry: LedgerEntry) -> LedgerRecord:
        if entry.kind is EventKind.RUN_FINISHED:
            raise RuntimeError("database went away")
        return real(conn, entry)

    monkeypatch.setattr(runs, "append_event", failing)
    with pytest.raises(RuntimeError):
        _run(dbs, ws, snapshot_dir, algorithm, tmp_path, _Backtest())
    assert [r.kind for r in _chain(dbs, ws)] == [EventKind.TRIAL_STARTED]
