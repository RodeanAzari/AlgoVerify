"""A run's price bars through the viewer API (decision 0066).

Why it matters: the chart must show the run's own snapshot, its own window, and nothing
from the holdout; a run whose data is not on this machine, or another workspace's run,
must be refused, never drawn from some other data.
"""

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from api.bars import BarsReader, SnapshotIndex
from api.reads import Reader
from pipeline.marketdata.synthetic_futures import build_futures_snapshot
from pipeline.outputs import OutputStore
from pipeline.runs import ExplorationResult, run_exploration
from tests.integration.conftest import Databases, Storage, new_bucket
from tests.integration.test_research import (
    DATA_END,
    DATA_START,
    HOLDOUT,
    HOLDOUT_START,
    THRESHOLDS,
    _Backtest,
    _clock,
    _closes,
    _params,
    _rising,
)


@pytest.fixture(scope="module")
def run(
    dbs: Databases, storage: Storage, tmp_path_factory: pytest.TempPathFactory
) -> tuple[str, ExplorationResult, Path, OutputStore]:
    root = tmp_path_factory.mktemp("bars")
    snapshot_dir = root / "snapshots" / "s"
    build_futures_snapshot(snapshot_dir, seed=1, start=DATA_START, end=DATA_END)
    algorithm = root / "algo"
    algorithm.mkdir()
    (algorithm / "main.py").write_text("# stand-in\n")
    ws = f"ws-{uuid4()}"
    outputs = OutputStore(storage.client, new_bucket(storage.client, lock_mode=None))
    result = run_exploration(
        dbs.app, workspace_id=ws, strategy_id="nq", algorithm=algorithm,
        snapshot_dir=snapshot_dir, parameters=_params(snapshot_dir), seed=0,
        pipeline_version="test", work=root / "w", clock=_clock(), thresholds=THRESHOLDS,
        holdout=HOLDOUT, backtest=_Backtest(_closes(snapshot_dir), _rising), outputs=outputs,
    )  # fmt: skip
    return ws, result, root / "snapshots", outputs


def _client(dbs: Databases, ws: str, outputs: OutputStore, roots: list[Path]) -> TestClient:
    reader = Reader(dbs.app, outputs, ws, THRESHOLDS, BarsReader(SnapshotIndex(roots)), HOLDOUT)
    return TestClient(create_app(reader))


def test_a_run_s_bars_come_from_its_window_and_stop_before_the_holdout(
    dbs: Databases, run: tuple[str, ExplorationResult, Path, OutputStore]
) -> None:
    ws, result, snapshots, outputs = run
    client = _client(dbs, ws, outputs, [snapshots])
    body = client.get(f"/api/runs/{result.record.run_id}/bars").json()
    assert 0 < len(body["bars"]) <= 1500
    start = datetime.fromisoformat(result.record.parameters["start"]).replace(tzinfo=UTC)
    assert body["first"] >= start.timestamp() - 86_400  # the first session opens the day before
    assert body["last"] < datetime.combine(HOLDOUT_START, datetime.min.time(), UTC).timestamp()
    assert [b["time"] for b in body["bars"]] == sorted(b["time"] for b in body["bars"])
    # One day, zoomed: one-minute bars inside it.
    day = datetime(2024, 2, 20, 14, tzinfo=UTC).timestamp()
    close = client.get(f"/api/runs/{result.record.run_id}/bars",
                       params={"frm": int(day), "to": int(day) + 3600}).json()  # fmt: skip
    assert close["resolution"] == 1 and len(close["bars"]) == 60
    assert all(day <= b["time"] < day + 3600 for b in close["bars"])


def test_bars_that_cannot_be_shown_are_refused_with_the_reason(
    dbs: Databases, run: tuple[str, ExplorationResult, Path, OutputStore], tmp_path: Path
) -> None:
    ws, result, _, outputs = run
    elsewhere = _client(dbs, ws, outputs, [tmp_path])
    got = elsewhere.get(f"/api/runs/{result.record.run_id}/bars")
    assert got.status_code == 422 and "not on this machine" in got.json()["detail"]
    no_data = TestClient(create_app(Reader(dbs.app, outputs, ws, THRESHOLDS)))
    got = no_data.get(f"/api/runs/{result.record.run_id}/bars")
    assert got.status_code == 422 and "without price data" in got.json()["detail"]


def test_another_workspace_s_run_and_bad_input_are_refused(
    dbs: Databases, run: tuple[str, ExplorationResult, Path, OutputStore]
) -> None:
    ws, result, snapshots, outputs = run
    other = _client(dbs, f"ws-{uuid4()}", outputs, [snapshots])
    assert other.get(f"/api/runs/{result.record.run_id}/bars").status_code == 404
    mine = _client(dbs, ws, outputs, [snapshots])
    assert mine.get("/api/runs/nope/bars").status_code == 404
    assert mine.get(f"/api/runs/{result.record.run_id}/bars?frm=-1").status_code == 422
    assert mine.post(f"/api/runs/{result.record.run_id}/bars").status_code == 405
