"""Every run's ending and result can be read back and checked against the ledger
(decision 0038; docs/12, "Results viewer").

Why each test matters:
- The ledger holds only hashes. The viewer shows how each run ended (``run_closes``) and
  its fills and equity (the output store), so both must reproduce the hashes the ledger
  committed to, or the viewer could show a result the ledger never recorded.
- A stored result read under the wrong hash, or altered after it was written, is refused.
- A result that cannot be kept closes its run as an error, which still counts (CLAUDE.md
  rule 15), never as a completed run with nothing behind it.
- Closing payloads carry no strategy content (rule 9): errors by type only.
- ``run_closes`` is append-only and scoped to its workspace (rules 2 and 10).
"""

from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest
from botocore.exceptions import ClientError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from pipeline.futures_trial import opening_range_spec
from pipeline.gates.runner import Mode
from pipeline.gates.thresholds import load_thresholds
from pipeline.ledger.canonical import JSONValue, payload_hash
from pipeline.ledger.chain import EventKind, LedgerRecord
from pipeline.ledger.store import set_workspace
from pipeline.marketdata.synthetic import SyntheticParams, build_snapshot
from pipeline.marketdata.synthetic_futures import build_futures_snapshot
from pipeline.outputs import OutputStore, OutputStoreError, output_key
from pipeline.runs import result_payload, run_exploration, run_trial
from pipeline.sweep import plan_sweep, run_planned_sweep
from tests.integration.conftest import Databases, Storage, new_bucket
from tests.integration.test_research import (
    DATA_END,
    DATA_START,
    END,
    HOLDOUT,
    THRESHOLDS,
    _Backtest,
    _chain,
    _clock,
    _closes,
    _next,
    _params,
    _rising,
)
from tests.integration.test_runs import OUTPUT, PARAMS, _returns
from tests.integration.test_sweep import _SweepBacktest


@pytest.fixture(scope="module")
def snapshot_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("fut") / "s"
    build_futures_snapshot(root, seed=1, start=DATA_START, end=DATA_END)
    return root


@pytest.fixture(scope="module")
def algorithm(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("algo")
    (root / "main.py").write_text("# stand-in; the engine is replaced in these tests\n")
    return root


@pytest.fixture(scope="module")
def outputs(storage: Storage) -> OutputStore:
    return OutputStore(storage.client, new_bucket(storage.client, lock_mode=None))


@pytest.fixture
def ws() -> str:
    return f"ws-{uuid4()}"


def _research(dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, work: Path,
              backtest: _Backtest, outputs: OutputStore | None) -> None:  # fmt: skip
    run_exploration(
        dbs.app, workspace_id=ws, strategy_id="nq", algorithm=algorithm,
        snapshot_dir=snapshot_dir, parameters=_params(snapshot_dir), seed=0,
        pipeline_version="test", work=work / uuid4().hex, clock=_clock(),
        thresholds=THRESHOLDS, holdout=HOLDOUT, backtest=backtest, outputs=outputs,
    )  # fmt: skip


def _closes_of(dbs: Databases, ws: str) -> dict[str, tuple[str, dict[str, JSONValue]]]:
    """run_id -> (kind, payload) from run_closes."""
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        rows = conn.execute(text("SELECT run_id, kind, payload FROM run_closes")).all()
    return {r.run_id: (r.kind, r.payload) for r in rows}


def _closing_records(dbs: Databases, ws: str) -> dict[str, LedgerRecord]:
    ends = (EventKind.RUN_FINISHED, EventKind.RUN_CANCELLED)
    return {r.run_id: r for r in _chain(dbs, ws) if r.kind in ends and r.run_id is not None}


def _assert_closes_match_the_ledger(dbs: Databases, ws: str) -> dict[str, dict[str, JSONValue]]:
    closes, records = _closes_of(dbs, ws), _closing_records(dbs, ws)
    assert closes.keys() == records.keys() and closes
    for run_id, (kind, payload) in closes.items():
        assert kind == records[run_id].kind.value
        assert payload_hash(payload) == records[run_id].payload_hash
    return {run_id: payload for run_id, (_, payload) in closes.items()}


def test_a_stored_result_reads_back_only_under_its_hash(outputs: OutputStore, ws: str) -> None:
    run_id = str(uuid4())
    result = result_payload(OUTPUT)
    result_hash = outputs.put(ws, run_id, result)
    assert result_hash == payload_hash(result)
    assert outputs.get(ws, run_id, result_hash) == result

    other = payload_hash({"equity": []})
    with pytest.raises(OutputStoreError, match="not stored"):
        outputs.get(ws, run_id, other)
    with pytest.raises(OutputStoreError, match="not stored"):
        outputs.get(f"ws-{uuid4()}", run_id, result_hash)  # another workspace's prefix
    # Bytes changed after writing, even to equivalent JSON, are refused.
    outputs._client.put_object(Bucket=outputs._bucket, Key=output_key(ws, run_id, result_hash),
                               Body=b'{"equity": [], "fills": []}')  # fmt: skip
    with pytest.raises(OutputStoreError, match="does not match the ledger"):
        outputs.get(ws, run_id, result_hash)


@pytest.mark.parametrize(
    ("workspace_id", "run_id", "result_hash"),
    [("../x", "r", "a" * 64), ("a/b", "r", "a" * 64), ("", "r", "a" * 64),
     ("w", "r/../s", "a" * 64), ("w", "r", "A" * 64), ("w", "r", "a" * 63)],
)  # fmt: skip
def test_object_keys_refuse_unsafe_parts(workspace_id: str, run_id: str, result_hash: str) -> None:
    with pytest.raises(ValueError, match=r"object key|64 lowercase hex"):
        output_key(workspace_id, run_id, result_hash)


def test_object_keys_are_prefixed_by_workspace() -> None:
    assert output_key("w-1", "r_2", "0" * 64) == f"runs/w-1/r_2/{'0' * 64}.json"


def test_a_research_run_keeps_its_result_and_a_readable_close(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path,
    outputs: OutputStore,
) -> None:  # fmt: skip
    backtest = _Backtest(_closes(snapshot_dir), _rising)
    _research(dbs, ws, snapshot_dir, algorithm, tmp_path, backtest, outputs)

    [(run_id, payload)] = _assert_closes_match_the_ledger(dbs, ws).items()
    assert payload["status"] == "completed" and payload["mode"] == "research"
    result_hash = payload["result_hash"]
    assert isinstance(result_hash, str)
    stored = outputs.get(ws, run_id, result_hash)
    assert isinstance(stored, dict) and len(stored["equity"]) == len(_closes(snapshot_dir))  # type: ignore[arg-type]


def test_without_a_store_the_close_is_still_readable(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path,
    outputs: OutputStore,
) -> None:  # fmt: skip
    _research(dbs, ws, snapshot_dir, algorithm, tmp_path,
              _Backtest(_closes(snapshot_dir), _rising), None)  # fmt: skip
    [(run_id, payload)] = _assert_closes_match_the_ledger(dbs, ws).items()
    assert isinstance(payload["result_hash"], str)
    with pytest.raises(OutputStoreError, match="not stored"):
        outputs.get(ws, run_id, payload["result_hash"])


def test_failed_and_cancelled_runs_have_readable_closes_without_content(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path,
    outputs: OutputStore,
) -> None:  # fmt: skip
    closes = _closes(snapshot_dir)
    with pytest.raises(ValueError, match="range_minutes=17"):
        _research(dbs, ws, snapshot_dir, algorithm, tmp_path,
                  _Backtest(closes, _rising, ValueError("range_minutes=17")), outputs)  # fmt: skip
    with pytest.raises(KeyboardInterrupt):
        _research(dbs, ws, snapshot_dir, algorithm, tmp_path,
                  _Backtest(closes, _rising, KeyboardInterrupt()), outputs)  # fmt: skip

    payloads = _assert_closes_match_the_ledger(dbs, ws).values()
    endings = sorted(({k: v for k, v in p.items() if k != "run_id"} for p in payloads), key=len)
    assert endings == [{"status": "cancelled"}, {"status": "error", "error": "ValueError"}]
    assert {k for k, _ in _closes_of(dbs, ws).values()} == {"run_finished", "run_cancelled"}


def test_a_result_that_cannot_be_kept_closes_the_run_as_an_error(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path,
    storage: Storage,
) -> None:  # fmt: skip
    missing = OutputStore(storage.client, f"algoverify-test-missing-{uuid4().hex[:12]}")
    with pytest.raises(ClientError):
        _research(dbs, ws, snapshot_dir, algorithm, tmp_path,
                  _Backtest(_closes(snapshot_dir), _rising), missing)  # fmt: skip

    [payload] = _assert_closes_match_the_ledger(dbs, ws).values()
    assert {k: v for k, v in payload.items() if k != "run_id"} == {
        "status": "error",
        "error": "NoSuchBucket",
    }  # botocore's ClientError subclass; fmt: skip
    assert _next(dbs, ws) == 2  # it still counts


def test_every_completed_sweep_cell_keeps_its_result(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path,
    outputs: OutputStore,
) -> None:  # fmt: skip
    plan = plan_sweep(
        dbs.app, workspace_id=ws, strategy_id="nq", spec=opening_range_spec(),
        base_parameters=_params(snapshot_dir, END), values={"range_minutes": 3},
        snapshot_dir=snapshot_dir, thresholds=THRESHOLDS,
    )  # fmt: skip
    backtest = _SweepBacktest(_closes(snapshot_dir), {"35": ValueError("cell")})
    result = run_planned_sweep(
        dbs.app, plan, algorithm=algorithm, snapshot_dir=snapshot_dir, seed=0,
        pipeline_version="test", work=tmp_path / "w", clock=_clock(), thresholds=THRESHOLDS,
        holdout=HOLDOUT, backtest=backtest, outputs=outputs,
    )  # fmt: skip

    payloads = _assert_closes_match_the_ledger(dbs, ws)
    assert len(payloads) == 3
    for cell in result.runs:
        payload = payloads[cell.record.run_id]
        if cell.result is None:
            assert payload["status"] == "error"
            continue
        assert payload["result_hash"] == cell.result.result_hash
        assert outputs.get(ws, cell.record.run_id, cell.result.result_hash) == result_payload(
            cell.result.output
        )


def test_a_gated_trial_keeps_its_result(
    dbs: Databases, ws: str, algorithm: Path, tmp_path: Path, outputs: OutputStore
) -> None:
    snapshot = tmp_path / "s"
    build_snapshot(snapshot, seed=1, start=date(2001, 1, 2), end=date(2003, 1, 31),
                   params=SyntheticParams(n_securities=3, index_size=2))  # fmt: skip
    trial = run_trial(
        dbs.app, workspace_id=ws, strategy_id="s", algorithm=algorithm,
        snapshot_dir=snapshot, parameters=PARAMS, seed=7, pipeline_version="test",
        work=tmp_path / "w", clock=_clock(), thresholds=load_thresholds(2),
        mode=Mode.STANDARD, gates=lambda _inputs: [], applies=lambda _gate: True,
        backtest=_returns(OUTPUT), outputs=outputs,
    )  # fmt: skip
    [payload] = _assert_closes_match_the_ledger(dbs, ws).values()
    assert payload["result_hash"] == trial.result_hash
    assert payload["mode"] == "standard" and payload["status"] == "completed"
    assert outputs.get(ws, trial.record.run_id, trial.result_hash) == result_payload(trial.output)


def test_run_closes_is_append_only_and_scoped_to_its_workspace(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    _research(dbs, ws, snapshot_dir, algorithm, tmp_path,
              _Backtest(_closes(snapshot_dir), _rising), None)  # fmt: skip
    [run_id] = _closes_of(dbs, ws)
    insert = text("INSERT INTO run_closes (workspace_id, run_id, kind, payload, created_at)"
                  " VALUES (:w, :r, 'run_finished', CAST(:p AS jsonb), now())")  # fmt: skip
    # A run closes once, and a payload names its own run (checked before the key).
    with pytest.raises(IntegrityError, match="run_closes_pkey"), dbs.app.begin() as conn:
        set_workspace(conn, ws)
        conn.execute(insert, {"w": ws, "r": run_id, "p": f'{{"run_id": "{run_id}"}}'})
    with pytest.raises(IntegrityError, match="run_closes_check"), dbs.app.begin() as conn:
        set_workspace(conn, ws)
        conn.execute(insert, {"w": ws, "r": run_id, "p": '{"run_id": "another"}'})
    for statement in ("UPDATE run_closes SET kind = 'run_cancelled'", "DELETE FROM run_closes"):
        with pytest.raises(DBAPIError), dbs.app.begin() as conn:
            set_workspace(conn, ws)
            conn.execute(text(statement))
    stranger = f"ws-{uuid4()}"
    with dbs.app.begin() as conn:
        set_workspace(conn, stranger)
        assert conn.execute(text("SELECT count(*) FROM run_closes")).scalar_one() == 0
    with pytest.raises(DBAPIError), dbs.app.begin() as conn:
        set_workspace(conn, stranger)
        conn.execute(insert, {"w": ws, "r": run_id, "p": f'{{"run_id": "{run_id}"}}'})
