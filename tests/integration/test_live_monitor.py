"""Monitoring a strategy through the ledger and the results store (decision 0056).

Why it matters: the range must come from the trial the owner names, and only from one
that gate 08 measured and whose results were kept; the live side must be exactly the
deployments that ran that trial's code and parameters on the named broker. Monitoring
reads and must write nothing to the ledger, and its alert must carry no strategy content.

The trial is a stand-in backtest under the real algorithm folder's hash (as a paper
deployment records it); the deployment is the runner with the fake broker on synthetic
data, its record renamed to NQ (as in test_live_reconcile).
"""

import json
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from live import exit_check
from live.exit_check import trial_spec
from live.monitor import Monitoring, load_monitor_config, monitor
from live.reconcile import RefusedError
from live.run import ALGORITHM
from pipeline.gates.publishing import publish_thresholds
from pipeline.gates.runner import Mode
from pipeline.ledger.store import load_chain, set_workspace
from pipeline.marketdata.futures import FuturesTables
from pipeline.outputs import OutputStore, OutputStoreError
from pipeline.runs import Market, TrialResult, run_trial
from tests.integration.conftest import Databases, Storage, new_bucket
from tests.integration.test_gate_09 import _Backtest, _dev
from tests.integration.test_holdout_read import REPORTED, T, _gates
from tests.integration.test_live_reconcile import NQ, _deployed
from tests.integration.test_live_reconcile import tables as tables  # the module fixture
from tests.integration.test_research import HOLDOUT, _clock, _params
from tests.integration.test_research import snapshot_dir as snapshot_dir  # the module fixture

CONFIG = load_monitor_config(1)


@pytest.fixture(autouse=True)
def _no_fsync(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("live.record.os.fsync", lambda fd: None)


@pytest.fixture
def outputs(storage: Storage) -> OutputStore:
    return OutputStore(storage.client, new_bucket(storage.client, lock_mode=None))


def _trial(
    dbs: Databases, ws: str, snapshot_dir: Path, tmp: Path, outputs: OutputStore | None,
    omit: tuple[str, ...] = (), params: dict[str, str] | None = None,
) -> TrialResult:  # fmt: skip
    return run_trial(
        dbs.app, workspace_id=ws, strategy_id="orb", algorithm=ALGORITHM,
        snapshot_dir=snapshot_dir, parameters=params or _params(snapshot_dir), seed=3,
        pipeline_version="test", work=tmp / uuid4().hex, clock=_clock(),
        thresholds=REPORTED, mode=Mode.STANDARD, gates=_gates(omit), applies=lambda _g: True,
        backtest=_Backtest(snapshot_dir, _dev), market=Market.FUTURES, holdout=HOLDOUT,
        outputs=outputs,
    )  # fmt: skip


def _ws(dbs: Databases) -> str:
    ws = f"ws-{uuid4()}"
    publish_thresholds(dbs.app, ws, REPORTED, lambda: T)
    return ws


def _kinds(dbs: Databases, ws: str) -> list[str]:
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        return [r.kind.value for r in load_chain(conn, ws)]


def _monitor(
    dbs: Databases,
    ws: str,
    trial: str,
    root: Path,
    outputs: OutputStore,
    alerts: list[str],
    broker: str = "ibkr-paper",
) -> Monitoring:
    return monitor(dbs.app, ws, trial, spec=NQ, outputs=outputs, config=CONFIG, broker=broker,
                   root=root, alert=alerts.append,
                   clock=lambda: datetime(2026, 12, 17, tzinfo=UTC))  # fmt: skip


def test_a_deployment_is_measured_against_its_trial_and_nothing_is_written(
    dbs: Databases, tmp_path: Path, tables: FuturesTables, outputs: OutputStore,
    snapshot_dir: Path,
) -> None:  # fmt: skip
    ws, root, deployment_id, fills = _deployed(dbs, tmp_path, tables, ws=_ws(dbs))
    trial = _trial(dbs, ws, snapshot_dir, tmp_path, outputs)
    before = _kinds(dbs, ws)
    alerts: list[str] = []
    m = _monitor(dbs, ws, trial.record.run_id, root, outputs, alerts)
    assert _kinds(dbs, ws) == before
    report = json.loads(m.report.read_text())
    assert m.report == root / "monitoring" / trial.record.run_id / "report.json"
    assert report["deployments"] == [deployment_id] and report["not_counted"] == {}
    assert [s["session"] for s in report["sessions"]] == ["2024-03-04", "2024-03-05",
                                                          "2024-03-06"]  # fmt: skip
    assert sum(s["executions"] for s in report["sessions"]) == fills
    assert (report["config_version"], report["set_by_owner"]) == (1, False)
    assert report["alert"] == bool(alerts)
    # Every alert names the strategy id and a count, never prices or parameters.
    for a in alerts:
        assert a == f"Gate 11: strategy orb has been outside its expected range for " \
                    f"{report['outside_run']} sessions."  # fmt: skip
    # The same inputs give the same report (the draws come from the trial's seed).
    again = _monitor(dbs, ws, trial.record.run_id, root, outputs, [])
    assert json.loads(again.report.read_text()) == report


def test_another_broker_or_other_parameters_are_not_counted(
    dbs: Databases, tmp_path: Path, tables: FuturesTables, outputs: OutputStore,
    snapshot_dir: Path,
) -> None:  # fmt: skip
    ws, root, deployment_id, _ = _deployed(dbs, tmp_path, tables, ws=_ws(dbs))
    trial = _trial(dbs, ws, snapshot_dir, tmp_path, outputs)
    m = _monitor(dbs, ws, trial.record.run_id, root, outputs, [], broker="ibkr")
    report = json.loads(m.report.read_text())
    assert report["deployments"] == [] and report["sessions"] == []
    assert report["not_counted"] == {deployment_id: "a different broker"}
    other = _trial(dbs, ws, snapshot_dir, tmp_path, outputs,
                   params={**_params(snapshot_dir), "range_minutes": "31"})  # fmt: skip
    m = _monitor(dbs, ws, other.record.run_id, root, outputs, [])
    assert json.loads(m.report.read_text())["not_counted"] == {
        deployment_id: "different parameters"
    }


def test_a_trial_without_gate_08_kept_results_or_a_record_is_refused(
    dbs: Databases, tmp_path: Path, outputs: OutputStore, snapshot_dir: Path
) -> None:
    ws, root = _ws(dbs), tmp_path / "live"
    no_08 = _trial(dbs, ws, snapshot_dir, tmp_path, outputs, omit=("08",))
    with pytest.raises(RefusedError, match="gate 08"):
        _monitor(dbs, ws, no_08.record.run_id, root, outputs, [])
    not_kept = _trial(dbs, ws, snapshot_dir, tmp_path, None)
    with pytest.raises(OutputStoreError, match="not stored"):
        _monitor(dbs, ws, not_kept.record.run_id, root, outputs, [])
    with pytest.raises(LookupError, match="no trial"):
        _monitor(dbs, ws, "no-such-run", root, outputs, [])
    assert not (root / "monitoring").exists()


def test_two_deployments_on_the_same_session_are_refused(
    dbs: Databases, tmp_path: Path, tables: FuturesTables, outputs: OutputStore,
    snapshot_dir: Path,
) -> None:  # fmt: skip
    ws, root, _, _ = _deployed(dbs, tmp_path, tables, ws=_ws(dbs))
    # A second deployment of the same strategy over the same days, in the same workspace.
    _, root2, second, _ = _deployed(dbs, tmp_path / "b", tables, ws=ws)
    (root2 / second).rename(root / second)
    trial = _trial(dbs, ws, snapshot_dir, tmp_path, outputs)
    with pytest.raises(RefusedError, match="same session"):
        _monitor(dbs, ws, trial.record.run_id, root, outputs, [])


def test_no_deployment_yet_is_no_measurement(
    dbs: Databases, tmp_path: Path, outputs: OutputStore, snapshot_dir: Path
) -> None:
    ws = _ws(dbs)
    trial = _trial(dbs, ws, snapshot_dir, tmp_path, outputs)
    m = _monitor(dbs, ws, trial.record.run_id, tmp_path / "live", outputs, [])
    assert (m.sessions, m.assessment.alert) == (0, False)
    assert date.fromisoformat(json.loads(m.report.read_text())["made_at"][:10]) == date(
        2026, 12, 17
    )


def test_the_commands_take_the_market_from_the_trial(
    dbs: Databases, tmp_path: Path, snapshot_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The monitor, exit check, rule sheet and handover read the spec from the trial's own
    # parameters, so an MNQ trial is never measured as NQ (decision 0071).
    ws = _ws(dbs)
    synthetic = _trial(dbs, ws, snapshot_dir, tmp_path, None)  # SYN_NQ: no live market
    run_id = synthetic.record.run_id
    with pytest.raises(RefusedError, match="knows no market 'SYN_NQ'"):
        trial_spec(dbs.app, ws, run_id)
    with pytest.raises(LookupError):
        trial_spec(dbs.app, ws, "no-such-trial")
    # The synthetic snapshot has no MNQ to run a trial on: the same trial as MNQ recorded it.
    real = exit_check.trial_run(dbs.app, ws, run_id)
    as_mnq = real.model_copy(update={"parameters": {**real.parameters, "root": "MNQ"}})
    monkeypatch.setattr(exit_check, "trial_run", lambda db, w, r: as_mnq)
    assert trial_spec(dbs.app, ws, run_id).universe.root == "MNQ"  # type: ignore[union-attr]
