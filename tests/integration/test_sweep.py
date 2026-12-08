"""The counted optimiser pays for its own search (docs/12, "Counted optimiser"; CLAUDE.md
rules 1, 6 and 15; decision 0037).

Why each test matters:
- "Nothing is uncounted": the sweep and every cell are recorded before any cell runs, so
  a sweep counts in full from the moment it starts, even if cells fail or it is stopped.
- Every cell is a new trial (owner, 3 Dec), even one that repeats an earlier setting.
- The cost (trials added, gate 06's bar before and after) is shown before anything is
  recorded, and a plan made stale by another trial is refused, so what was shown is what
  was paid.
- The whole surface is reported and the best cell is never the suggestion.
- Cells' Sharpes feed gate 06's N and V like any trial's.
- Research never sees the holdout, cells included.

The engine is replaced by a stand-in whose equity rises with a per-setting drift; the
LEAN-marked test runs the real engine.
"""

import gc
import weakref
from collections.abc import Callable
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import numpy as np
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

import pipeline.runs
from engine.runner import EngineError, RunOutput
from pipeline.futures_trial import ALGORITHM, opening_range_spec
from pipeline.gates.runner import Gate, Measurement, Mode
from pipeline.gates.significance import sharpe_variance
from pipeline.gates.thresholds import Thresholds
from pipeline.ledger.canonical import payload_hash
from pipeline.ledger.chain import EventKind, verify_chain
from pipeline.ledger.store import set_workspace
from pipeline.marketdata.synthetic_futures import build_futures_snapshot
from pipeline.runs import GateInputs, Market, load_run, run_trial, trial_sharpe
from pipeline.spec.schema import Spec
from pipeline.stats.deflated_sharpe import expected_max_sharpe, required_sharpe
from pipeline.sweep import (
    SweepPlan,
    SweepResult,
    choose_setting,
    plan_sweep,
    run_planned_sweep,
)
from tests.integration.conftest import Databases
from tests.integration.test_research import (
    CASH,
    DATA_END,
    DATA_START,
    END,
    HOLDOUT,
    LAST_DEV,
    THRESHOLDS,
    _Backtest,
    _chain,
    _clock,
    _closes,
    _explore,
    _next,
    _params,
    _rising,
)
from tests.integration.test_threshold_publishing import PUBLISHED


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


@pytest.fixture
def ws() -> str:
    return f"ws-{uuid4()}"


# range_minutes over [10, 60] in five values: 10, 22.5 -> 23, 35, 47.5 -> 48, 60.
VALUES = ["10", "23", "35", "48", "60"]
# Sharpe rises with drift: the best cell is 35 and the stablest off it is 48.
DRIFT = {"10": -20, "23": 30, "35": 60, "48": 50, "60": 40}


class _SweepBacktest:
    """Stands in for LEAN: equity at each window session's close is the cash plus the
    setting's drift per session plus a fixed wobble, so Sharpe rises with the drift."""

    def __init__(self, closes: list[datetime],
                 raises: dict[str, BaseException] | None = None) -> None:  # fmt: skip
        self.closes, self.raises = closes, raises or {}
        self.lean_data: list[Path] = []
        self.before: list[list[EventKind]] = []
        self.watch: tuple[Databases, str] | None = None

    def __call__(self, *, lean_data: Path, algorithm: Path, parameters: dict[str, str],
                 work: Path, data_mount: str = "") -> RunOutput:  # fmt: skip
        self.lean_data.append(lean_data)
        if self.watch is not None:
            self.before.append([r.kind for r in _chain(*self.watch)])
        value = parameters["range_minutes"]
        if value in self.raises:
            raise self.raises[value]
        drift = DRIFT[value] + int(parameters.get("stop_ticks", "0"))
        samples = [(int((c - timedelta(minutes=1)).timestamp()),
                    Decimal(CASH + drift * k + (37 * k * k) % 500))
                   for k, c in enumerate(self.closes)]  # fmt: skip
        return RunOutput([], samples, "")


def _plan(dbs: Databases, ws: str, snapshot_dir: Path, values: dict[str, int] | None = None,
          spec: Spec | None = None, end: date = END, **changes: str) -> SweepPlan:  # fmt: skip
    return plan_sweep(
        dbs.app, workspace_id=ws, strategy_id="nq", spec=spec or opening_range_spec(),
        base_parameters=_params(snapshot_dir, end, **changes),
        values={"range_minutes": 5} if values is None else values, snapshot_dir=snapshot_dir,
        thresholds=THRESHOLDS,
    )  # fmt: skip


def _sweep(dbs: Databases, plan: SweepPlan, snapshot_dir: Path, algorithm: Path, work: Path,
           backtest: Callable[..., RunOutput],
           thresholds: Thresholds = THRESHOLDS) -> SweepResult:  # fmt: skip
    return run_planned_sweep(
        dbs.app, plan, algorithm=algorithm, snapshot_dir=snapshot_dir, seed=0,
        pipeline_version="test", work=work / uuid4().hex, clock=_clock(),
        thresholds=thresholds, holdout=HOLDOUT, backtest=backtest,
    )  # fmt: skip


def _two_parameter_spec() -> Spec:
    body = opening_range_spec().model_dump(mode="json")
    body["parameters"] = {"range_minutes": {"value": 30, "range": [10, 60]},
                          "stop_ticks": {"value": 8, "range": [4, 16]}}  # fmt: skip
    return Spec.model_validate(body)


def test_the_plan_shows_the_cost_before_anything_is_recorded(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    _explore(dbs, ws, snapshot_dir, algorithm, tmp_path, _Backtest(_closes(snapshot_dir), _rising),
             _params(snapshot_dir))  # fmt: skip
    before = _chain(dbs, ws)
    plan = _plan(dbs, ws, snapshot_dir)

    assert _chain(dbs, ws) == before
    assert plan.axes == {"range_minutes": VALUES}
    assert [c["range_minutes"] for c in plan.cells] == VALUES
    assert all(c == {**_params(snapshot_dir), "range_minutes": c["range_minutes"]}
               for c in plan.cells)  # fmt: skip
    t = len(_closes(snapshot_dir)) - 1
    assert (plan.trials_before, plan.n_returns) == (1, t)
    # One Sharpe so far: V is the floor 1/T. Normal returns: skewness 0, kurtosis 3.
    for bar, n in ((plan.bar_before, 2), (plan.bar_after, 7)):
        assert (bar.n_trials, bar.sharpe_variance, bar.mark) == (n, 1 / t, Decimal("0.95"))
        assert bar.expected_max_sharpe == expected_max_sharpe(n, 1 / t)
        assert bar.sharpe == required_sharpe(bar.expected_max_sharpe, t, 0.0, 3.0, 0.95)
    assert plan.bar_before.sharpe is not None and plan.bar_after.sharpe is not None
    assert plan.bar_after.sharpe > plan.bar_before.sharpe
    shown = plan.shown()
    assert shown["trials_added"] == 5
    assert shown["bar_after"] == {"n_trials": 7, "sharpe_variance": repr(1 / t),
                                  "sharpe": repr(plan.bar_after.sharpe)}  # fmt: skip


@pytest.mark.parametrize(
    ("values", "message"),
    [({}, "at least one parameter"), ({"stop_ticks": 3}, "not a parameter the spec"),
     ({"range_minutes": 1}, "at least two values")],
)  # fmt: skip
def test_a_bad_plan_is_refused(
    dbs: Databases, ws: str, snapshot_dir: Path, values: dict[str, int], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        _plan(dbs, ws, snapshot_dir, values)


def test_a_swept_parameter_must_be_a_run_parameter(
    dbs: Databases, ws: str, snapshot_dir: Path
) -> None:
    with pytest.raises(ValueError, match="not a parameter of the run"):
        _plan(dbs, ws, snapshot_dir, {"stop_ticks": 3}, spec=_two_parameter_spec())


def test_the_sweep_and_every_cell_are_recorded_before_any_cell_runs(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    plan = _plan(dbs, ws, snapshot_dir)
    bt = _SweepBacktest(_closes(snapshot_dir))
    bt.watch = (dbs, ws)
    result = _sweep(dbs, plan, snapshot_dir, algorithm, tmp_path, bt)

    opened = [EventKind.SWEEP_STARTED] + [EventKind.EXPLORATION_RUN] * 5
    assert bt.before[0] == opened
    chain = _chain(dbs, ws)
    assert [r.kind for r in chain] == opened + [EventKind.RUN_FINISHED] * 5
    assert verify_chain(chain).ok
    assert len(set(bt.lean_data)) == 1  # the data is cut and written once per sweep
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        stored = [load_run(conn, ws, r.record.run_id) for r in result.runs]
        sweep = conn.execute(text("SELECT * FROM sweeps WHERE sweep_id = :s"),
                             {"s": result.sweep_id}).mappings().one()  # fmt: skip
    for i, run in enumerate(stored):
        assert (run.trial_number, run.sweep_id, run.sweep_cell) == (i + 1, result.sweep_id, i)
        assert (run.mode, run.rerun_of, run.data_until) == (Mode.RESEARCH, None, LAST_DEV)
        assert run.parameters == plan.cells[i]
    assert (sweep["n_cells"], sweep["trials_before"]) == (5, 0)
    assert (sweep["axes"], sweep["shown"]) == (plan.axes, plan.shown())
    # The opening record commits to the declaration and to what was shown before it ran.
    assert chain[0].trial_number is None and chain[0].strategy_id == "nq"
    assert chain[0].payload_hash == payload_hash({
        "sweep_id": result.sweep_id, "n_cells": 5,
        "axes_hash": payload_hash({k: list(v) for k, v in plan.axes.items()}),
        "cells_hash": payload_hash([dict(c) for c in plan.cells]), "trials_before": 0,
        "shown": plan.shown(),
        "data_until": "2024-03-08",
    })  # fmt: skip
    assert chain[1].payload_hash != chain[2].payload_hash  # each cell commits to its cell
    assert _next(dbs, ws) == 6


def test_the_whole_surface_is_reported_and_the_best_cell_is_not_suggested(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    plan = _plan(dbs, ws, snapshot_dir)
    result = _sweep(dbs, plan, snapshot_dir, algorithm, tmp_path,
                    _SweepBacktest(_closes(snapshot_dir)))  # fmt: skip
    s = result.surface
    sharpes = [trial_sharpe(r.result.output)[0] for r in result.runs if r.result is not None]
    assert len(sharpes) == 5 and None not in sharpes
    defined = [v for v in sharpes if v is not None]
    # Sharpe follows the drift: 10 < 23 < 60 < 48 < 35.
    assert defined[0] < defined[1] < defined[4] < defined[3] < defined[2]

    assert (s.names, s.shape, s.completed) == (("range_minutes",), (5,), 5)
    assert [c.sharpe for c in s.cells] == sharpes
    assert s.best == (2,)  # 35 minutes
    assert s.suggested == 3  # 48 minutes: the higher neighbour mean off the best
    assert s.spread == pytest.approx(float(np.std(defined, ddof=1)))
    n = len(_closes(snapshot_dir)) - 1
    assert s.cells[0].net_pnl == Decimal(-20 * n + (37 * n * n) % 500)
    assert s.profitable == 4
    # Gate 06's bar after the sweep uses the cells' spread.
    assert result.bar_now.n_trials == 6
    assert result.bar_now.sharpe_variance == sharpe_variance(defined, n)


class _FlatAt10(_SweepBacktest):
    """The 10-minute cell never trades: equity stays at the cash."""

    def __call__(self, *, lean_data: Path, algorithm: Path, parameters: dict[str, str],
                 work: Path, data_mount: str = "") -> RunOutput:  # fmt: skip
        out = super().__call__(lean_data=lean_data, algorithm=algorithm,
                               parameters=parameters, work=work)  # fmt: skip
        if parameters["range_minutes"] != "10":
            return out
        return RunOutput([], [(t, Decimal(CASH)) for t, _ in out.equity], "")


def test_a_cell_that_breaks_even_is_not_profitable_and_has_no_sharpe(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    result = _sweep(dbs, _plan(dbs, ws, snapshot_dir), snapshot_dir, algorithm, tmp_path,
                    _FlatAt10(_closes(snapshot_dir)))  # fmt: skip
    s = result.surface
    assert (s.cells[0].net_pnl, s.cells[0].sharpe) == (Decimal(0), None)
    assert s.profitable == 4  # 23, 35, 48 and 60; break-even is not profit
    assert s.completed == 5
    assert [c.neighbour_mean is None for c in s.cells] == [True, True, False, False, False]
    assert s.suggested == 3


def test_two_parameters_make_a_grid_with_the_last_axis_fastest(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    plan = _plan(dbs, ws, snapshot_dir, {"range_minutes": 3, "stop_ticks": 2},
                 spec=_two_parameter_spec(), stop_ticks="8")  # fmt: skip
    assert plan.axes == {"range_minutes": ["10", "35", "60"], "stop_ticks": ["4", "16"]}
    assert [(c["range_minutes"], c["stop_ticks"]) for c in plan.cells] == [
        ("10", "4"),
        ("10", "16"),
        ("35", "4"),
        ("35", "16"),
        ("60", "4"),
        ("60", "16"),
    ]
    result = _sweep(dbs, plan, snapshot_dir, algorithm, tmp_path,
                    _SweepBacktest(_closes(snapshot_dir)))  # fmt: skip
    assert result.surface.shape == (3, 2)
    assert [c.index for c in result.surface.cells][:3] == [(0, 0), (0, 1), (1, 0)]
    assert result.surface.best == (3,)  # 35 minutes, 16 ticks: drift 76
    assert _next(dbs, ws) == 7


def test_a_plan_made_stale_by_another_trial_is_refused(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    plan = _plan(dbs, ws, snapshot_dir)
    _explore(dbs, ws, snapshot_dir, algorithm, tmp_path, _Backtest(_closes(snapshot_dir), _rising),
             _params(snapshot_dir))  # fmt: skip
    before = _chain(dbs, ws)
    bt = _SweepBacktest(_closes(snapshot_dir))
    with pytest.raises(ValueError, match="plan again"):
        _sweep(dbs, plan, snapshot_dir, algorithm, tmp_path, bt)
    assert _chain(dbs, ws) == before
    assert bt.lean_data == []


def test_a_sweep_reaching_the_holdout_is_refused_before_recording(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    plan = _plan(dbs, ws, snapshot_dir, end=DATA_END)
    bt = _SweepBacktest(_closes(snapshot_dir))
    with pytest.raises(ValueError, match="holdout"):
        _sweep(dbs, plan, snapshot_dir, algorithm, tmp_path, bt)
    assert _chain(dbs, ws) == []
    assert bt.lean_data == []


def test_a_sweep_on_unpublished_marks_is_refused_before_recording(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    plan = _plan(dbs, ws, snapshot_dir)
    bt = _SweepBacktest(_closes(snapshot_dir))
    with pytest.raises(ValueError, match="no threshold_change"):
        _sweep(dbs, plan, snapshot_dir, algorithm, tmp_path, bt, thresholds=PUBLISHED)
    assert _chain(dbs, ws) == []
    assert bt.lean_data == []


def test_a_failing_cell_is_recorded_and_the_sweep_goes_on(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    plan = _plan(dbs, ws, snapshot_dir)
    bt = _SweepBacktest(_closes(snapshot_dir), {"35": EngineError("LEAN exited with code 1")})
    result = _sweep(dbs, plan, snapshot_dir, algorithm, tmp_path, bt)

    assert [r.error for r in result.runs] == [None, None, "EngineError: LEAN exited with code 1",
                                              None, None]  # fmt: skip
    chain = _chain(dbs, ws)
    failed = result.runs[2].record.run_id
    closing = [r for r in chain if r.kind == EventKind.RUN_FINISHED and r.run_id == failed]
    assert closing[0].payload_hash == payload_hash({
        "status": "error", "error": "EngineError: LEAN exited with code 1", "run_id": failed,
    })  # fmt: skip
    s = result.surface
    assert (s.completed, s.cells[2].sharpe) == (4, None)
    assert [c.neighbour_mean is None for c in s.cells] == [False, True, True, True, False]
    assert s.best == (3,)  # 48 is now the best that ran
    assert s.suggested == 4  # no interior cell has a mean; 60 beats 10
    assert _next(dbs, ws) == 6  # the failed cell still counts
    with pytest.raises(ValueError, match="did not complete"):
        choose_setting(dbs.app, result, 2, _clock())


@pytest.mark.parametrize("raised", [KeyboardInterrupt(), SystemExit(1)])
def test_an_interrupted_sweep_cancels_the_rest_and_still_counts_every_cell(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path,
    raised: BaseException,
) -> None:  # fmt: skip
    plan = _plan(dbs, ws, snapshot_dir)
    with pytest.raises(type(raised)):
        _sweep(dbs, plan, snapshot_dir, algorithm, tmp_path,
               _SweepBacktest(_closes(snapshot_dir), {"35": raised}))  # fmt: skip
    kinds = [r.kind for r in _chain(dbs, ws)]
    assert kinds[6:] == [EventKind.RUN_FINISHED] * 2 + [EventKind.RUN_CANCELLED] * 3
    assert _next(dbs, ws) == 6


@pytest.mark.parametrize(
    ("raised", "kind"),
    [(OSError("disk full"), EventKind.RUN_FINISHED),
     (KeyboardInterrupt(), EventKind.RUN_CANCELLED)],
)  # fmt: skip
def test_a_failure_writing_the_data_closes_every_cell(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch, raised: BaseException, kind: EventKind,
) -> None:  # fmt: skip
    plan = _plan(dbs, ws, snapshot_dir)

    def fail(*_args: object, **_kwargs: object) -> Path:
        raise raised

    monkeypatch.setattr("pipeline.runs.write_lean_futures", fail)
    bt = _SweepBacktest(_closes(snapshot_dir))
    with pytest.raises(type(raised)):
        _sweep(dbs, plan, snapshot_dir, algorithm, tmp_path, bt)
    chain = _chain(dbs, ws)
    assert [r.kind for r in chain[6:]] == [kind] * 5
    if kind is EventKind.RUN_FINISHED:  # the type only, never the message
        assert chain[6].payload_hash == payload_hash(
            {"status": "error", "error": "OSError", "run_id": chain[1].run_id}
        )
    assert bt.lean_data == []
    assert _next(dbs, ws) == 6


def test_every_cell_is_a_new_trial_even_of_a_setting_already_tried(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    closes, params = _closes(snapshot_dir), _params(snapshot_dir, range_minutes="35")
    earlier = _explore(dbs, ws, snapshot_dir, algorithm, tmp_path, _Backtest(closes, _rising),
                       params)  # fmt: skip
    first = _sweep(dbs, _plan(dbs, ws, snapshot_dir), snapshot_dir, algorithm, tmp_path,
                   _SweepBacktest(closes))  # fmt: skip
    second = _sweep(dbs, _plan(dbs, ws, snapshot_dir), snapshot_dir, algorithm, tmp_path,
                    _SweepBacktest(closes))  # fmt: skip
    assert [r.record.trial_number for r in first.runs] == [2, 3, 4, 5, 6]
    assert [r.record.trial_number for r in second.runs] == [7, 8, 9, 10, 11]
    assert all(r.record.rerun_of is None for r in [*first.runs, *second.runs])
    # A later research run of a swept setting is a rerun of its earliest run.
    again = _explore(dbs, ws, snapshot_dir, algorithm, tmp_path, _Backtest(closes, _rising),
                     params)  # fmt: skip
    assert (again.record.trial_number, again.record.rerun_of) == (1, earlier.record.run_id)
    swept = _explore(dbs, ws, snapshot_dir, algorithm, tmp_path, _Backtest(closes, _rising),
                     _params(snapshot_dir, range_minutes="23"))  # fmt: skip
    assert (swept.record.trial_number, swept.record.rerun_of) == (3, first.runs[1].record.run_id)
    assert _next(dbs, ws) == 12


def test_cells_feed_gate_06_like_any_trial(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    closes = _closes(snapshot_dir)
    result = _sweep(dbs, _plan(dbs, ws, snapshot_dir), snapshot_dir, algorithm, tmp_path,
                    _SweepBacktest(closes))  # fmt: skip
    chosen = choose_setting(dbs.app, result, result.surface.suggested or 0, _clock())
    seen: list[GateInputs] = []

    def gates(inputs: GateInputs) -> list[Gate]:
        seen.append(inputs)
        return [Gate("06", lambda: Measurement("deflated_sharpe", Decimal(1)))]

    gated = run_trial(
        dbs.app, workspace_id=ws, strategy_id="nq", algorithm=algorithm,
        snapshot_dir=snapshot_dir, parameters=chosen, seed=0, pipeline_version="test",
        work=tmp_path / uuid4().hex, clock=_clock(), thresholds=THRESHOLDS,
        mode=Mode.STANDARD, gates=gates, applies=lambda _g: True,
        backtest=_SweepBacktest(closes), market=Market.FUTURES,
        holdout=HOLDOUT,
    )  # fmt: skip
    assert gated.record.trial_number == 6  # the chosen setting is a new trial
    cells = [c.sharpe for c in result.surface.cells]
    assert seen[0].history.n_trials == 6
    assert seen[0].history.sharpes == (*cells, trial_sharpe(gated.output)[0])


def test_the_owners_pick_is_recorded(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    plan = _plan(dbs, ws, snapshot_dir)
    result = _sweep(dbs, plan, snapshot_dir, algorithm, tmp_path,
                    _SweepBacktest(_closes(snapshot_dir)))  # fmt: skip
    before = len(_chain(dbs, ws))
    for bad in (-1, 5):
        with pytest.raises(ValueError, match="no such cell"):
            choose_setting(dbs.app, result, bad, _clock())
    assert len(_chain(dbs, ws)) == before

    suggested = choose_setting(dbs.app, result, 3, _clock())
    best = choose_setting(dbs.app, result, 2, _clock())  # allowed, and recorded as such
    assert (suggested, best) == (plan.cells[3], plan.cells[2])
    chain = _chain(dbs, ws)
    assert verify_chain(chain).ok
    picks = chain[before:]
    assert [r.kind for r in picks] == [EventKind.SWEEP_CHOICE] * 2
    for pick, cell, flag in ((picks[0], 3, True), (picks[1], 2, False)):
        record = result.runs[cell].record
        assert (pick.run_id, pick.trial_number) == (record.run_id, record.trial_number)
        assert pick.payload_hash == payload_hash(
            {"sweep_id": result.sweep_id, "run_id": record.run_id, "suggested": flag}
        )
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        rows = conn.execute(text("SELECT run_id, suggested FROM sweep_choices"
                                 " ORDER BY created_at")).all()  # fmt: skip
    assert [tuple(r) for r in rows] == [(result.runs[3].record.run_id, True),
                                        (result.runs[2].record.run_id, False)]  # fmt: skip


def test_the_database_keeps_cells_and_choices_consistent(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    closes = _closes(snapshot_dir)
    result = _sweep(dbs, _plan(dbs, ws, snapshot_dir), snapshot_dir, algorithm, tmp_path,
                    _SweepBacktest(closes))  # fmt: skip
    other = _sweep(dbs, _plan(dbs, ws, snapshot_dir), snapshot_dir, algorithm, tmp_path,
                   _SweepBacktest(closes))  # fmt: skip
    plain = _explore(dbs, ws, snapshot_dir, algorithm, tmp_path, _Backtest(closes, _rising),
                     _params(snapshot_dir))  # fmt: skip
    insert = text(
        "INSERT INTO runs (workspace_id, run_id, strategy_id, trial_number, created_at,"
        " code_hash, parameters, seed, data_snapshot_id, engine_version, pipeline_version,"
        " mode, rerun_of, sweep_id, sweep_cell) VALUES (:w, :r, 'nq', :n, now(),"
        " repeat('0', 64), '{}', 0, repeat('0', 64), 'e', 'p', :m, :o, :s, :c)"
    )
    s = result.sweep_id
    cases: list[dict[str, object]] = [
        {"m": "research", "o": None, "s": s, "c": 0},  # a second cell 0
        {"m": "research", "o": None, "s": s, "c": None},  # a sweep without a cell
        {"m": "research", "o": None, "s": None, "c": 7},  # a cell without a sweep
        {"m": "research", "o": None, "s": s, "c": -1},
        {"m": "standard", "o": None, "s": s, "c": 9},  # a gated cell
        {"m": "research", "o": plain.record.run_id, "s": s, "c": 9},  # a cell rerun
        {"m": "research", "o": None, "s": "no-such-sweep", "c": 0},
    ]
    for n, values in enumerate(cases, start=100):
        with pytest.raises(IntegrityError), dbs.app.begin() as conn:
            set_workspace(conn, ws)
            conn.execute(insert, {"w": ws, "r": str(uuid4()), "n": n, **values})
    choice = text("INSERT INTO sweep_choices (workspace_id, sweep_id, run_id, suggested,"
                  " created_at) VALUES (:w, :s, :r, false, now())")  # fmt: skip
    for run_id in (other.runs[0].record.run_id, plain.record.run_id):  # not a cell of s
        with pytest.raises(IntegrityError), dbs.app.begin() as conn:
            set_workspace(conn, ws)
            conn.execute(choice, {"w": ws, "s": s, "r": run_id})
    # Another workspace can neither see the sweep nor attach to it (rule 10).
    stranger = f"ws-{uuid4()}"
    with dbs.app.begin() as conn:
        set_workspace(conn, stranger)
        assert conn.execute(text("SELECT count(*) FROM sweeps")).scalar_one() == 0
    with pytest.raises(DBAPIError), dbs.app.begin() as conn:
        set_workspace(conn, stranger)
        conn.execute(choice, {"w": stranger, "s": s, "r": result.runs[0].record.run_id})
    # The app role cannot change a sweep or a choice once written.
    for statement in ("UPDATE sweeps SET n_cells = 1", "DELETE FROM sweep_choices"):
        with pytest.raises(DBAPIError), dbs.app.begin() as conn:
            set_workspace(conn, ws)
            conn.execute(text(statement))


@pytest.mark.lean
def test_sweep_in_lean(dbs: Databases, ws: str, snapshot_dir: Path, tmp_path: Path) -> None:
    plan = _plan(dbs, ws, snapshot_dir, {"range_minutes": 2})
    result = run_planned_sweep(
        dbs.app, plan, algorithm=ALGORITHM, snapshot_dir=snapshot_dir, seed=0,
        pipeline_version="test", work=tmp_path / "w", clock=_clock(), thresholds=THRESHOLDS,
        holdout=HOLDOUT,
    )  # fmt: skip
    assert [c["range_minutes"] for c in plan.cells] == ["10", "60"]
    assert result.surface.completed == 2
    for run in result.runs:
        assert run.result is not None and run.result.output.fills
        assert max(f.time_utc for f in run.result.output.fills) < "2024-03-09"
    assert END <= LAST_DEV
    assert _next(dbs, ws) == 3
    assert verify_chain(_chain(dbs, ws)).ok


def test_a_sweep_keeps_one_copy_of_the_market_data_in_memory(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    # Every cell's data is checked before recording, but a copy per cell held at once
    # filled 19 GB at 256 cells and the run was killed (A2 exit harness, 6 Dec).
    loaded: list[weakref.ref[object]] = []
    real = pipeline.runs._development_data

    def tracked(*args: object, **kwargs: object) -> object:
        out = real(*args, **kwargs)  # type: ignore[arg-type]
        loaded.append(weakref.ref(out[0]))
        return out

    alive: list[int] = []
    bt = _SweepBacktest(_closes(snapshot_dir))

    def backtest(**kwargs: object) -> RunOutput:
        gc.collect()
        alive.append(sum(r() is not None for r in loaded))
        return bt(**kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(pipeline.runs, "_development_data", tracked)
    plan = _plan(dbs, ws, snapshot_dir)
    _sweep(dbs, plan, snapshot_dir, algorithm, tmp_path, backtest)
    assert len(loaded) == len(plan.cells) == 5  # every cell still checked
    assert alive and max(alive) == 1
