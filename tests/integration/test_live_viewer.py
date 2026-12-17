"""The paper-trading screens' server (A4 step 4b; decision 0058).

Why it matters: the screens are how the owner sees a paper deployment, its pairing with
the backtest and where it sits in the expected range. The server must report what the
ledger and the reports say (stop reason, fills, counts, the reconciliation's trades,
the monitoring range), show nothing from another workspace (rule 10), and be read-only.

The deployment is the runner with the fake broker on synthetic data (as in
test_live_reconcile), reconciled with the reference simulation in LEAN's place and
monitored against a stand-in trial (as in test_live_monitor).
"""

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from live.kill import send_kill
from live.reconcile import reconcile
from live.viewer import HOST, LiveReader, create_app
from pipeline.marketdata.futures import FuturesTables
from pipeline.outputs import OutputStore
from tests.integration.conftest import Databases
from tests.integration.test_live_monitor import _monitor, _trial, _ws
from tests.integration.test_live_monitor import _no_fsync as _no_fsync  # autouse fixture
from tests.integration.test_live_monitor import outputs as outputs  # the fixture
from tests.integration.test_live_reconcile import NQ, _deployed, _reference_rerun
from tests.integration.test_live_reconcile import tables as tables  # the module fixture
from tests.integration.test_research import snapshot_dir as snapshot_dir  # the module fixture


def _now() -> datetime:
    return datetime.now(UTC)


def test_the_overview_and_a_deployment_report_what_the_ledger_and_reports_say(
    dbs: Databases, tmp_path: Path, tables: FuturesTables, outputs: OutputStore,
    snapshot_dir: Path,
) -> None:  # fmt: skip
    ws = _ws(dbs)
    _, root, deployment_id, fills = _deployed(dbs, tmp_path, tables, ws=ws)
    reconcile(dbs.app, ws, deployment_id, spec=NQ, root=root,
              rerun=_reference_rerun([], dbs, ws), clock=_now)  # fmt: skip
    # Reconciled twice: the screen shows the latest.
    reconcile(dbs.app, ws, deployment_id, spec=NQ, root=root,
              rerun=_reference_rerun([], dbs, ws), clock=_now)  # fmt: skip
    trial = _trial(dbs, ws, snapshot_dir, tmp_path, outputs)
    _monitor(dbs, ws, trial.record.run_id, root, outputs, [])
    send_kill(dbs.app, ws, root, _now)  # reaches nothing: the deployment has stopped
    client = TestClient(create_app(LiveReader(dbs.app, ws, root)), base_url=f"http://{HOST}")

    response = client.get("/live/overview")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    body = response.json()
    [row] = body["deployments"]
    assert row["deployment_id"] == deployment_id and row["strategy_id"] == "orb"
    assert (row["broker"], row["stop_reason"], row["fills"]) == ("ibkr-paper", "finished", fills)
    assert row["config_version"] == 1 and row["risk_set_by_owner"] is False
    assert row["limits"] == {"max_position": 1, "max_daily_loss": 1000, "max_open_orders": 2}
    assert row["started_at"] < row["stopped_at"]
    r = row["reconciliation"]
    assert (r["sessions"], r["matched"], r["unexplained"], r["missed"]) == (3, fills, 0, 0)
    reports = sorted(int(p.name) for p in (root / deployment_id / "reconciliation").iterdir())
    assert len(reports) == 2 and r["report"] == reports[-1]
    assert r["mean_ticks"] == "-1.00"  # the reference fills a tick worse than the fake broker
    assert body["last_kill_switch"]["deployments"] == 0
    [m] = body["monitoring"]
    assert (m["trial"], m["deployments"], m["set_by_owner"]) == (trial.record.run_id, 1, False)
    assert [s["session"] for s in m["sessions"]] == ["2024-03-04", "2024-03-05", "2024-03-06"]
    assert m["percentiles"] == [5, 95]

    detail = client.get(f"/live/deployments/{deployment_id}").json()
    assert detail["deployment"] == row
    pairs = detail["pairs"]
    assert len(pairs) == fills and {p["kind"] for p in pairs} == {"matched"}
    assert [p["time"] for p in pairs] == sorted(p["time"] for p in pairs)
    assert all(p["ticks"] == "-1" and p["live_price"] and p["rerun_price"] for p in pairs)


def test_another_workspace_unknown_or_odd_ids_and_writes_are_refused(
    dbs: Databases, tmp_path: Path, tables: FuturesTables
) -> None:
    ws, root, deployment_id, _ = _deployed(dbs, tmp_path, tables)
    stranger = TestClient(create_app(LiveReader(dbs.app, f"ws-{uuid4()}", root)))
    assert stranger.get(f"/live/deployments/{deployment_id}").status_code == 404
    assert stranger.get("/live/overview").json()["deployments"] == []
    client = TestClient(create_app(LiveReader(dbs.app, ws, root)))
    assert client.get("/live/deployments/no-such").status_code == 404
    assert client.get("/live/deployments/a%20b").status_code == 422
    assert client.post("/live/overview").status_code == 405
    detail = client.get(f"/live/deployments/{deployment_id}").json()
    assert detail["pairs"] == [] and detail["deployment"]["reconciliation"] is None


def test_nothing_on_record_is_an_empty_overview(dbs: Databases, tmp_path: Path) -> None:
    client = TestClient(create_app(LiveReader(dbs.app, f"ws-{uuid4()}", tmp_path / "none")))
    assert client.get("/live/overview").json() == {
        "deployments": [],
        "last_kill_switch": None,
        "monitoring": [],
    }
