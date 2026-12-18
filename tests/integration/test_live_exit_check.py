"""The A4 exit check through the ledger (decision 0061).

Why it matters: the check must judge exactly the paper deployments that ran the trial's
code and parameters, read each one's reconciliation as the ledger recorded it, write
nothing to the ledger, and never pass while a stopped deployment is unreconciled. The
deployment is the runner with the fake broker on synthetic data and the reconciliation
reruns it with the reference simulator in LEAN's place (as in test_live_reconcile).
"""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from live.exit_check import ExitCheck, ExitConfig, Outcome, exit_check, load_exit_config, main
from live.reconcile import RefusedError, reconcile
from pipeline.marketdata.futures import FuturesTables
from pipeline.outputs import OutputStore
from tests.integration.conftest import Databases, Storage, new_bucket
from tests.integration.test_live_monitor import _kinds, _trial, _ws
from tests.integration.test_live_reconcile import NQ, _deployed, _reference_rerun
from tests.integration.test_live_reconcile import tables as tables  # the module fixture
from tests.integration.test_research import _params
from tests.integration.test_research import snapshot_dir as snapshot_dir  # the module fixture

THREE = load_exit_config(1).model_copy(update={"min_sessions": 3})


@pytest.fixture(autouse=True)
def _no_fsync(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("live.record.os.fsync", lambda fd: None)


@pytest.fixture
def outputs(storage: Storage) -> OutputStore:
    return OutputStore(storage.client, new_bucket(storage.client, lock_mode=None))


def _check(dbs: Databases, ws: str, trial: str, root: Path, config: ExitConfig) -> ExitCheck:
    return exit_check(dbs.app, ws, trial, spec=NQ, config=config, root=root,
                      clock=lambda: datetime(2026, 12, 18, tzinfo=UTC))  # fmt: skip


def test_a_reconciled_deployment_is_judged_and_nothing_is_written(
    dbs: Databases, tmp_path: Path, tables: FuturesTables, outputs: OutputStore,
    snapshot_dir: Path,
) -> None:  # fmt: skip
    ws, root, deployment_id, fills = _deployed(dbs, tmp_path, tables, ws=_ws(dbs))
    trial = _trial(dbs, ws, snapshot_dir, tmp_path, outputs).record.run_id
    # Stopped but not reconciled: it cannot pass, however few sessions are asked for.
    e = _check(dbs, ws, trial, root, THREE)
    assert e.judgement.outcome is Outcome.INCOMPLETE
    assert json.loads(e.report.read_text())["waiting"] == {deployment_id: "not reconciled"}

    result, _ = reconcile(dbs.app, ws, deployment_id, spec=NQ, root=root,
                          rerun=_reference_rerun([], dbs, ws),
                          clock=lambda: datetime.now(UTC))  # fmt: skip
    before = _kinds(dbs, ws)
    e = _check(dbs, ws, trial, root, THREE)
    assert _kinds(dbs, ws) == before
    j = e.judgement
    assert (j.outcome, j.sessions, j.unexplained) == (Outcome.PASS, 3, 0)
    assert j.matched == len(result.matched) == fills
    report = json.loads(e.report.read_text())
    assert e.report == root / "exit_check" / trial / "report.json"
    assert [d["deployment_id"] for d in report["deployments"]] == [deployment_id]
    assert report["deployments"][0]["sessions"] == ["2024-03-04", "2024-03-05", "2024-03-06"]
    assert (report["set_by_owner"], report["marks"]["min_sessions"]) == (False, 3)
    # The shipped draft asks for thirty sessions.
    assert _check(dbs, ws, trial, root, load_exit_config(1)).judgement.reasons == (
        "3 session(s) reconciled of 30",
    )


def test_deployments_of_other_parameters_are_not_counted_and_a_changed_record_is_refused(
    dbs: Databases, tmp_path: Path, tables: FuturesTables, outputs: OutputStore,
    snapshot_dir: Path,
) -> None:  # fmt: skip
    ws, root, deployment_id, _ = _deployed(dbs, tmp_path, tables, ws=_ws(dbs))
    reconcile(dbs.app, ws, deployment_id, spec=NQ, root=root,
              rerun=_reference_rerun([], dbs, ws), clock=lambda: datetime.now(UTC))  # fmt: skip
    params = {**_params(snapshot_dir), "range_minutes": "31"}
    other = _trial(dbs, ws, snapshot_dir, tmp_path, outputs, params=params).record.run_id
    report = json.loads(_check(dbs, ws, other, root, THREE).report.read_text())
    assert report["not_counted"] == {deployment_id: "different parameters"}
    assert report["outcome"] == "incomplete" and report["deployments"] == []

    trial = _trial(dbs, ws, snapshot_dir, tmp_path, outputs).record.run_id
    record = root / deployment_id / "events.jsonl"
    record.write_text(record.read_text() + "\n")
    with pytest.raises(RefusedError, match="record changed"):
        _check(dbs, ws, trial, root, THREE)


def test_the_command_refuses_an_unknown_trial_with_code_2(
    dbs: Databases, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("pipeline.futures_trial.local_engines", lambda name: (dbs.app, dbs.app))
    assert main(["--database", "unused", "--workspace", _ws(dbs), "--trial", "nope"]) == 2
    assert capsys.readouterr().err.startswith("REFUSED: no trial nope")
