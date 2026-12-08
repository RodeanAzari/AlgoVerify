"""Every run is logged: rule 1 of CLAUDE.md and the phase 1 exit gate (docs/08).

Why each test matters: the ``trial_started`` record must be committed before the engine
starts, so a crash cannot hide a trial; cancelled, crashed and errored runs count
(docs/03, "Trial accounting"); the trial count is the denominator of gate 06, so two
runs started at once must not share a number; the run record holds strategy content, so
it is scoped to one workspace (rule 10) and its messages carry no content (rule 9).

The engine is replaced by a stand-in here; tests/integration/test_runs_lean.py runs LEAN.
"""

import itertools
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError, NoResultFound

from engine.runner import EQUITY_MOUNT, LEAN_IMAGE, EngineError, Fill, RunOutput
from pipeline.gates.publishing import publish_thresholds
from pipeline.gates.runner import Gate, Mode
from pipeline.gates.thresholds import Thresholds, load_thresholds
from pipeline.ledger.canonical import JSONValue, payload_hash
from pipeline.ledger.chain import EventKind, LedgerRecord, verify_chain
from pipeline.ledger.store import load_chain, set_workspace
from pipeline.marketdata.synthetic import SyntheticParams, build_snapshot
from pipeline.runs import (
    Backtest,
    GateInputs,
    RunRecord,
    TrialResult,
    load_run,
    record_payload,
    result_payload,
    run_trial,
)
from tests.integration.conftest import Databases, session_close_times
from tests.integration.test_threshold_publishing import PUBLISHED, T, changed_mark

OUTPUT = RunOutput(
    fills=[Fill(1, "S0001", "2001-01-03T14:30:00Z", Decimal(10), Decimal("12.5"))],
    equity=[(session_close_times(1)[0], Decimal("100000"))],
    log="",
)
PARAMS = {"ticker": "S0001", "fast": "5"}


@pytest.fixture(scope="module")
def snapshot_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("snap") / "s"
    build_snapshot(root, seed=1, start=date(2001, 1, 2), end=date(2003, 1, 31),
                   params=SyntheticParams(n_securities=3, index_size=2))  # fmt: skip
    return root


@pytest.fixture(scope="module")
def algorithm(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("algo")
    (root / "main.py").write_text("# stand-in; the engine is replaced in these tests\n")
    return root


def _clock() -> Callable[[], datetime]:
    ticks = itertools.count()
    return lambda: datetime(2026, 11, 27, 12, tzinfo=UTC) + timedelta(seconds=next(ticks))


def _returns(output: RunOutput) -> Backtest:
    def backtest(*, lean_data: Path, algorithm: Path, parameters: dict[str, str],
                 work: Path, data_mount: str = EQUITY_MOUNT) -> RunOutput:  # fmt: skip
        return output

    return backtest


def _raises(exc: BaseException) -> Backtest:
    def backtest(*, lean_data: Path, algorithm: Path, parameters: dict[str, str],
                 work: Path, data_mount: str = EQUITY_MOUNT) -> RunOutput:  # fmt: skip
        raise exc

    return backtest


def _run(
    db: Engine,
    workspace_id: str,
    snapshot_dir: Path,
    algorithm: Path,
    work: Path,
    backtest: Backtest,
    strategy_id: str = "strategy-a",
    gates: Callable[[GateInputs], list[Gate]] = lambda _inputs: [],
    mode: Mode = Mode.STANDARD,
) -> TrialResult:
    return run_trial(
        db, workspace_id=workspace_id, strategy_id=strategy_id, algorithm=algorithm,
        snapshot_dir=snapshot_dir, parameters=PARAMS, seed=7, pipeline_version="test",
        work=work / uuid4().hex, clock=_clock(), thresholds=load_thresholds(2), mode=mode,
        gates=gates, applies=lambda _gate: True, backtest=backtest,
    )  # fmt: skip


def _chain(db: Engine, workspace_id: str) -> list[LedgerRecord]:
    with db.begin() as conn:
        set_workspace(conn, workspace_id)
        return load_chain(conn, workspace_id)


def _closing_hash(run_id: str, **payload: JSONValue) -> str:
    return payload_hash({"run_id": run_id, **payload})


@pytest.fixture
def ws() -> str:
    return f"ws-{uuid4()}"


def test_trial_is_committed_before_the_engine_starts(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    seen: list[LedgerRecord] = []

    def backtest(*, lean_data: Path, algorithm: Path, parameters: dict[str, str],
                 work: Path, data_mount: str = EQUITY_MOUNT) -> RunOutput:  # fmt: skip
        # A separate connection sees only committed rows.
        seen.extend(_chain(dbs.app, ws))
        assert (lean_data / "daily").is_dir()  # the snapshot was converted for LEAN
        return OUTPUT

    result = _run(dbs.app, ws, snapshot_dir, algorithm, tmp_path, backtest)

    assert [r.kind for r in seen] == [EventKind.TRIAL_STARTED]
    assert seen[0].run_id == result.record.run_id
    chain = _chain(dbs.app, ws)
    assert [r.kind for r in chain] == [EventKind.TRIAL_STARTED, EventKind.RUN_FINISHED]
    assert verify_chain(chain).ok
    assert result.result_hash == payload_hash(result_payload(OUTPUT))
    assert chain[1].payload_hash == _closing_hash(
        result.record.run_id, status="completed", result_hash=result.result_hash,
        mode="standard", first_failed=None,
    )  # fmt: skip


def test_ledger_and_run_record_agree(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    result = _run(dbs.app, ws, snapshot_dir, algorithm, tmp_path, _returns(OUTPUT))
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        stored = load_run(conn, ws, result.record.run_id)
    started = _chain(dbs.app, ws)[0]

    assert stored == result.record
    assert stored.parameters == PARAMS
    assert stored.engine_version == LEAN_IMAGE
    assert (stored.thresholds_version, stored.mode) == ("2-draft", Mode.STANDARD)
    # The ledger's payload hash commits to the full record, parameters included.
    assert started.payload_hash == payload_hash(record_payload(stored))
    for field in ("strategy_id", "trial_number", "run_id", "code_hash", "data_snapshot_id",
                  "engine_version", "seed", "spec_hash", "thresholds_version"):  # fmt: skip
        assert getattr(started, field) == getattr(stored, field), field
    assert started.created_at == stored.created_at


def test_engine_error_is_recorded_and_raised(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    with pytest.raises(EngineError, match="read no data"):
        _run(dbs.app, ws, snapshot_dir, algorithm, tmp_path,
             _raises(EngineError("the backtest read no data")))  # fmt: skip
    started, finished = _chain(dbs.app, ws)
    assert finished.kind is EventKind.RUN_FINISHED
    assert finished.payload_hash == _closing_hash(
        str(started.run_id), status="error", error="EngineError: the backtest read no data"
    )


def test_unexpected_error_records_its_type_but_not_its_message(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    with pytest.raises(ValueError, match="fast=5"):
        _run(dbs.app, ws, snapshot_dir, algorithm, tmp_path,
             _raises(ValueError("bad parameter fast=5")))  # fmt: skip
    started, finished = _chain(dbs.app, ws)
    assert finished.payload_hash == _closing_hash(
        str(started.run_id), status="error", error="ValueError"
    )


def test_interrupted_run_is_recorded_as_cancelled(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    with pytest.raises(KeyboardInterrupt):
        _run(dbs.app, ws, snapshot_dir, algorithm, tmp_path, _raises(KeyboardInterrupt()))
    started, cancelled = _chain(dbs.app, ws)
    assert cancelled.kind is EventKind.RUN_CANCELLED
    assert cancelled.payload_hash == _closing_hash(str(started.run_id), status="cancelled")


def test_failed_runs_count_and_each_strategy_counts_its_own(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    a1 = _run(dbs.app, ws, snapshot_dir, algorithm, tmp_path, _returns(OUTPUT))
    with pytest.raises(EngineError):
        _run(dbs.app, ws, snapshot_dir, algorithm, tmp_path, _raises(EngineError("x")))
    b1 = _run(dbs.app, ws, snapshot_dir, algorithm, tmp_path, _returns(OUTPUT), "strategy-b")
    a3 = _run(dbs.app, ws, snapshot_dir, algorithm, tmp_path, _returns(OUTPUT))

    assert (a1.record.trial_number, b1.record.trial_number, a3.record.trial_number) == (1, 1, 3)
    other = f"ws-{uuid4()}"  # another workspace's count is its own
    assert _run(dbs.app, other, snapshot_dir, algorithm, tmp_path,
                _returns(OUTPUT)).record.trial_number == 1  # fmt: skip


def test_concurrent_runs_get_distinct_trial_numbers(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(
            lambda _: _run(dbs.app, ws, snapshot_dir, algorithm, tmp_path, _returns(OUTPUT)),
            range(6),
        ))  # fmt: skip
    assert sorted(r.record.trial_number for r in results) == [1, 2, 3, 4, 5, 6]
    assert verify_chain(_chain(dbs.app, ws)).ok


def test_bad_inputs_raise_before_anything_is_recorded(
    dbs: Databases, ws: str, snapshot_dir: Path, tmp_path: Path
) -> None:
    empty = tmp_path / "empty-algo"
    empty.mkdir()
    with pytest.raises(ValueError, match="no files"):
        _run(dbs.app, ws, snapshot_dir, empty, tmp_path, _returns(OUTPUT))
    assert _chain(dbs.app, ws) == []


# The owner is included because RLS is FORCEd: without FORCE the table owner bypasses it.
@pytest.mark.parametrize("role", ["app", "owner"])
def test_run_records_are_scoped_to_their_workspace(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path, role: str
) -> None:
    run_id = _run(dbs.app, ws, snapshot_dir, algorithm, tmp_path, _returns(OUTPUT)).record.run_id
    engine = dbs.app if role == "app" else dbs.owner
    with engine.begin() as conn:
        set_workspace(conn, f"ws-{uuid4()}")
        with pytest.raises(NoResultFound):
            load_run(conn, ws, run_id)
        assert conn.execute(text("SELECT count(*) FROM runs")).scalar_one() == 0
    with engine.begin() as conn:  # no workspace set: no rows (fails closed)
        assert conn.execute(text("SELECT count(*) FROM runs")).scalar_one() == 0


def test_cannot_insert_a_run_into_another_workspace(dbs: Databases, ws: str) -> None:
    with pytest.raises(DBAPIError, match="row-level security"), dbs.app.begin() as conn:
        set_workspace(conn, f"ws-{uuid4()}")
        conn.execute(
            text(
                "INSERT INTO runs (workspace_id, run_id, strategy_id, trial_number, created_at,"
                " code_hash, parameters, seed, data_snapshot_id, engine_version,"
                " pipeline_version) VALUES (:w, 'r', 's', 1, now(), repeat('0', 64), '{}', 0,"
                " repeat('0', 64), 'e', 'p')"
            ),
            {"w": ws},
        )


@pytest.mark.parametrize(
    "statement", ["UPDATE runs SET seed = 1", "DELETE FROM runs", "TRUNCATE runs"]
)
def test_app_role_cannot_change_run_records(dbs: Databases, ws: str, statement: str) -> None:
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        with pytest.raises(DBAPIError, match="permission denied"):
            conn.execute(text(statement))


def test_run_record_refuses_non_string_parameters() -> None:
    with pytest.raises(ValueError, match="parameters"):
        RunRecord(
            workspace_id="w", run_id="r", strategy_id="s", trial_number=1,
            created_at=datetime(2026, 1, 1, tzinfo=UTC), spec_hash=None, code_hash="0" * 64,
            parameters={"fast": 5}, seed=0, data_snapshot_id="0" * 64,  # type: ignore[dict-item]
            engine_version="e", pipeline_version="p", thresholds_version=None, mode=None,
        )  # fmt: skip


def test_lookahead_reruns_on_an_equity_trial_are_refused_before_recording(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    # Gate 00's truncation reruns are built for futures only (decision 0029).
    def backtest(**_: object) -> RunOutput:
        raise AssertionError("nothing may run")

    with pytest.raises(ValueError, match="futures trials only"):
        run_trial(
            dbs.app, workspace_id=ws, strategy_id="s", algorithm=algorithm,
            snapshot_dir=snapshot_dir, parameters=PARAMS, seed=7, pipeline_version="test",
            work=tmp_path / "w", clock=_clock(), thresholds=load_thresholds(2),
            mode=Mode.STANDARD, gates=lambda _i: [], applies=lambda _g: True,
            backtest=backtest, lookahead=True,
        )  # fmt: skip
    assert _chain(dbs.app, ws) == []


@pytest.mark.parametrize("permutations", [1, -1])
def test_permutation_runs_on_an_equity_trial_are_refused_before_recording(
    dbs: Databases,
    ws: str,
    snapshot_dir: Path,
    algorithm: Path,
    tmp_path: Path,
    permutations: int,
) -> None:
    # Gate 06's permuted markets are built for futures only (decision 0033).
    def backtest(**_: object) -> RunOutput:
        raise AssertionError("nothing may run")

    with pytest.raises(ValueError, match="futures trials only"):
        run_trial(
            dbs.app, workspace_id=ws, strategy_id="s", algorithm=algorithm,
            snapshot_dir=snapshot_dir, parameters=PARAMS, seed=7, pipeline_version="test",
            work=tmp_path / "w", clock=_clock(), thresholds=load_thresholds(2),
            mode=Mode.STANDARD, gates=lambda _i: [], applies=lambda _g: True,
            backtest=backtest, permutations=permutations,
        )  # fmt: skip
    assert _chain(dbs.app, ws) == []


def test_a_trial_on_unpublished_marks_is_refused_before_recording(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    def trial(t: Thresholds) -> object:
        return run_trial(
            dbs.app, workspace_id=ws, strategy_id="s", algorithm=algorithm,
            snapshot_dir=snapshot_dir, parameters=PARAMS, seed=7, pipeline_version="test",
            work=tmp_path / uuid4().hex, clock=_clock(), thresholds=t, mode=Mode.STANDARD,
            gates=lambda _inputs: [], applies=lambda _gate: True, backtest=_returns(OUTPUT),
        )  # fmt: skip

    with pytest.raises(ValueError, match="no threshold_change"):
        trial(PUBLISHED)
    assert [r.kind for r in _chain(dbs.app, ws)] == []
    publish_thresholds(dbs.app, ws, PUBLISHED, lambda: T)
    with pytest.raises(ValueError, match="changed after it was published"):
        trial(changed_mark(PUBLISHED))
    assert [r.kind for r in _chain(dbs.app, ws)] == [EventKind.THRESHOLD_CHANGE]
    trial(PUBLISHED)
    kinds = [r.kind for r in _chain(dbs.app, ws)]
    assert kinds[:2] == [EventKind.THRESHOLD_CHANGE, EventKind.TRIAL_STARTED]
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        assert conn.execute(text("SELECT thresholds_version FROM runs")).scalar_one() == "99"
