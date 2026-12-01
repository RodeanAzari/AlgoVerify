"""Phase 1 exit gate, end to end: the textbook strategy run in LEAN, logged, reproduced.

Why it matters: docs/08 sets the exit gate as "a hand-coded textbook strategy behaves as
expected, with every run logged", and docs/02 requires that a run re-run from its eight
recorded inputs gives the same results. Here a run is reproduced from what the database
recorded, not from the test's own variables, and LEAN's output must match the
independent reference exactly; the rerun must match the first run's result hash.

Needs Docker, the pinned LEAN image (about 42 GB) and the test database. Marked ``lean``.
"""

import itertools
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from engine.reference import simulate_sma_crossover
from pipeline.gates.runner import Mode
from pipeline.gates.thresholds import load_thresholds
from pipeline.ledger.chain import EventKind, verify_chain
from pipeline.ledger.store import load_chain, set_workspace
from pipeline.marketdata.snapshot import read_snapshot
from pipeline.marketdata.synthetic import SyntheticParams, build_snapshot
from pipeline.runs import git_pipeline_version, hash_code, load_run, run_trial
from tests.integration.conftest import Databases

pytestmark = pytest.mark.lean

REPO = Path(__file__).resolve().parents[2]
ALGORITHM = REPO / "engine/algorithms/sma_crossover"
START, END = date(2000, 1, 3), date(2009, 12, 31)
RULES = {"cash": 100_000, "fast": 50, "slow": 200, "lot": 10}


def test_textbook_run_is_logged_and_reproduces(dbs: Databases, tmp_path: Path) -> None:
    snap = tmp_path / "snap"
    params = SyntheticParams(
        n_securities=40, index_size=10, bankruptcy_share=0.2, acquisition_share=0.2
    )
    build_snapshot(snap, seed=3, start=START, end=END, params=params)
    ws = f"ws-{uuid4()}"
    ticks = itertools.count()

    def clock() -> datetime:
        return datetime(2026, 11, 27, 12, tzinfo=UTC) + timedelta(seconds=next(ticks))

    # S0001 on seed 3 has a split while the position is held (test_lean_e2e.py).
    parameters = {"ticker": "S0001", "start": START.isoformat(), "end": END.isoformat()}
    parameters |= {k: str(v) for k, v in RULES.items()}
    first = run_trial(
        dbs.app, workspace_id=ws, strategy_id="sma-crossover", algorithm=ALGORITHM,
        snapshot_dir=snap, parameters=parameters, seed=0,
        pipeline_version=git_pipeline_version(REPO), work=tmp_path / "run1", clock=clock,
        thresholds=load_thresholds(2), mode=Mode.STANDARD, gates=lambda _o, _h: [],
        applies=lambda _g: True,
    )  # fmt: skip

    ref = simulate_sma_crossover(read_snapshot(snap).tables, symbol="S0001", start=START,
                                 end=END, **RULES)  # fmt: skip
    assert [(f.quantity, f.price) for f in first.output.fills] == [
        (f.quantity, f.price) for f in ref.fills
    ]
    assert first.output.equity[-1][1] == ref.final_equity

    # Reproduce from what was recorded, after checking the code and data are the same.
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        recorded = load_run(conn, ws, first.record.run_id)
    assert hash_code(ALGORITHM) == recorded.code_hash
    assert read_snapshot(snap).snapshot_id == recorded.data_snapshot_id
    second = run_trial(
        dbs.app, workspace_id=ws, strategy_id=recorded.strategy_id, algorithm=ALGORITHM,
        snapshot_dir=snap, parameters=recorded.parameters, seed=recorded.seed,
        pipeline_version=recorded.pipeline_version, work=tmp_path / "run2", clock=clock,
        thresholds=load_thresholds(2), mode=Mode.STANDARD, gates=lambda _o, _h: [],
        applies=lambda _g: True,
    )  # fmt: skip

    assert second.result_hash == first.result_hash
    assert second.record.trial_number == 2  # a rerun is still a run, so it counts
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        chain = load_chain(conn, ws)
    assert [r.kind for r in chain] == [EventKind.TRIAL_STARTED, EventKind.RUN_FINISHED] * 2
    assert verify_chain(chain).ok
