"""A run's progress through the viewer API (decision 0068).

Why it matters: the live page must show a running trial as it is, mid-gate, and must
take the ending from the ledger, never from a file. A progress file is outside the
database, so the API must still refuse another workspace's run, and a file that is
missing, foreign or garbled must read as "not tracked", never as a result.
"""

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient

from api.app import create_app
from api.reads import Reader
from pipeline.gates.thresholds import load_thresholds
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
    assert mid["ending"] is None and mid["tracked"] is True
    assert (mid["gate"], mid["extra"]) == ("05", None)
    assert [(g["gate"], g["result"]) for g in mid["gates"]] == [("04", "pass")]
    assert mid["trial_number"] == result.record.trial_number and mid["mode"] == "diagnostic"

    done = client.get(f"/api/runs/{result.record.run_id}/progress").json()
    assert done["ending"]["status"] == "completed" and done["ending"]["first_failed"] == "05"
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
