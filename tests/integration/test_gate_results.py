"""Gate results are recorded with the run (docs/02 "gate_results", docs/03 "The ledger").

Why each test matters: every gate of every run must leave a row and a hashed ledger
record, or a verdict could be shown that the ledger cannot back; the results and the
closing record are written all together or not at all, so a half-recorded run cannot look
complete; the recorded values must be exact, because they are compared against marks;
and gate results are strategy content, scoped to one workspace (rule 10).
"""

import itertools
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

import pipeline.runs as runs
from engine.runner import EQUITY_MOUNT, Fill, RunOutput
from pipeline.gates.runner import Gate, Measurement, Mode, Outcome
from pipeline.gates.thresholds import load_thresholds
from pipeline.ledger.canonical import payload_hash
from pipeline.ledger.chain import EventKind, LedgerEntry, LedgerRecord, verify_chain
from pipeline.ledger.store import append_event, load_chain, set_workspace
from pipeline.marketdata.synthetic import SyntheticParams, build_snapshot
from pipeline.runs import GateInputs, TrialResult, gate_payload, load_gate_results, run_trial
from pipeline.spec.schema import GateId
from tests.integration.conftest import Databases, session_close_times

OUTPUT = RunOutput(
    fills=[Fill(1, "S0001", "2001-01-03T14:30:00Z", Decimal(10), Decimal("12.5"))],
    equity=[(session_close_times(1)[0], Decimal("100000"))],
    log="",
)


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


CHECKS = {"full_calendar_years": Decimal(5), "lookahead_trade_match": Decimal(1)}


def _gates(trades: str, p_value: str) -> Callable[[GateInputs], list[Gate]]:
    """Gates 00, 02 and 08 measuring fixed values, as thresholds version 2 names them."""

    def build(inputs: GateInputs) -> list[Gate]:
        assert inputs.output == OUTPUT  # gates are built from the backtest's own output
        return [
            Gate("00", lambda: Measurement("independent_trades", Decimal(trades), {}, CHECKS)),
            Gate(
                "02",
                lambda: Measurement("p_value_vs_random_entries", Decimal(p_value), {"draws": 1000}),
            ),
            Gate(
                "08",
                lambda: Measurement("drawdown_p05_p95", None, {"p05": "-0.12", "p95": "-0.31"}),
            ),
        ]

    return build


def _run(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path,
    gates: Callable[[GateInputs], list[Gate]], mode: Mode = Mode.STANDARD,
    applies: Callable[[GateId], bool] = lambda _g: True,
) -> TrialResult:  # fmt: skip
    ticks = itertools.count()

    def backtest(*, lean_data: Path, algorithm: Path, parameters: dict[str, str],
                 work: Path, data_mount: str = EQUITY_MOUNT) -> RunOutput:  # fmt: skip
        return OUTPUT

    return run_trial(
        dbs.app, workspace_id=ws, strategy_id="s", algorithm=algorithm,
        snapshot_dir=snapshot_dir, parameters={}, seed=0, pipeline_version="test",
        work=tmp_path / uuid4().hex,
        clock=lambda: datetime(2026, 11, 27, tzinfo=UTC) + timedelta(seconds=next(ticks)),
        thresholds=load_thresholds(2), mode=mode, gates=gates, applies=applies,
        backtest=backtest,
    )  # fmt: skip


def _in(dbs: Databases, ws: str) -> Callable[[Callable[[Connection], object]], object]:
    def do(f: Callable[[Connection], object]) -> object:
        with dbs.app.begin() as conn:
            set_workspace(conn, ws)
            return f(conn)

    return do


def _chain(dbs: Databases, ws: str) -> list[LedgerRecord]:
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        return load_chain(conn, ws)


@pytest.fixture
def ws() -> str:
    return f"ws-{uuid4()}"


def test_every_gate_is_recorded_with_a_hashed_ledger_record(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    result = _run(dbs, ws, snapshot_dir, algorithm, tmp_path, _gates("250", "0.0100"))
    run_id = result.record.run_id

    assert [r.result for r in result.verdict.results] == [
        Outcome.PASS,
        Outcome.PASS,
        Outcome.REPORTED,
    ]
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        stored = load_gate_results(conn, ws, run_id)
    assert stored == result.verdict.results
    assert stored[1].value == Decimal("0.0100")  # exact, scale kept

    chain = _chain(dbs, ws)
    assert [r.kind for r in chain] == [EventKind.TRIAL_STARTED] + [EventKind.GATE_RESULT] * 3 + [
        EventKind.RUN_FINISHED
    ]
    assert verify_chain(chain).ok
    for record, gate in zip(chain[1:4], stored, strict=True):
        assert record.payload_hash == payload_hash(gate_payload(run_id, gate))
        assert (record.run_id, record.thresholds_version) == (run_id, "2-draft")
    # Written out by hand, so the test does not trust gate_payload to define itself.
    assert chain[2].payload_hash == payload_hash({
        "run_id": run_id, "gate": "02", "result": "pass",
        "statistic": "p_value_vs_random_entries", "value": "0.0100", "op": "<=",
        "mark": "0.05", "details": {"draws": 1000}, "thresholds_version": "2-draft",
        "after_rejection": False,
    })  # fmt: skip
    assert chain[-1].payload_hash == payload_hash({
        "run_id": run_id, "status": "completed", "result_hash": result.result_hash,
        "mode": "standard", "first_failed": None,
    })  # fmt: skip
    assert chain[0].thresholds_version == "2-draft"


def test_a_failed_standard_run_records_the_verdict_and_the_gates_not_run(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    result = _run(dbs, ws, snapshot_dir, algorithm, tmp_path, _gates("199", "0.01"))
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        stored = load_gate_results(conn, ws, result.record.run_id)
    assert [(r.gate, r.result) for r in stored] == [
        ("00", Outcome.FAIL),
        ("02", Outcome.NOT_RUN),
        ("08", Outcome.NOT_RUN),
    ]
    assert _chain(dbs, ws)[-1].payload_hash == payload_hash({
        "run_id": result.record.run_id, "status": "completed",
        "result_hash": result.result_hash, "mode": "standard", "first_failed": "00",
    })  # fmt: skip


def test_a_diagnostic_run_records_results_after_rejection(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    result = _run(dbs, ws, snapshot_dir, algorithm, tmp_path, _gates("199", "0.2"),
                  mode=Mode.DIAGNOSTIC)  # fmt: skip
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        stored = load_gate_results(conn, ws, result.record.run_id)
    assert [(r.result, r.after_rejection) for r in stored] == [
        (Outcome.FAIL, False),
        (Outcome.FAIL, True),
        (Outcome.REPORTED, True),
    ]
    assert result.verdict.first_failed == "00"
    assert result.record.mode is Mode.DIAGNOSTIC


def test_gates_that_cannot_be_built_make_the_run_an_error_with_no_gate_rows(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    def broken(inputs: GateInputs) -> list[Gate]:
        raise KeyError("no such column")

    with pytest.raises(KeyError):
        _run(dbs, ws, snapshot_dir, algorithm, tmp_path, broken)
    chain = _chain(dbs, ws)
    assert [r.kind for r in chain] == [EventKind.TRIAL_STARTED, EventKind.RUN_FINISHED]
    assert chain[1].payload_hash == payload_hash(
        {"run_id": chain[0].run_id, "status": "error", "error": "KeyError"}
    )
    assert _in(dbs, ws)(lambda c: c.execute(text("SELECT count(*) FROM gate_results"))
                        .scalar_one()) == 0  # fmt: skip


def test_gate_results_and_the_closing_record_commit_together(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    real = append_event

    def failing(conn: Connection, entry: LedgerEntry) -> LedgerRecord:
        if entry.kind is EventKind.RUN_FINISHED:
            raise RuntimeError("database went away")
        return real(conn, entry)

    monkeypatch.setattr(runs, "append_event", failing)
    with pytest.raises(RuntimeError):
        _run(dbs, ws, snapshot_dir, algorithm, tmp_path, _gates("250", "0.01"))
    # Nothing from the failed transaction remains; the trial itself still counts.
    assert [r.kind for r in _chain(dbs, ws)] == [EventKind.TRIAL_STARTED]
    assert _in(dbs, ws)(lambda c: c.execute(text("SELECT count(*) FROM gate_results"))
                        .scalar_one()) == 0  # fmt: skip
    assert _in(dbs, ws)(lambda c: c.execute(text("SELECT count(*) FROM trial_sharpes"))
                        .scalar_one()) == 0  # fmt: skip


@pytest.mark.parametrize("role", ["app", "owner"])
def test_gate_results_are_scoped_to_their_workspace(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path, role: str
) -> None:
    run_id = _run(dbs, ws, snapshot_dir, algorithm, tmp_path,
                  _gates("250", "0.01")).record.run_id  # fmt: skip
    engine = dbs.app if role == "app" else dbs.owner
    with engine.begin() as conn:
        set_workspace(conn, f"ws-{uuid4()}")
        assert load_gate_results(conn, ws, run_id) == []
    with engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM gate_results")).scalar_one() == 0


@pytest.mark.parametrize(
    "statement",
    ["UPDATE gate_results SET result = 'pass'", "DELETE FROM gate_results",
     "TRUNCATE gate_results"],
)  # fmt: skip
def test_app_role_cannot_change_gate_results(dbs: Databases, ws: str, statement: str) -> None:
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        with pytest.raises(DBAPIError, match="permission denied"):
            conn.execute(text(statement))


def test_a_gate_result_needs_its_run(dbs: Databases, ws: str) -> None:
    with pytest.raises(DBAPIError, match="foreign key"), dbs.app.begin() as conn:
        set_workspace(conn, ws)
        conn.execute(text(
            "INSERT INTO gate_results (workspace_id, run_id, gate, result, details,"
            " thresholds_version, after_rejection, created_at)"
            " VALUES (:w, 'no-such-run', '00', 'pass', '{}', '2', false, now())"
        ), {"w": ws})  # fmt: skip
