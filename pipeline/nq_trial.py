"""The owner's NQ opening-range strategy as a real gated trial, gates 00 to 08, in the
owner's ledger (decision 0060), on NQ or on MNQ (NQ's prices at $2 a point, 0070).

    uv run python -m pipeline.nq_trial --strategy-id <id> --cash <dollars> \\
        --margin <initial> <maintenance> [--root MNQ] [--range-minutes 30] [--seed N] \\
        [--confirm]

Margins are whole dollars: round the broker's figure up (MNQ's $4,689.20 is 4690).

Without ``--confirm`` it prints the plan and writes nothing: the window, the parameters
that matter and how many LEAN runs the gates need. With it, it refuses unless the code
has no uncommitted changes (the trial records the commit it ran from), then runs
``run_trial`` in diagnostic mode on the development snapshot: the trial is recorded
before it runs (rule 1), counts as one trial of the strategy (rule 15), reports every
gate through 08 and never opens the holdout (rule 4). The snapshot ends before the
holdout window starts, and the run refuses data past it. Results are kept in the owner's
results bucket, so monitoring (0056) can take its expected range from them.

It takes hours: every LEAN run converts and reads the whole development history.
"""

import argparse
import secrets
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np
from sqlalchemy import Engine

from engine.runner import EngineError, run_backtest
from pipeline.futures_trial import (
    ALGORITHM,
    COMMISSION,
    DEFAULT_COMMISSION,
    REPO,
    WORKSPACE,
    empty_sessions,
    local_engines,
    local_outputs,
    opening_range_parameters,
    opening_range_spec,
    opening_range_window,
)
from pipeline.gates.futures import futures_gates
from pipeline.gates.grid import configuration_grid
from pipeline.gates.known_answers import KnownAnswerSetup, load_known_answers
from pipeline.gates.neighbours import neighbour_parameters
from pipeline.gates.runner import Mode
from pipeline.gates.significance import N_PERMUTATIONS
from pipeline.gates.thresholds import load_thresholds
from pipeline.holdout import HoldoutWindows, load_holdout_windows
from pipeline.marketdata.futures import FuturesTables, read_futures_snapshot
from pipeline.outputs import OutputStore
from pipeline.owner_db import OWNER_DATABASE, OWNER_OUTPUTS_BUCKET
from pipeline.progress import ProgressFile, progress_dir
from pipeline.runs import Backtest, Market, TrialResult, git_pipeline_version, run_trial
from pipeline.spec.schema import Spec, spec_hash

ROOT = "NQ"
SNAPSHOTS = Path.home() / "algoverify-data" / "snapshots"
# MNQ's is made from NQ's by pipeline.marketdata.micro (decision 0070).
SNAPSHOT = {"NQ": SNAPSHOTS / "nq-databento-20231201", "MNQ": SNAPSHOTS / "mnq-from-nq-20231201"}
WORK = Path.home() / "algoverify-data" / "work"
KNOWN_ANSWERS = REPO / "engine" / "known_answers" / "nq_opening_range.json"
THRESHOLDS_VERSION = 3  # published in the owner's ledger (decision 0044)
LOOKAHEAD_RUNS = 2  # gate 00's truncation reruns (decision 0029)
WORKERS = 4  # LEAN runs at once: 2.4x one at a time; 8 gave 3.0x near the memory cap (0064)


class RefusedError(RuntimeError):
    """The trial cannot start as asked; nothing was written."""


@dataclass(frozen=True)
class Plan:
    strategy_id: str
    spec: Spec
    parameters: dict[str, str]
    grid: list[dict[str, str]]
    neighbours: list[dict[str, str]]
    known_answer_cases: int
    seed: int

    @property
    def lean_runs(self) -> int:
        """The trial, gate 00's reruns, gate 01's cases, gate 04's neighbours, gate 05's
        grid and gate 06's permuted markets."""
        return (1 + LOOKAHEAD_RUNS + self.known_answer_cases + len(self.neighbours)
                + len(self.grid) + N_PERMUTATIONS)  # fmt: skip


def _spec(range_minutes: int, root: str, lean_future: str) -> Spec:
    spec = opening_range_spec(root)
    p = spec.parameters["range_minutes"]
    low, high = p.range
    if not low <= range_minutes <= high:
        raise RefusedError(f"range_minutes must be within {low} to {high}")
    data = spec.model_dump(mode="json")
    data["name"] = f"{lean_future} {range_minutes}-minute opening-range breakout"
    data["costs"]["commission_per_contract"] = COMMISSION.get(lean_future, DEFAULT_COMMISSION)
    data["parameters"]["range_minutes"]["value"] = range_minutes
    return Spec.model_validate(data)


def window(
    tables: FuturesTables,
    holdout: HoldoutWindows,
    root: str = ROOT,
    start: date | None = None,
    *,
    skip_missing: bool = False,
) -> tuple[date, date]:
    """From ``start`` (default the snapshot's first session) to the snapshot's last session.

    Refused if the last session reaches the holdout. A session with no bars at all (data
    the vendor lost: six 2014 sessions in the owner's NQ history, decision 0060) is
    refused too, unless ``skip_missing``: then the trial names them in its parameters,
    the strategy skips them and LEAN may fail to load exactly those days."""
    s = tables.sessions[tables.sessions["calendar"] == "CMES"]
    days = sorted(d.date() for d in s["date"])
    first, last = (start or days[0]), days[-1]
    if first > last:
        raise RefusedError(f"the window starts after the snapshot's last session, {last}")
    starts = holdout.starts.get(root)
    if starts is None:
        # Nothing would keep its holdout unseen (docs/03, "The holdout lock").
        raise RefusedError(f"no holdout window is set for {root}")
    if last >= starts:
        raise RefusedError(f"the snapshot reaches the holdout, which starts {starts}")
    empty = empty_sessions(tables, root, first, last)
    if empty and not skip_missing:
        listed = ", ".join(d.isoformat() for d in empty)
        raise RefusedError(f"{len(empty)} sessions in the window have no bars: {listed}")
    return first, last


def plan(tables: FuturesTables, holdout: HoldoutWindows, *, strategy_id: str,
         range_minutes: int, cash: int, margin: tuple[int, int], seed: int,
         root: str = ROOT, lean_future: str = ROOT, start: date | None = None,
         skip_missing: bool = False) -> Plan:  # fmt: skip
    """The trial to run. ``root`` is the snapshot's (tests use the synthetic SYN_NQ);
    ``lean_future`` the contract LEAN trades it as, NQ or MNQ, which sets the costs."""
    if cash <= 0 or margin[0] <= 0 or margin[1] <= 0 or margin[1] > margin[0]:
        raise RefusedError("cash and margins must be positive, maintenance at most initial")
    spec = _spec(range_minutes, root, lean_future)
    first, last = window(tables, holdout, root, start, skip_missing=skip_missing)
    params = opening_range_parameters(tables, spec, start=first, end=last, cash=cash,
                                      margin=margin, lean_future=lean_future)  # fmt: skip
    grid = configuration_grid(spec.parameters, np.random.default_rng(seed))
    return Plan(strategy_id, spec, params, [{**params, **g} for g in grid],
                neighbour_parameters(spec.parameters, params),
                len(load_known_answers(KNOWN_ANSWERS).cases), seed)  # fmt: skip


def run(
    db: Engine, p: Plan, *, snapshot: Path, holdout: HoldoutWindows, outputs: OutputStore,
    work: Path, pipeline_version: str, backtest: Backtest = run_backtest,
    workers: int = 1,
) -> TrialResult:  # fmt: skip
    """Record and run the planned trial. Refuses a dirty working tree."""
    if pipeline_version.endswith("-dirty"):
        raise RefusedError("tracked files have uncommitted changes; commit or stash them first")
    spec = p.spec

    def case_window(tables: FuturesTables, first: date, last: date) -> dict[str, str]:
        return opening_range_window(tables, spec, start=first, end=last)

    return run_trial(
        db, workspace_id=WORKSPACE, strategy_id=p.strategy_id, algorithm=ALGORITHM,
        snapshot_dir=snapshot, parameters=p.parameters, seed=p.seed,
        pipeline_version=pipeline_version, work=work, clock=lambda: datetime.now(UTC),
        thresholds=load_thresholds(THRESHOLDS_VERSION), mode=Mode.DIAGNOSTIC,
        gates=futures_gates(spec, p.parameters), applies=spec.applies,
        spec_hash=spec_hash(spec), backtest=backtest, grid=p.grid, market=Market.FUTURES,
        lookahead=True, neighbours=p.neighbours, permutations=N_PERMUTATIONS,
        outputs=outputs, holdout=holdout,
        known_answers=KnownAnswerSetup(load_known_answers(KNOWN_ANSWERS), case_window),
        workers=workers,
        progress=ProgressFile(progress_dir()),
    )  # fmt: skip


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pipeline.nq_trial", description=__doc__.split("\n")[0])
    parser.add_argument("--strategy-id", required=True)
    parser.add_argument("--cash", type=int, required=True, help="stated capital, US dollars")
    parser.add_argument("--margin", type=int, nargs=2, required=True,
                        metavar=("INITIAL", "MAINTENANCE"),
                        help="per contract, US dollars")  # fmt: skip
    parser.add_argument("--range-minutes", type=int, default=30)
    parser.add_argument("--start", type=date.fromisoformat,
                        help="first session (default the snapshot's first)")  # fmt: skip
    parser.add_argument("--seed", type=int, help="default: a new random seed, recorded")
    parser.add_argument("--root", default=ROOT, choices=sorted(SNAPSHOT))
    parser.add_argument("--snapshot", type=Path, help="default: the root's snapshot")
    parser.add_argument("--skip-missing", action="store_true",
                        help="skip sessions with no bars, named in the trial")  # fmt: skip
    parser.add_argument("--workers", type=int, default=WORKERS,
                        help="LEAN runs at once (measured best: 4, decision 0064)")  # fmt: skip
    parser.add_argument("--confirm", action="store_true", help="write the ledger and run")
    args = parser.parse_args(argv)
    seed = args.seed if args.seed is not None else secrets.randbits(62)
    holdout = load_holdout_windows()
    snapshot = args.snapshot or SNAPSHOT[args.root]
    try:
        tables = read_futures_snapshot(snapshot).tables
        p = plan(
            tables,
            holdout,
            strategy_id=args.strategy_id,
            range_minutes=args.range_minutes,
            cash=args.cash,
            margin=(args.margin[0], args.margin[1]),
            root=args.root,
            lean_future=args.root,
            start=args.start,
            skip_missing=args.skip_missing,
            seed=seed,
        )
    except RefusedError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    print(f"strategy {p.strategy_id}, {args.root}, range_minutes {args.range_minutes}, "
          f"seed {p.seed}, commission {p.parameters['commission']} a contract a side")  # fmt: skip
    print(f"window {p.parameters['start']} to {p.parameters['end']} (development snapshot)")
    if p.parameters["missing_sessions"]:
        print(f"sessions with no bars, skipped: {p.parameters['missing_sessions']}")
    print(f"cash {args.cash}, margin {args.margin[0]} / {args.margin[1]}, thresholds "
          f"version {THRESHOLDS_VERSION}, diagnostic mode, gates 00 to 08")  # fmt: skip
    print(f"LEAN runs: {p.lean_runs} (trial 1, look-ahead {LOOKAHEAD_RUNS}, gate 01 cases "
          f"{p.known_answer_cases}, neighbours {len(p.neighbours)}, grid {len(p.grid)}, "
          f"permuted markets {N_PERMUTATIONS})")  # fmt: skip
    if not args.confirm:
        print("plan only: nothing written. Add --confirm to record the trial and run it.")
        return 0
    _, app = local_engines(OWNER_DATABASE)
    work = WORK / datetime.now(UTC).strftime("trial-%Y%m%dT%H%M%SZ")
    try:
        result = run(app, p, snapshot=snapshot, holdout=holdout,
                     outputs=local_outputs(OWNER_OUTPUTS_BUCKET), work=work,
                     pipeline_version=git_pipeline_version(REPO),
                     workers=args.workers)  # fmt: skip
    except RefusedError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    except EngineError as exc:
        # run_trial recorded the ending first: the trial counts, and ended in error.
        print(f"the trial is recorded and ended in error: {exc}", file=sys.stderr)
        return 1
    r = result.record
    print(f"trial {r.trial_number} of {r.strategy_id}, run {r.run_id}")
    for g in result.verdict.results:
        after = " (diagnostic, after rejection)" if g.after_rejection else ""
        print(f"gate {g.gate}: {g.result.value} {g.statistic or ''} {g.value or ''}{after}")
    print(f"verdict: first failed gate {result.verdict.first_failed or 'none'}")
    print("Hypothetical results on historical data; not a prediction.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
