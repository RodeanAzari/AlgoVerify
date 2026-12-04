"""The counted optimiser: a parameter sweep that pays for its own search (docs/12,
"Counted optimiser"; decision 0037).

- ``plan_sweep``: the grid, from the spec's declared ranges and the number of values the
  owner asks for per parameter, evenly spaced with both ends (as gate 05's grid,
  ``pipeline.gates.grid.axis_values``). Before anything runs, it shows the trials the
  sweep adds and gate 06's bar for the next gated trial before and after it.
- ``run_planned_sweep``: records the sweep and every cell, then runs them
  (``pipeline.runs.run_sweep``). Every cell is a trial.
- ``sweep_surface``: the whole surface. Each cell's neighbour mean is the average Sharpe
  of the cell and every cell one step away on any axes (diagonals included); it is
  undefined if any of them has no Sharpe (failed, or never traded). The suggestion is the
  cell with the highest neighbour mean, preferring cells off the edges of every axis with
  three or more values; ties go to the first in grid order. The single best cell, and
  every cell tied with it, is never suggested (owner, 3 Dec), even where it is also the
  most stable.
- ``choose_setting``: the owner's pick, recorded in ``sweep_choices`` and as a
  ``sweep_choice`` ledger record. The setting then goes through the gates as a new trial.

Gate 06's bars use V by gate 06's rule over every trial's Sharpe (cells included, once
they have run), T the session returns in the window, and normal returns (skewness 0,
kurtosis 3), since the next trial's own returns are not known yet. Before the sweep, V
covers the trials so far; the sweep's own spread raises or lowers it afterwards.
Sharpes are per period.
"""

import itertools
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import numpy as np
from sqlalchemy import Engine, text

from engine.runner import run_backtest
from pipeline.gates.grid import axis_values
from pipeline.gates.thresholds import Thresholds
from pipeline.holdout import HoldoutWindows
from pipeline.ledger.canonical import JSONValue, payload_hash
from pipeline.ledger.chain import EventKind, LedgerEntry
from pipeline.ledger.store import append_event, next_trial_number, set_workspace
from pipeline.marketdata.futures import read_futures_snapshot
from pipeline.outputs import OutputStore
from pipeline.research import RequiredSharpe, gate_06_bar, gate_06_mark
from pipeline.runs import (
    Backtest,
    RunRecord,
    SweepCellRun,
    run_sweep,
    sharpes_by_trial,
    trial_sharpe,
)
from pipeline.spec.schema import Spec

NORMAL_SKEWNESS, NORMAL_KURTOSIS = 0.0, 3.0


@dataclass(frozen=True)
class SweepPlan:
    workspace_id: str
    strategy_id: str
    axes: dict[str, list[str]]  # parameter name -> values, names sorted
    cells: list[dict[str, str]]  # full parameter sets, in grid order (last axis fastest)
    trials_before: int
    n_returns: int  # T for the bars: session returns in the window
    bar_before: RequiredSharpe  # for trial trials_before + 1
    bar_after: RequiredSharpe  # for trial trials_before + len(cells) + 1

    def shown(self) -> dict[str, JSONValue]:
        """What was shown before the sweep ran, as recorded with it."""

        def bar(b: RequiredSharpe) -> dict[str, JSONValue]:
            return {"n_trials": b.n_trials, "sharpe_variance": repr(b.sharpe_variance),
                    "sharpe": None if b.sharpe is None else repr(b.sharpe)}  # fmt: skip

        return {
            "trials_added": len(self.cells),
            "n_returns": self.n_returns,
            "mark": str(self.bar_before.mark),
            "bar_before": bar(self.bar_before),
            "bar_after": bar(self.bar_after),
        }


def _window_returns(snapshot_dir: Path, parameters: Mapping[str, str]) -> int:
    try:
        root = parameters["root"]
        start, end = (date.fromisoformat(parameters[k]) for k in ("start", "end"))
    except (KeyError, ValueError) as exc:
        raise ValueError("a sweep needs root, start and end parameters") from exc
    tables = read_futures_snapshot(snapshot_dir).tables
    roots = tables.roots.set_index("root")
    if root not in roots.index:
        raise ValueError("root is not in the snapshot")
    s = tables.sessions[tables.sessions["calendar"] == roots.loc[root, "calendar"]]
    n_sessions = sum(start <= d.date() <= end for d in s["date"])
    if n_sessions < 3:
        raise ValueError("the window needs at least three sessions")
    return int(n_sessions) - 1


def plan_sweep(
    db: Engine,
    *,
    workspace_id: str,
    strategy_id: str,
    spec: Spec,
    base_parameters: Mapping[str, str],
    values: Mapping[str, int],
    snapshot_dir: Path,
    thresholds: Thresholds,
) -> SweepPlan:
    """The grid and what it will cost, before anything is recorded or run.

    ``values`` maps each swept parameter, declared in ``spec``, to the number of values
    to take from its declared range (at least 2). An integer parameter can give fewer,
    as repeats are dropped. Unswept parameters keep their ``base_parameters`` values.
    """
    if not values:
        raise ValueError("a sweep needs at least one parameter")
    for name, k in values.items():
        if name not in spec.parameters:
            raise ValueError(f"{name} is not a parameter the spec declares")
        if name not in base_parameters:
            raise ValueError(f"{name} is not a parameter of the run")
        if k < 2:
            raise ValueError("a swept parameter needs at least two values")
    names = sorted(values)
    axes = {n: axis_values(spec.parameters[n], values[n]) for n in names}  # both ends, so 2+
    cells = [{**base_parameters, **dict(zip(names, point, strict=True))}
             for point in itertools.product(*(axes[n] for n in names))]  # fmt: skip
    n_returns = _window_returns(snapshot_dir, base_parameters)
    mark = gate_06_mark(thresholds)
    with db.begin() as conn:
        set_workspace(conn, workspace_id)
        trials_before = next_trial_number(conn, workspace_id, strategy_id) - 1
        sharpes = list(sharpes_by_trial(conn, workspace_id, strategy_id).values())

    def bar(n_trials: int) -> RequiredSharpe:
        return gate_06_bar(sharpes, n_trials, n_returns, NORMAL_SKEWNESS, NORMAL_KURTOSIS, mark)

    return SweepPlan(workspace_id, strategy_id, axes, cells, trials_before, n_returns,
                     bar(trials_before + 1), bar(trials_before + len(cells) + 1))  # fmt: skip


@dataclass(frozen=True)
class Cell:
    index: tuple[int, ...]  # position on each axis, names sorted
    record: RunRecord
    sharpe: float | None  # per period; None if it failed or the Sharpe is undefined
    net_pnl: Decimal | None  # None if it failed
    neighbour_mean: float | None
    worst_neighbour: float | None  # lowest Sharpe one step away, the cell itself excluded


@dataclass(frozen=True)
class Surface:
    names: tuple[str, ...]
    shape: tuple[int, ...]
    cells: tuple[Cell, ...]  # grid order
    best: tuple[int, ...]  # cells with the highest Sharpe; never suggested
    suggested: int | None  # None if no cell qualifies
    spread: float | None  # sample standard deviation of the defined Sharpes
    completed: int
    profitable: int  # final equity above the starting cash


@dataclass(frozen=True)
class Stability:
    """Neighbour means, worst neighbours, the best cells and the suggestion of a grid."""

    neighbour_mean: list[float | None]
    worst_neighbour: list[float | None]
    best: tuple[int, ...]
    suggested: int | None


def stability(shape: tuple[int, ...], sharpes: Sequence[float | None]) -> Stability:
    """The suggestion rule (module notes) on a grid of ``shape`` whose cells, in grid
    order (last axis fastest), have ``sharpes``; None is a cell without a Sharpe."""
    if not shape or min(shape) < 1 or len(sharpes) != math.prod(shape):
        raise ValueError("sharpes do not fill the grid")
    index = list(itertools.product(*(range(k) for k in shape)))
    flat = {pos: i for i, pos in enumerate(index)}

    def around(pos: tuple[int, ...]) -> list[int]:
        steps = itertools.product((-1, 0, 1), repeat=len(shape))
        moved = (tuple(p + d for p, d in zip(pos, step, strict=True)) for step in steps)
        return [flat[m] for m in moved if m in flat and m != pos]

    means: list[float | None] = []
    worsts: list[float | None] = []
    for i, pos in enumerate(index):
        near = around(pos)
        values = [v for j in [i, *near] if (v := sharpes[j]) is not None]
        means.append(float(np.mean(values)) if len(values) == len(near) + 1 else None)
        others = [v for j in near if (v := sharpes[j]) is not None]
        worsts.append(min(others) if others else None)

    defined = [v for v in sharpes if v is not None]
    best = tuple(i for i, v in enumerate(sharpes) if defined and v == max(defined))

    def interior(pos: tuple[int, ...]) -> bool:
        return all(0 < p < k - 1 for p, k in zip(pos, shape, strict=True) if k >= 3)

    candidates = [i for i, m in enumerate(means) if m is not None and i not in best]
    pool = [i for i in candidates if interior(index[i])] or candidates
    ranked = sorted(pool, key=lambda i: (-(means[i] or 0.0), i))
    return Stability(means, worsts, best, ranked[0] if ranked else None)


def sweep_surface(plan: SweepPlan, runs: list[SweepCellRun]) -> Surface:
    """The full surface of a run sweep: every cell, the best and the suggestion."""
    names = tuple(plan.axes)
    shape = tuple(len(plan.axes[n]) for n in names)
    if len(runs) != len(plan.cells):
        raise ValueError("the runs do not cover the planned grid")
    sharpes: list[float | None] = []
    pnls: list[Decimal | None] = []
    for run, cell in zip(runs, plan.cells, strict=True):
        if run.record.parameters != cell:
            raise ValueError("the runs are not in grid order")
        if run.result is None:
            sharpes.append(None)
            pnls.append(None)
            continue
        sharpes.append(trial_sharpe(run.result.output)[0])
        equity = run.result.output.equity
        pnls.append(equity[-1][1] - Decimal(cell["cash"]) if equity else None)
    st = stability(shape, sharpes)
    index = list(itertools.product(*(range(k) for k in shape)))
    defined = [v for v in sharpes if v is not None]
    cells = [
        Cell(pos, run.record, sharpes[i], pnls[i], st.neighbour_mean[i], st.worst_neighbour[i])
        for i, (pos, run) in enumerate(zip(index, runs, strict=True))
    ]
    return Surface(
        names=names,
        shape=shape,
        cells=tuple(cells),
        best=st.best,
        suggested=st.suggested,
        spread=float(np.std(defined, ddof=1)) if len(defined) >= 2 else None,
        completed=sum(r.result is not None for r in runs),
        profitable=sum(p is not None and p > 0 for p in pnls),
    )


@dataclass(frozen=True)
class SweepResult:
    sweep_id: str
    plan: SweepPlan
    runs: list[SweepCellRun]
    surface: Surface
    bar_now: RequiredSharpe  # gate 06's bar for the next gated trial, cells' V included


def run_planned_sweep(
    db: Engine,
    plan: SweepPlan,
    *,
    algorithm: Path,
    snapshot_dir: Path,
    seed: int,
    pipeline_version: str,
    work: Path,
    clock: Callable[[], datetime],
    thresholds: Thresholds,
    holdout: HoldoutWindows,
    spec_hash: str | None = None,
    backtest: Backtest = run_backtest,
    outputs: OutputStore | None = None,
) -> SweepResult:
    """Record the planned sweep and every cell, run them, and report the surface."""
    sweep_id, runs = run_sweep(
        db, workspace_id=plan.workspace_id, strategy_id=plan.strategy_id,
        algorithm=algorithm, snapshot_dir=snapshot_dir, axes=plan.axes, cells=plan.cells,
        trials_before=plan.trials_before, shown=plan.shown(), seed=seed,
        pipeline_version=pipeline_version, work=work, clock=clock, thresholds=thresholds,
        holdout=holdout, spec_hash=spec_hash, backtest=backtest, outputs=outputs,
    )  # fmt: skip
    with db.begin() as conn:
        set_workspace(conn, plan.workspace_id)
        trials = next_trial_number(conn, plan.workspace_id, plan.strategy_id) - 1
        sharpes = list(sharpes_by_trial(conn, plan.workspace_id, plan.strategy_id).values())
    bar_now = gate_06_bar(sharpes, trials + 1, plan.n_returns, NORMAL_SKEWNESS,
                          NORMAL_KURTOSIS, gate_06_mark(thresholds))  # fmt: skip
    return SweepResult(sweep_id, plan, runs, sweep_surface(plan, runs), bar_now)


_INSERT_CHOICE = text(
    "INSERT INTO sweep_choices (workspace_id, sweep_id, run_id, suggested, created_at)"
    " VALUES (:w, :s, :r, :suggested, :t)"
)


def choose_setting(
    db: Engine, result: SweepResult, cell: int, clock: Callable[[], datetime]
) -> dict[str, str]:
    """Record the owner's pick of ``cell`` and return its parameters, for a gated trial.

    A cell that did not complete cannot be picked. Picking the best cell, or any cell
    other than the suggestion, is allowed and recorded as not suggested."""
    cells = result.surface.cells
    if not 0 <= cell < len(cells):
        raise ValueError("no such cell in this sweep")
    if result.runs[cell].result is None:
        raise ValueError("that cell did not complete")
    record = cells[cell].record
    suggested = cell == result.surface.suggested
    payload: dict[str, JSONValue] = {
        "sweep_id": result.sweep_id, "run_id": record.run_id, "suggested": suggested,
    }  # fmt: skip
    created_at = clock()
    with db.begin() as conn:
        set_workspace(conn, record.workspace_id)
        conn.execute(_INSERT_CHOICE, {
            "w": record.workspace_id, "s": result.sweep_id, "r": record.run_id,
            "suggested": suggested, "t": created_at,
        })  # fmt: skip
        append_event(conn, LedgerEntry(
            workspace_id=record.workspace_id, kind=EventKind.SWEEP_CHOICE,
            created_at=created_at, payload_hash=payload_hash(payload),
            strategy_id=record.strategy_id, trial_number=record.trial_number,
            run_id=record.run_id,
        ))  # fmt: skip
    return dict(record.parameters)
