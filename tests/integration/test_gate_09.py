"""Gate 09 on the locked holdout (CLAUDE.md rules 1, 5 and 6; docs/03; decision 0047).

Why each test matters: gate 09 is the one look at data nothing else has touched, so the
read must be on the record before any holdout data is read, the run must cover the
holdout sessions only, and the result must be recorded as the trial's gate 09. Anything
that would make the read useless (wrong code, marks with no gate 09, no development
equity, data not from the holdout store, draft marks) must be refused before the read is
spent. Once it is spent, a failure is gate 09's error, never a pass, and the strategy
can't read again.
"""

import shutil
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pandas as pd
import pytest
from sqlalchemy import text

from engine.runner import EngineError, RunOutput
from pipeline.futures_trial import (
    opening_range_parameters,
    opening_range_spec,
    opening_range_window,
)
from pipeline.gate_09 import run_gate_09
from pipeline.gates.publishing import publish_thresholds
from pipeline.gates.runner import GateResult, Mode, Outcome
from pipeline.gates.thresholds import GateThreshold, Op, Thresholds
from pipeline.holdout import HoldoutWindows
from pipeline.holdout_store import HOLDOUT_DIR_ENV
from pipeline.ledger.chain import EventKind, LedgerRecord
from pipeline.ledger.store import load_chain, set_workspace
from pipeline.marketdata import micro
from pipeline.marketdata.futures import FuturesTables, read_futures_snapshot, write_futures_snapshot
from pipeline.marketdata.synthetic_futures import build_futures_snapshot
from pipeline.outputs import OutputStore, OutputStoreError
from pipeline.runs import Market, TrialResult, run_trial
from tests.integration.conftest import Databases, Storage, new_bucket
from tests.integration.test_holdout_read import DRAFT, REPORTED, _algorithm, _gates
from tests.integration.test_research import (
    CASH,
    DATA_END,
    DATA_START,
    END,
    HOLDOUT,
    HOLDOUT_START,
    START,
    _clock,
    _params,
)  # fmt: skip

T = datetime(2026, 12, 8, 12, tzinfo=UTC)
WITH_09 = Thresholds(
    version=97, published=True, published_at=date(2026, 12, 8), note="test only",
    gates={**REPORTED.gates, "09": GateThreshold(statistic="holdout_sharpe_percentile",
                                                  op=Op.GE, mark="0.05")},
)  # fmt: skip


def _dev(k: int) -> Decimal:
    return Decimal(CASH + 100 * k + (37 * k * k) % 500)


def _up(k: int) -> Decimal:
    return Decimal(CASH) * Decimal("1.01") ** k + (k % 2) * 300


def _down(k: int) -> Decimal:
    return Decimal(CASH - 3000 * k + (k % 2) * 500)


class _Backtest:
    """Stands in for LEAN: one equity sample a minute before the close of each session
    in the run's start..end window, from ``dev`` before the holdout and ``held`` in it."""

    def __init__(self, snapshot_dir: Path, held: Callable[[int], Decimal],
                 raises: BaseException | None = None) -> None:  # fmt: skip
        s = read_futures_snapshot(snapshot_dir).tables.sessions
        self.sessions = [
            (d.date(), c.to_pydatetime()) for d, c in zip(s["date"], s["close"], strict=True)
        ]
        self.held, self.raises = held, raises
        self.calls: list[tuple[Path, dict[str, str]]] = []
        self.chains: list[list[EventKind]] = []
        self.watch: tuple[Databases, str] | None = None

    def __call__(self, *, lean_data: Path, algorithm: Path, parameters: dict[str, str],
                 work: Path, data_mount: str = "") -> RunOutput:  # fmt: skip
        self.calls.append((lean_data, dict(parameters)))
        start, end = date.fromisoformat(parameters["start"]), date.fromisoformat(parameters["end"])
        holdout = start >= HOLDOUT_START
        if holdout and self.watch is not None:
            self.chains.append([r.kind for r in _chain(*self.watch)])
        if holdout and self.raises is not None:
            raise self.raises
        f = self.held if holdout else _dev
        window = [c for d, c in self.sessions if start <= d <= end]
        return RunOutput([], [(int((c - timedelta(minutes=1)).timestamp()), f(k))
                              for k, c in enumerate(window)], "")  # fmt: skip


def _chain(dbs: Databases, ws: str) -> list[LedgerRecord]:
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        return load_chain(conn, ws)


@pytest.fixture(scope="module")
def snapshot_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("fut") / "s"
    build_futures_snapshot(root, seed=1, start=DATA_START, end=DATA_END)
    return root


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, snapshot_dir: Path) -> Path:
    root = tmp_path / "store"
    shutil.copytree(snapshot_dir, root / "nq")
    monkeypatch.setenv(HOLDOUT_DIR_ENV, str(root))
    return root / "nq"


@pytest.fixture
def config(tmp_path: Path) -> Path:
    folder = tmp_path / "thresholds"
    folder.mkdir()
    for t in (WITH_09, REPORTED):
        (folder / f"{t.version}.json").write_text(t.model_dump_json())
    return folder


@pytest.fixture
def outputs(storage: Storage) -> OutputStore:
    return OutputStore(storage.client, new_bucket(storage.client, lock_mode=None))


@pytest.fixture
def ws(dbs: Databases) -> str:
    w = f"ws-{uuid4()}"
    for t in (WITH_09, REPORTED):
        publish_thresholds(dbs.app, w, t, lambda: T)
    return w


def _trial(dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp: Path,
           outputs: OutputStore | None,
           thresholds: Thresholds = WITH_09) -> TrialResult:  # fmt: skip
    return run_trial(
        dbs.app, workspace_id=ws, strategy_id="nq", algorithm=algorithm,
        snapshot_dir=snapshot_dir, parameters=_params(snapshot_dir), seed=3,
        pipeline_version="test", work=tmp / uuid4().hex, clock=_clock(),
        thresholds=thresholds, mode=Mode.STANDARD, gates=_gates(), applies=lambda _g: True,
        backtest=_Backtest(snapshot_dir, _dev), market=Market.FUTURES, holdout=HOLDOUT,
        outputs=outputs,
    )  # fmt: skip


def _window(tables: FuturesTables, first: date, last: date) -> dict[str, str]:
    return opening_range_window(tables, opening_range_spec(), start=first, end=last)


def _gate_09(dbs: Databases, ws: str, run_id: str, algorithm: Path, snapshot: Path,
             outputs: OutputStore, config: Path, tmp: Path, bt: _Backtest,
             window: Callable[[FuturesTables, date, date], dict[str, str]] = _window,
             ) -> GateResult:  # fmt: skip
    return run_gate_09(
        dbs.app, workspace_id=ws, run_id=run_id, algorithm=algorithm,
        holdout_snapshot=snapshot, holdout=HOLDOUT, outputs=outputs, work=tmp / uuid4().hex,
        clock=lambda: T + timedelta(days=1), backtest=bt, thresholds_directory=config,
        window=window,
    )  # fmt: skip


@pytest.mark.parametrize(("held", "outcome"), [(_up, Outcome.PASS), (_down, Outcome.FAIL)])
def test_gate_09_reads_after_recording_runs_the_holdout_and_records_its_result(
    dbs: Databases,
    ws: str,
    snapshot_dir: Path,
    store: Path,
    config: Path,
    outputs: OutputStore,
    tmp_path: Path,
    held: Callable[[int], Decimal],
    outcome: Outcome,
) -> None:
    algorithm = _algorithm(tmp_path)
    trial = _trial(dbs, ws, snapshot_dir, algorithm, tmp_path, outputs)
    bt = _Backtest(snapshot_dir, held)
    bt.watch = (dbs, ws)
    work = tmp_path / "gate09"
    result = run_gate_09(
        dbs.app, workspace_id=ws, run_id=trial.record.run_id, algorithm=algorithm,
        holdout_snapshot=store, holdout=HOLDOUT, outputs=outputs, work=work,
        clock=lambda: T + timedelta(days=1), backtest=bt, thresholds_directory=config,
        window=_window,
    )  # fmt: skip
    assert result.result is outcome
    assert result.details["above_range"] is (outcome is Outcome.PASS)
    # The read was on the record before the holdout run started.
    assert bt.chains and bt.chains[0][-1] is EventKind.HOLDOUT_READ
    ((lean_data, parameters),) = bt.calls
    holdout_sessions = [d for d, _ in bt.sessions if d >= HOLDOUT_START]
    assert parameters["start"] == holdout_sessions[0].isoformat() == HOLDOUT_START.isoformat()
    assert parameters["end"] == holdout_sessions[-1].isoformat()
    # The window's parameters are rederived for the holdout; every other one is the trial's.
    expected = _window(read_futures_snapshot(snapshot_dir).tables, holdout_sessions[0],
                       holdout_sessions[-1])  # fmt: skip
    assert parameters == {**trial.record.parameters, **expected}
    assert parameters["contracts"] != trial.record.parameters["contracts"]
    assert result.details["holdout_returns"] == len(holdout_sessions) - 1
    assert not lean_data.exists()  # the LEAN copy of the holdout is gone
    kinds = [r.kind for r in _chain(dbs, ws)]
    assert kinds[-2:] == [EventKind.HOLDOUT_READ, EventKind.GATE_RESULT]
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        row = conn.execute(text("SELECT result, thresholds_version FROM gate_results"
                                " WHERE run_id = :r AND gate = '09'"),
                           {"r": trial.record.run_id}).one()  # fmt: skip
    assert (row.result, row.thresholds_version) == (outcome.value, "97")


def test_a_failure_after_the_read_is_an_error_and_the_read_is_spent(
    dbs: Databases,
    ws: str,
    snapshot_dir: Path,
    store: Path,
    config: Path,
    outputs: OutputStore,
    tmp_path: Path,
) -> None:
    algorithm = _algorithm(tmp_path)
    run_id = _trial(dbs, ws, snapshot_dir, algorithm, tmp_path, outputs).record.run_id
    bt = _Backtest(snapshot_dir, _up, raises=EngineError("LEAN exited with code 1"))
    result = _gate_09(dbs, ws, run_id, algorithm, store, outputs, config, tmp_path, bt)
    assert result.result is Outcome.ERROR
    assert result.details == {"error": "EngineError"}
    with pytest.raises(ValueError, match="already read the holdout"):
        _gate_09(dbs, ws, run_id, algorithm, store, outputs, config, tmp_path,
                 _Backtest(snapshot_dir, _up))  # fmt: skip
    assert [r.kind for r in _chain(dbs, ws)][-2:] == [EventKind.HOLDOUT_READ, EventKind.GATE_RESULT]


@pytest.mark.parametrize(
    ("case", "error", "match"),
    [
        ("other code", ValueError, "not the trial's code"),
        ("not from the store", PermissionError, "only from the holdout store"),
        ("no gate 09 mark", ValueError, "no mark for gate 09"),
        ("no kept results", OutputStoreError, "result not stored"),
        ("draft marks", ValueError, "draft marks"),
        ("marks changed after publishing", ValueError, "changed after it was published"),
    ],
)
def test_what_would_waste_the_read_is_refused_before_it(
    dbs: Databases,
    ws: str,
    snapshot_dir: Path,
    store: Path,
    config: Path,
    outputs: OutputStore,
    tmp_path: Path,
    case: str,
    error: type[Exception],
    match: str,
) -> None:
    algorithm = _algorithm(tmp_path)
    keep = None if case == "no kept results" else outputs
    marks = {"no gate 09 mark": REPORTED, "draft marks": DRAFT}.get(case, WITH_09)
    run_id = _trial(dbs, ws, snapshot_dir, algorithm, tmp_path, keep, marks).record.run_id
    code = _algorithm(tmp_path, "# other\n") if case == "other code" else algorithm
    snapshot = snapshot_dir if case == "not from the store" else store
    if case == "marks changed after publishing":
        changed = WITH_09.model_copy(
            update={
                "gates": {
                    **WITH_09.gates,
                    "09": GateThreshold(
                        statistic="holdout_sharpe_percentile", op=Op.GE, mark="0.01"
                    ),
                }
            }
        )
        (config / "97.json").write_text(changed.model_dump_json())
    bt = _Backtest(snapshot_dir, _up)
    before = _chain(dbs, ws)
    with pytest.raises(error, match=match):
        _gate_09(dbs, ws, run_id, code, snapshot, outputs, config, tmp_path, bt)
    assert _chain(dbs, ws) == before
    assert bt.calls == []


@pytest.mark.parametrize(
    "window",
    [
        lambda t, a, b: {**_window(t, a, b), "range_minutes_new": "5"},  # adds a parameter
        lambda t, a, b: {"contracts": _window(t, a, b)["contracts"]},  # no start or end
        lambda t, a, b: {**_window(t, a, b), "start": "2024-01-02"},  # not the holdout
    ],
)
def test_a_window_that_changes_more_than_the_window_is_an_error(
    dbs: Databases,
    ws: str,
    snapshot_dir: Path,
    store: Path,
    config: Path,
    outputs: OutputStore,
    tmp_path: Path,
    window: Callable[[FuturesTables, date, date], dict[str, str]],
) -> None:
    algorithm = _algorithm(tmp_path)
    run_id = _trial(dbs, ws, snapshot_dir, algorithm, tmp_path, outputs).record.run_id
    bt = _Backtest(snapshot_dir, _up)
    result = _gate_09(dbs, ws, run_id, algorithm, store, outputs, config, tmp_path, bt, window)
    assert (result.result, result.details) == (Outcome.ERROR, {"error": "ValueError"})
    assert bt.calls == []


# A micro has no holdout copy: its prices are the full-size contract's (0070, 0074), so
# gate 09 derives it from the full-size copy by the rule its development snapshot used.
# The synthetic data is relabelled NQ so the real MNQ rule is the one exercised.
MICRO_HOLDOUT = HoldoutWindows(version=1, note="test", starts={"NQ": HOLDOUT_START,
                                                               "MNQ": HOLDOUT_START})  # fmt: skip


@pytest.fixture
def as_nq(tmp_path: Path, snapshot_dir: Path) -> tuple[Path, Path]:
    """NQ's snapshot (the synthetic data relabelled) and MNQ's, built from it by the micro
    builder as the owner's MNQ snapshot is built from NQ's."""
    snap = read_futures_snapshot(snapshot_dir)

    def relabel(df: pd.DataFrame) -> pd.DataFrame:
        out = df.copy()
        out["root"] = out["root"].replace({"SYN_NQ": "NQ"})
        return out

    t = snap.tables
    tables = replace(t, roots=relabel(t.roots), contracts=relabel(t.contracts),
                     bars=relabel(t.bars))  # fmt: skip
    nq, mnq = tmp_path / "nq", tmp_path / "mnq"
    write_futures_snapshot(nq, tables, as_of=DATA_END, source={"kind": "test"})
    micro.build(nq, mnq, "MNQ", MICRO_HOLDOUT)
    return nq, mnq


def _mnq_trial(dbs: Databases, ws: str, mnq: Path, algorithm: Path, tmp: Path,
               outputs: OutputStore) -> TrialResult:  # fmt: skip
    spec = opening_range_spec("MNQ")
    params = opening_range_parameters(read_futures_snapshot(mnq).tables, spec, start=START,
                                      end=END, cash=CASH, margin=(4_690, 3_417),
                                      lean_future="MNQ")  # fmt: skip
    return run_trial(
        dbs.app, workspace_id=ws, strategy_id="mnq", algorithm=algorithm, snapshot_dir=mnq,
        parameters=params, seed=3, pipeline_version="test", work=tmp / uuid4().hex,
        clock=_clock(), thresholds=WITH_09, mode=Mode.STANDARD, gates=_gates(),
        applies=lambda _g: True, backtest=_Backtest(mnq, _dev), market=Market.FUTURES,
        holdout=MICRO_HOLDOUT, outputs=outputs,
    )  # fmt: skip


def _mnq_window(tables: FuturesTables, first: date, last: date) -> dict[str, str]:
    return opening_range_window(tables, opening_range_spec("MNQ"), start=first, end=last)


class _Watching(_Backtest):
    """Also lists the LEAN data folders written for each run, while they exist."""

    def __init__(self, snapshot_dir: Path, held: Callable[[int], Decimal]) -> None:
        super().__init__(snapshot_dir, held)
        self.folders: list[set[str]] = []

    def __call__(self, *, lean_data: Path, algorithm: Path, parameters: dict[str, str],
                 work: Path, data_mount: str = "") -> RunOutput:  # fmt: skip
        self.folders.append({p.name for p in lean_data.rglob("*") if p.is_dir()})
        return super().__call__(
            lean_data=lean_data, algorithm=algorithm, parameters=parameters, work=work,
            data_mount=data_mount,
        )  # fmt: skip


def test_gate_09_runs_a_micro_on_its_full_size_holdout_copy(
    dbs: Databases, ws: str, as_nq: tuple[Path, Path], config: Path, outputs: OutputStore,
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    nq, mnq = as_nq
    store = tmp_path / "store"
    shutil.copytree(nq, store / "nq")
    monkeypatch.setenv(HOLDOUT_DIR_ENV, str(store))
    algorithm = _algorithm(tmp_path)
    trial = _mnq_trial(dbs, ws, mnq, algorithm, tmp_path, outputs)
    bt = _Watching(mnq, _up)
    result = run_gate_09(
        dbs.app, workspace_id=ws, run_id=trial.record.run_id, algorithm=algorithm,
        holdout_snapshot=store / "nq", holdout=MICRO_HOLDOUT, outputs=outputs,
        work=tmp_path / "g09", clock=lambda: T + timedelta(days=1), backtest=bt,
        thresholds_directory=config, window=_mnq_window,
    )  # fmt: skip
    assert result.result is Outcome.PASS, result.details
    ((_, parameters),) = bt.calls
    assert parameters["root"] == parameters["lean_future"] == "MNQ"
    assert parameters["start"] == HOLDOUT_START.isoformat()
    # LEAN was given MNQ's data, not NQ's.
    assert "mnq" in bt.folders[0] and "nq" not in bt.folders[0]
    # The contracts held are the ones the derived MNQ tables give for the holdout.
    tables = read_futures_snapshot(mnq).tables
    holdout_days = [d for d, _ in bt.sessions if d >= HOLDOUT_START]
    assert (
        parameters["contracts"]
        == _mnq_window(tables, holdout_days[0], holdout_days[-1])["contracts"]
    )


def test_a_micro_whose_holdout_starts_apart_from_its_full_size_is_refused_before_the_read(
    dbs: Databases, ws: str, as_nq: tuple[Path, Path], config: Path, outputs: OutputStore,
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    nq, mnq = as_nq
    store = tmp_path / "store"
    shutil.copytree(nq, store / "nq")
    monkeypatch.setenv(HOLDOUT_DIR_ENV, str(store))
    algorithm = _algorithm(tmp_path)
    run_id = _mnq_trial(dbs, ws, mnq, algorithm, tmp_path, outputs).record.run_id
    apart = HoldoutWindows(version=2, note="test", starts={"NQ": HOLDOUT_START,
                           "MNQ": HOLDOUT_START + timedelta(days=7)})  # fmt: skip
    bt = _Watching(mnq, _up)
    before = _chain(dbs, ws)
    with pytest.raises(ValueError, match="same day as NQ's"):
        run_gate_09(
            dbs.app, workspace_id=ws, run_id=run_id, algorithm=algorithm,
            holdout_snapshot=store / "nq", holdout=apart, outputs=outputs,
            work=tmp_path / "g09", clock=lambda: T + timedelta(days=1), backtest=bt,
            thresholds_directory=config, window=_mnq_window,
        )  # fmt: skip
    assert _chain(dbs, ws) == before
    assert bt.calls == []
