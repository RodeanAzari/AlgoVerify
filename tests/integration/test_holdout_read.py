"""Opening the holdout (CLAUDE.md rules 4 and 6; docs/03, "The holdout lock"; 0046).

Why each test matters: the holdout is worth something only while it is unseen, so it
is read once per strategy, the read is on the record before any data is used, and only
a strategy that cleared gates 00 to 08 under published marks may spend it. A renamed
strategy with the same code must not get a second read (owner, 8 Dec), and two reads
started at once must not both commit, so the database refuses a second read itself. A
refused read writes nothing.
"""

from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from engine.runner import EngineError
from pipeline.gates.publishing import publish_thresholds
from pipeline.gates.runner import Gate, Measurement, Mode
from pipeline.gates.thresholds import GateThreshold, Op, Thresholds, load_thresholds
from pipeline.holdout import HoldoutWindows
from pipeline.holdout_read import GATES_BEFORE_HOLDOUT, holdout_read_payload, open_holdout
from pipeline.ledger.canonical import payload_hash
from pipeline.ledger.chain import EventKind, LedgerEntry, LedgerRecord, verify_chain
from pipeline.ledger.store import append_event, load_chain, set_workspace
from pipeline.marketdata.synthetic_futures import build_futures_snapshot
from pipeline.runs import GateInputs, Market, TrialResult, run_trial
from pipeline.spec.schema import GateId
from tests.integration.conftest import Databases
from tests.integration.test_research import (
    DATA_END,
    DATA_START,
    HOLDOUT,
    HOLDOUT_START,
    LAST_DEV,
    _Backtest,
    _clock,
    _closes,
    _explore,
    _params,
    _rising,
)

T = datetime(2026, 12, 8, 12, tzinfo=UTC)
DRAFT = load_thresholds(2)
# Every gate reported: a trial clears 00 to 08 whenever its gates all run.
REPORTED = Thresholds(
    version=98, published=True, published_at=date(2026, 12, 8), note="test only",
    gates={g: GateThreshold(statistic=t.statistic, op=Op.REPORT) for g, t in DRAFT.gates.items()},
)  # fmt: skip


@pytest.fixture(scope="module")
def snapshot_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("fut") / "s"
    build_futures_snapshot(root, seed=1, start=DATA_START, end=DATA_END)
    return root


def _algorithm(tmp: Path, text_: str = "# stand-in A\n") -> Path:
    root = tmp / uuid4().hex
    root.mkdir()
    (root / "main.py").write_text(text_)
    return root


@pytest.fixture
def ws(dbs: Databases) -> str:
    w = f"ws-{uuid4()}"
    publish_thresholds(dbs.app, w, REPORTED, lambda: T)
    return w


def _gates(
    omit: Sequence[str] = (), error: Sequence[str] = ()
) -> Callable[[GateInputs], list[Gate]]:
    def measure(g: GateId) -> Callable[[], Measurement]:
        def m() -> Measurement:
            if g in error:
                raise RuntimeError("stand-in gate failed")
            return Measurement(REPORTED.gates[g].statistic, None)

        return m

    ids: list[GateId] = [g for g in REPORTED.gates if g not in omit]
    return lambda _inputs: [Gate(g, measure(g)) for g in ids]


def _trial(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp: Path, *,
    strategy_id: str = "nq", gates: Callable[[GateInputs], list[Gate]] | None = None,
    mode: Mode = Mode.STANDARD, thresholds: Thresholds = REPORTED,
    applies: Callable[[GateId], bool] = lambda _g: True, raises: BaseException | None = None,
) -> TrialResult:  # fmt: skip
    return run_trial(
        dbs.app, workspace_id=ws, strategy_id=strategy_id, algorithm=algorithm,
        snapshot_dir=snapshot_dir, parameters=_params(snapshot_dir), seed=0,
        pipeline_version="test", work=tmp / uuid4().hex, clock=_clock(),
        thresholds=thresholds, mode=mode, gates=gates or _gates(), applies=applies,
        backtest=_Backtest(_closes(snapshot_dir), _rising, raises), market=Market.FUTURES,
        holdout=HOLDOUT,
    )  # fmt: skip


def _open(dbs: Databases, ws: str, run_id: str, holdout: HoldoutWindows = HOLDOUT) -> object:
    return open_holdout(dbs.app, workspace_id=ws, run_id=run_id, holdout=holdout,
                        clock=lambda: T + timedelta(days=1))  # fmt: skip


def _chain(dbs: Databases, ws: str) -> list[LedgerRecord]:
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        return load_chain(conn, ws)


def _reads(dbs: Databases, ws: str) -> list[LedgerRecord]:
    return [r for r in _chain(dbs, ws) if r.kind is EventKind.HOLDOUT_READ]


def test_a_cleared_trial_reads_once_and_the_read_is_recorded_first(
    dbs: Databases, ws: str, snapshot_dir: Path, tmp_path: Path
) -> None:
    trial = _trial(dbs, ws, snapshot_dir, _algorithm(tmp_path), tmp_path)
    assert trial.verdict is not None
    assert [r.gate for r in trial.verdict.results] == list(GATES_BEFORE_HOLDOUT)
    read = open_holdout(dbs.app, workspace_id=ws, run_id=trial.record.run_id, holdout=HOLDOUT,
                        clock=lambda: T + timedelta(days=1))  # fmt: skip
    assert (read.root, read.start) == ("SYN_NQ", HOLDOUT_START)
    assert trial.record.data_until == LAST_DEV
    # Committed before open_holdout returns: a new transaction sees it.
    (record,) = _reads(dbs, ws)
    assert record == read.record
    assert (record.strategy_id, record.run_id, record.code_hash, record.thresholds_version) == (
        "nq",
        trial.record.run_id,
        trial.record.code_hash,
        "98",
    )
    assert record.payload_hash == payload_hash(
        holdout_read_payload(trial.record.run_id, "SYN_NQ", HOLDOUT_START, HOLDOUT.version)
    )
    assert verify_chain(_chain(dbs, ws)).ok


def test_a_strategy_reads_once_even_with_a_new_trial(
    dbs: Databases, ws: str, snapshot_dir: Path, tmp_path: Path
) -> None:
    first = _trial(dbs, ws, snapshot_dir, _algorithm(tmp_path), tmp_path)
    _open(dbs, ws, first.record.run_id)
    # New code, same strategy id: still refused.
    second = _trial(dbs, ws, snapshot_dir, _algorithm(tmp_path, "# stand-in B\n"), tmp_path)
    with pytest.raises(ValueError, match="already read the holdout"):
        _open(dbs, ws, second.record.run_id)
    assert len(_reads(dbs, ws)) == 1


def test_the_same_code_under_another_strategy_id_is_refused(
    dbs: Databases, ws: str, snapshot_dir: Path, tmp_path: Path
) -> None:
    code = _algorithm(tmp_path)
    _open(dbs, ws, _trial(dbs, ws, snapshot_dir, code, tmp_path).record.run_id)
    renamed = _trial(dbs, ws, snapshot_dir, code, tmp_path, strategy_id="nq-renamed")
    with pytest.raises(ValueError, match="already read the holdout"):
        _open(dbs, ws, renamed.record.run_id)
    other = _trial(dbs, ws, snapshot_dir, _algorithm(tmp_path, "# other\n"), tmp_path,
                   strategy_id="es")  # fmt: skip
    _open(dbs, ws, other.record.run_id)  # a different strategy with different code reads
    assert [r.strategy_id for r in _reads(dbs, ws)] == ["nq", "es"]


def _direct_read(dbs: Databases, ws: str, strategy_id: str, code_hash: str) -> None:
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        append_event(conn, LedgerEntry(
            workspace_id=ws, kind=EventKind.HOLDOUT_READ, created_at=T,
            payload_hash=payload_hash({"direct": 1}), strategy_id=strategy_id,
            run_id=str(uuid4()), code_hash=code_hash,
        ))  # fmt: skip


def test_the_database_refuses_a_second_read_whatever_the_code_does(dbs: Databases, ws: str) -> None:
    a, b = "a" * 64, "b" * 64
    _direct_read(dbs, ws, "s1", a)
    with pytest.raises(IntegrityError, match="ledger_holdout_read_once_per_strategy"):
        _direct_read(dbs, ws, "s1", b)
    with pytest.raises(IntegrityError, match="ledger_holdout_read_once_per_code"):
        _direct_read(dbs, ws, "s2", a)
    _direct_read(dbs, f"ws-{uuid4()}", "s1", a)  # another workspace is another ledger
    with pytest.raises(IntegrityError, match="ledger_holdout_read_names_its_trial"):
        with dbs.app.begin() as conn:
            set_workspace(conn, ws)
            append_event(conn, LedgerEntry(
                workspace_id=ws, kind=EventKind.HOLDOUT_READ, created_at=T,
                payload_hash=payload_hash({"direct": 2}), strategy_id="s3",
            ))  # fmt: skip
    assert len(_reads(dbs, ws)) == 1


def _refused(dbs: Databases, ws: str, run_id: str, match: str,
             holdout: HoldoutWindows = HOLDOUT) -> None:  # fmt: skip
    before = _chain(dbs, ws)
    with pytest.raises(ValueError, match=match):
        _open(dbs, ws, run_id, holdout)
    assert _chain(dbs, ws) == before


@pytest.mark.parametrize(
    ("case", "match"),
    [
        ("gate 01 missing", "01 missing"),
        ("gate 05 error", "05 error, 06 not_run"),
        ("gate 07 not applicable", "07 not_applicable"),
        ("diagnostic", "only a standard gated trial"),
        ("draft marks", "draft marks"),
        ("engine error", "did not complete"),
    ],
)
def test_a_trial_that_did_not_clear_00_to_08_cannot_read(
    dbs: Databases, ws: str, snapshot_dir: Path, tmp_path: Path, case: str, match: str
) -> None:
    algorithm = _algorithm(tmp_path)

    def trial(**kw: object) -> Callable[[], str]:
        return lambda: _trial(dbs, ws, snapshot_dir, algorithm, tmp_path, **kw).record.run_id  # type: ignore[arg-type]

    def crashed() -> str:
        with pytest.raises(EngineError):
            _trial(dbs, ws, snapshot_dir, algorithm, tmp_path,
                   raises=EngineError("LEAN exited with code 1"))  # fmt: skip
        with dbs.app.begin() as conn:
            set_workspace(conn, ws)
            return str(conn.execute(text("SELECT run_id FROM runs")).scalar_one())

    run_id = {
        "gate 01 missing": trial(gates=_gates(omit=["01"])),
        "gate 05 error": trial(gates=_gates(error=["05"])),
        "gate 07 not applicable": trial(applies=lambda g: g != "07"),
        "diagnostic": trial(mode=Mode.DIAGNOSTIC),
        "draft marks": trial(thresholds=DRAFT),
        "engine error": crashed,
    }[case]()
    _refused(dbs, ws, run_id, match)
    # The refusal spent nothing: a cleared trial of the same strategy still reads.
    _open(dbs, ws, _trial(dbs, ws, snapshot_dir, algorithm, tmp_path).record.run_id)


def test_a_research_run_cannot_read(
    dbs: Databases, ws: str, snapshot_dir: Path, tmp_path: Path
) -> None:
    run = _explore(dbs, ws, snapshot_dir, _algorithm(tmp_path), tmp_path,
                   _Backtest(_closes(snapshot_dir), _rising), _params(snapshot_dir))  # fmt: skip
    _refused(dbs, ws, run.record.run_id, "only a standard gated trial")


def test_the_trial_must_match_the_holdout_windows_and_workspace(
    dbs: Databases, ws: str, snapshot_dir: Path, tmp_path: Path
) -> None:
    trial = _trial(dbs, ws, snapshot_dir, _algorithm(tmp_path), tmp_path)
    run_id = trial.record.run_id
    no_root = HoldoutWindows(version=2, note="test", starts={"ES": HOLDOUT_START})
    _refused(dbs, ws, run_id, "no holdout window is set for root SYN_NQ", no_root)
    earlier = HoldoutWindows(version=2, note="test", starts={"SYN_NQ": LAST_DEV})
    _refused(dbs, ws, run_id, "did not end before the holdout", earlier)
    stranger = f"ws-{uuid4()}"
    publish_thresholds(dbs.app, stranger, REPORTED, lambda: T)
    _refused(dbs, stranger, run_id, "no such run")
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        assert conn.execute(text("SELECT count(*) FROM runs")).scalar_one() == 1
    _open(dbs, ws, run_id)


def test_the_boundary_is_exact(dbs: Databases, ws: str, snapshot_dir: Path, tmp_path: Path) -> None:
    trial = _trial(dbs, ws, snapshot_dir, _algorithm(tmp_path), tmp_path)
    day_after = HoldoutWindows(version=2, note="test",
                               starts={"SYN_NQ": LAST_DEV + timedelta(days=1)})  # fmt: skip
    _open(dbs, ws, trial.record.run_id, day_after)
