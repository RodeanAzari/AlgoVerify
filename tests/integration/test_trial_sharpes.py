"""Each trial's Sharpe is recorded and handed to the gates (decision 0015, docs/03).

Why each test matters: gate 06 judges a strategy against the spread of Sharpe across all
of its trials and their count. If rejected, crashed or flat trials went missing, the bar
would drop and an overfit strategy could pass (docs/03, "Rejections are kept"). The
history must also stay inside one strategy and one workspace (rule 10), and the stored
values must be exact and unchangeable.
"""

import itertools
import math
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from engine.runner import EQUITY_MOUNT, RunOutput
from pipeline.gates.runner import Gate, Mode
from pipeline.gates.thresholds import load_thresholds
from pipeline.ledger.store import set_workspace
from pipeline.marketdata.synthetic import SyntheticParams, build_snapshot
from pipeline.runs import GateInputs, TrialHistory, TrialResult, run_trial, trial_sharpe
from pipeline.stats.annualisation import sharpe_ratio
from tests.integration.conftest import Databases, session_close_times


def _output(equity: list[str]) -> RunOutput:
    times = session_close_times(len(equity))
    return RunOutput([], [(t, Decimal(v)) for t, v in zip(times, equity, strict=True)], "")


RISING = _output(["100", "101", "100.5", "102", "103.1"])
FALLING = _output(["100", "99", "99.5", "97", "96.2", "96.0"])
FLAT = _output(["100", "100", "100"])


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


class _Recorder:
    """A gate builder that keeps the history it was given."""

    def __init__(self) -> None:
        self.seen: list[TrialHistory] = []

    def __call__(self, inputs: GateInputs) -> list[Gate]:
        self.seen.append(inputs.history)
        return []


def _run(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path,
    output: RunOutput | Exception, gates: Callable[[GateInputs], list[Gate]],
    strategy_id: str = "s",
) -> TrialResult:  # fmt: skip
    ticks = itertools.count()

    def backtest(*, lean_data: Path, algorithm: Path, parameters: dict[str, str],
                 work: Path, data_mount: str = EQUITY_MOUNT) -> RunOutput:  # fmt: skip
        if isinstance(output, Exception):
            raise output
        return output

    return run_trial(
        dbs.app, workspace_id=ws, strategy_id=strategy_id, algorithm=algorithm,
        snapshot_dir=snapshot_dir, parameters={}, seed=0, pipeline_version="test",
        work=tmp_path / uuid4().hex,
        clock=lambda: datetime(2026, 11, 30, tzinfo=UTC) + timedelta(seconds=next(ticks)),
        thresholds=load_thresholds(2), mode=Mode.STANDARD, gates=gates,
        applies=lambda _g: True, backtest=backtest,
    )  # fmt: skip


def _hand_sharpe(equity: list[str]) -> float:
    e = [float(v) for v in equity]
    return sharpe_ratio([b / a - 1 for a, b in itertools.pairwise(e)])


def test_trial_sharpe_of_equity() -> None:
    sharpe, n = trial_sharpe(RISING)
    assert n == 4
    assert sharpe == pytest.approx(_hand_sharpe(["100", "101", "100.5", "102", "103.1"]))
    assert trial_sharpe(FLAT) == (None, 2)
    assert trial_sharpe(_output(["100"])) == (None, 0)
    assert trial_sharpe(_output([])) == (None, 0)
    assert trial_sharpe(_output(["100", "0", "5"])) == (None, 2)


def test_history_counts_every_trial_and_keeps_every_defined_sharpe(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    rec = _Recorder()

    def run(output: RunOutput | Exception) -> None:
        _run(dbs, ws, snapshot_dir, algorithm, tmp_path, output, rec)

    run(RISING)
    run(FLAT)  # completed, Sharpe undefined
    with pytest.raises(RuntimeError):
        run(RuntimeError("engine crashed"))  # counts, no Sharpe
    run(FALLING)

    rising, falling = trial_sharpe(RISING)[0], trial_sharpe(FALLING)[0]
    assert rising is not None and falling is not None
    assert rec.seen == [
        TrialHistory(1, (rising,)),
        TrialHistory(2, (rising,)),
        TrialHistory(4, (rising, falling)),
    ]


def test_history_is_per_strategy_and_per_workspace(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    rec = _Recorder()
    for _ in range(2):
        _run(dbs, ws, snapshot_dir, algorithm, tmp_path, RISING, rec, strategy_id="a")
    for _ in range(2):
        _run(dbs, ws, snapshot_dir, algorithm, tmp_path, FALLING, rec, strategy_id="b")
    _run(dbs, f"ws-{uuid4()}", snapshot_dir, algorithm, tmp_path, FALLING, rec, strategy_id="a")
    falling = trial_sharpe(FALLING)[0]
    assert falling is not None
    # Strategy b's second trial sees only b's trials; the other workspace sees none of ws.
    assert rec.seen[2:] == [
        TrialHistory(1, (falling,)),
        TrialHistory(2, (falling, falling)),
        TrialHistory(1, (falling,)),
    ]


def test_stored_sharpe_is_exact(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    rec = _Recorder()
    a = _run(dbs, ws, snapshot_dir, algorithm, tmp_path, RISING, rec).record.run_id
    b = _run(dbs, ws, snapshot_dir, algorithm, tmp_path, FLAT, rec).record.run_id
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        stored = {row.run_id: (row.sharpe, row.n_returns) for row in conn.execute(text(
            "SELECT run_id, sharpe, n_returns FROM trial_sharpes"
        ))}  # fmt: skip
    sharpe = trial_sharpe(RISING)[0]
    assert sharpe is not None and math.isfinite(sharpe)
    assert float(stored[a][0]) == sharpe  # bit-for-bit round trip
    assert stored[a][1] == 4
    assert tuple(stored[b]) == (None, 2)


def test_an_errored_run_leaves_no_sharpe(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    with pytest.raises(RuntimeError):
        _run(dbs, ws, snapshot_dir, algorithm, tmp_path, RuntimeError("x"), _Recorder())
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        assert conn.execute(text("SELECT count(*) FROM trial_sharpes")).scalar_one() == 0


@pytest.mark.parametrize(
    "statement",
    ["UPDATE trial_sharpes SET sharpe = 9", "DELETE FROM trial_sharpes", "TRUNCATE trial_sharpes"],
)
def test_app_role_cannot_change_trial_sharpes(dbs: Databases, ws: str, statement: str) -> None:
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        with pytest.raises(DBAPIError, match="permission denied"):
            conn.execute(text(statement))


@pytest.mark.parametrize("role", ["app", "owner"])
def test_trial_sharpes_are_scoped_to_their_workspace(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path, role: str
) -> None:
    _run(dbs, ws, snapshot_dir, algorithm, tmp_path, RISING, _Recorder())
    engine = dbs.app if role == "app" else dbs.owner
    with engine.begin() as conn:
        set_workspace(conn, f"ws-{uuid4()}")
        assert conn.execute(text("SELECT count(*) FROM trial_sharpes")).scalar_one() == 0
    with engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM trial_sharpes")).scalar_one() == 0


def test_gates_and_sharpe_see_one_close_per_session(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    # LEAN's raw samples (decision 0018): midnight New York every calendar day, 16:00 on
    # sessions. Tue 2 to Mon 8 January 2001; the session closes are RISING's equity.
    ny = ZoneInfo("America/New_York")

    def at(day: int, hour: int) -> int:
        return int(datetime(2001, 1, day, hour, tzinfo=ny).timestamp())

    raw = [(at(2, 16), "100"), (at(3, 0), "100"), (at(3, 16), "101"), (at(4, 0), "101"),
           (at(4, 16), "100.5"), (at(5, 0), "100.5"), (at(5, 16), "102"), (at(6, 0), "102"),
           (at(7, 0), "102"), (at(8, 0), "102"), (at(8, 16), "103.1")]  # fmt: skip
    lean = RunOutput([], [(t, Decimal(v)) for t, v in raw], "")
    seen: list[GateInputs] = []

    def gates(inputs: GateInputs) -> list[Gate]:
        seen.append(inputs)
        return []

    _run(dbs, ws, snapshot_dir, algorithm, tmp_path, lean, gates)
    assert seen[0].output.equity == RISING.equity
    assert seen[0].history.sharpes == (trial_sharpe(RISING)[0],)
    assert trial_sharpe(lean) != trial_sharpe(RISING)  # the raw samples would differ
