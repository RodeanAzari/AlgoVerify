"""A run's progress through the viewer API (decision 0068).

Why it matters: the live page must show a running trial as it is, mid-gate, and must
take the ending from the ledger, never from a file. A progress file is outside the
database, so the API must still refuse another workspace's run, and a file that is
missing, foreign or garbled must read as "not tracked", never as a result.
"""

import json
from datetime import date
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from api.app import create_app
from api.bars import BarsReader, SnapshotIndex
from api.reads import Reader
from pipeline.gates.thresholds import load_thresholds
from pipeline.holdout import HoldoutWindows
from pipeline.outputs import OutputStore
from pipeline.progress import ProgressEvent, ProgressFile, Stage
from tests.integration.conftest import Databases, Storage, new_bucket
from tests.integration.test_futures_trial import algorithm as algorithm  # fixture
from tests.integration.test_futures_trial import snapshot_dir as snapshot_dir  # fixture
from tests.integration.test_trial_progress import _trial


def _client(dbs: Databases, ws: str, outputs: OutputStore, folder: Path | None) -> TestClient:
    reader = Reader(dbs.app, outputs, ws, load_thresholds(2), progress=folder)
    return TestClient(create_app(reader))


def test_a_running_trial_shows_where_it_is_and_then_how_the_ledger_ended_it(
    dbs: Databases, storage: Storage, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    ws = f"ws-{uuid4()}"
    folder = tmp_path / "progress"
    outputs = OutputStore(storage.client, new_bucket(storage.client, lock_mode=None))
    client = _client(dbs, ws, outputs, folder)
    file = ProgressFile(folder)
    seen: list[dict[str, Any]] = []

    def sink(e: ProgressEvent) -> None:
        file(e)
        if isinstance(e, Stage) and e.gate == "05" and file.path is not None:
            seen.append(client.get(f"/api/runs/{file.path.stem}/progress").json())

    result = _trial(dbs, snapshot_dir, algorithm, tmp_path, sink=sink, ws=ws)
    [mid] = seen  # asked while gate 05 was about to measure
    assert mid["ending"] is None and mid["closed"] is False and mid["tracked"] is True
    assert (mid["gate"], mid["extra"]) == ("05", None)
    assert [(g["gate"], g["result"]) for g in mid["gates"]] == [("04", "pass")]
    assert mid["trial_number"] == result.record.trial_number and mid["mode"] == "diagnostic"

    done = client.get(f"/api/runs/{result.record.run_id}/progress").json()
    assert done["ending"]["status"] == "completed" and done["ending"]["first_failed"] == "05"
    assert done["closed"] is True
    assert (done["gate"], done["extra"]) == (None, None)
    assert [g["result"] for g in done["gates"]] == ["pass", "fail", "error"]
    assert done["log"][-1]["text"] == "run finished: verdict gate 05"

    # The ledger decides the ending: a file left saying "running" does not keep it open.
    path = folder / f"{result.record.run_id}.json"
    body = json.loads(path.read_text())
    path.write_text(json.dumps({**body, "status": "running", "gate": "06",
                                "extra": {"kind": "grid", "done": 1, "total": 3}}))  # fmt: skip
    stale = client.get(f"/api/runs/{result.record.run_id}/progress").json()
    assert stale["ending"]["status"] == "completed" and stale["gate"] is None
    assert stale["extra"] is None

    # Another workspace finds nothing, though the file sits in the same folder.
    other = _client(dbs, f"ws-{uuid4()}", outputs, folder)
    assert other.get(f"/api/runs/{result.record.run_id}/progress").status_code == 404
    assert client.get("/api/runs/nope/progress").status_code == 404
    assert client.get("/api/runs/a%2F..%2Fb/progress").status_code in (404, 422)


def test_a_missing_foreign_or_garbled_file_reads_as_not_tracked(
    dbs: Databases, storage: Storage, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    ws = f"ws-{uuid4()}"
    folder = tmp_path / "progress"
    folder.mkdir()
    outputs = OutputStore(storage.client, new_bucket(storage.client, lock_mode=None))
    result = _trial(dbs, snapshot_dir, algorithm, tmp_path, ws=ws)
    run_id = result.record.run_id
    url = f"/api/runs/{run_id}/progress"
    path = folder / f"{run_id}.json"
    for content in (
        None,  # no file
        json.dumps({"run_id": "someone-else", "gates": [], "log": []}),
        "{half a file",
        json.dumps({"run_id": run_id, "gates": [{"gate": "04"}], "log": []}),
        json.dumps({"run_id": run_id, "gates": "not a list", "log": []}),
    ):
        if content is not None:
            path.write_text(content)
        body = _client(dbs, ws, outputs, folder).get(url).json()
        assert body["tracked"] is False, content
        assert body["gates"] == [] and body["log"] == []
        assert body["ending"]["status"] == "completed"
    assert _client(dbs, ws, outputs, None).get(url).json()["tracked"] is False


def test_the_status_lists_open_runs_and_never_names_holdout_snapshots(
    dbs: Databases, storage: Storage, snapshot_dir: Path, algorithm: Path, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    # The home page (decision 0069) shows what is running and what data is here. A run
    # appears only while the ledger has not closed it, only in its own workspace, and a
    # snapshot in the holdout store is never named.
    store = tmp_path / "holdout"
    (store / "nq-full").mkdir(parents=True)
    (store / "nq-full" / "manifest.json").write_text("{}")
    monkeypatch.setenv("ALGOVERIFY_HOLDOUT_DIR", str(store))
    roots = tmp_path / "snaps"
    (roots / "nq-dev").mkdir(parents=True)
    (roots / "nq-dev" / "manifest.json").write_text("{}")
    (roots / "no-manifest").mkdir()
    ws = f"ws-{uuid4()}"
    folder = tmp_path / "progress"
    outputs = OutputStore(storage.client, new_bucket(storage.client, lock_mode=None))
    windows = HoldoutWindows(version=1, note="t", starts={"NQ": date(2023, 12, 1)})

    def client(workspace: str) -> TestClient:
        reader = Reader(dbs.app, outputs, workspace, load_thresholds(2),
                        BarsReader(SnapshotIndex([roots, store])), windows, folder)  # fmt: skip
        return TestClient(create_app(reader))

    file = ProgressFile(folder)
    seen: list[dict[str, Any]] = []

    def sink(e: ProgressEvent) -> None:
        file(e)
        if isinstance(e, Stage) and e.gate == "05":
            seen.append(client(ws).get("/api/status").json())

    result = _trial(dbs, snapshot_dir, algorithm, tmp_path, sink=sink, ws=ws)
    [mid] = seen
    [running] = mid["running"]
    assert (running["run_id"], running["gate"], running["tracked"]) == (
        result.record.run_id, "05", True,
    )  # fmt: skip
    done = client(ws).get("/api/status").json()
    assert done["running"] == []
    assert done["snapshots"] == ["nq-dev"]  # never the holdout store's
    assert done["holdout"] == [{"root": "NQ", "starts": "2023-12-01"}]
    assert (done["holdout_reads"], done["thresholds_version"]) == (0, "2-draft")
    assert mid["snapshots"] == ["nq-dev"]
    assert client(f"ws-{uuid4()}").get("/api/status").json()["running"] == []


def test_a_run_closed_before_endings_were_kept_is_closed_not_open(
    dbs: Databases, storage: Storage, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    # Runs closed before run_closes existed (before 3 Dec 2026) have their closing event in
    # the ledger and no run_closes row. The ledger decides: they are closed, never shown
    # as running or open (decision 0069).
    ws = f"ws-{uuid4()}"
    folder = tmp_path / "progress"
    file = ProgressFile(folder)
    stale: list[ProgressEvent] = []

    def sink(e: ProgressEvent) -> None:  # the file stops before the ending, as if killed
        if not stale:
            file(e)
        if isinstance(e, Stage) and e.gate == "05":
            stale.append(e)

    result = _trial(dbs, snapshot_dir, algorithm, tmp_path, sink=sink, ws=ws)
    with dbs.superuser.begin() as conn:  # as the table stood before 3 Dec
        conn.execute(text("DELETE FROM run_closes WHERE run_id = :r"),
                     {"r": result.record.run_id})  # fmt: skip
    outputs = OutputStore(storage.client, new_bucket(storage.client, lock_mode=None))
    client = _client(dbs, ws, outputs, folder)
    body = client.get(f"/api/runs/{result.record.run_id}/progress").json()
    assert (body["closed"], body["ending"], body["tracked"]) == (True, None, True)
    assert (body["gate"], body["extra"]) == (None, None)  # the file still says gate 05
    assert client.get("/api/status").json()["running"] == []
