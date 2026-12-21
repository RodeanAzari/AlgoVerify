"""The Donchian trend strategy (decision 0076) as a real gated trial, gates 00 to 08, in
the owner's ledger, on MBT, MET, 6E or 6J:
    uv run python -m pipeline.trend_trial --root 6E --strategy-id <id> --cash 100000 \\
        --margin <initial> <maintenance> [--entry-days 55] [--exit-days 20] [--seed N] \\
        [--confirm]
Margins are whole dollars per contract: round the broker's figure up. Without
``--confirm`` it prints the plan and writes nothing; with it, it refuses a dirty working
tree, then records the trial before it runs (rule 1), as one trial of the strategy (rule
15), in diagnostic mode on the development snapshot: every gate through 08 is reported
and the holdout is never opened (rule 4).
"""

import argparse
import secrets
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import numpy as np
from sqlalchemy import Engine

from engine.lean_futures import contracts_parameter
from engine.runner import CLOSED_DATES, MISSING_SESSIONS, EngineError, run_backtest
from pipeline.futures_trial import (
    COMMISSION,
    REPO,
    WORKSPACE,
    closed_dates,
    empty_sessions,
    local_engines,
    local_outputs,
)
from pipeline.gates.futures import futures_gates, roll_rule
from pipeline.gates.grid import configuration_grid
from pipeline.gates.known_answers import KnownAnswerSetup, load_known_answers
from pipeline.gates.neighbours import neighbour_parameters
from pipeline.gates.runner import Mode
from pipeline.gates.significance import N_PERMUTATIONS
from pipeline.gates.thresholds import load_thresholds
from pipeline.holdout import HoldoutWindows, load_holdout_windows
from pipeline.marketdata.futures import FuturesTables, read_futures_snapshot
from pipeline.marketdata.rolls import roll_schedule
from pipeline.outputs import OutputStore
from pipeline.owner_db import OWNER_DATABASE, OWNER_OUTPUTS_BUCKET
from pipeline.progress import ProgressFile, progress_dir
from pipeline.runs import Backtest, Market, TrialResult, git_pipeline_version, run_trial
from pipeline.spec.schema import FuturesCosts, FuturesUniverse, Section, Spec, spec_hash

ALGORITHM = REPO / "engine" / "algorithms" / "donchian_trend"
SNAPSHOTS = Path.home() / "algoverify-data" / "snapshots"
WORK = Path.home() / "algoverify-data" / "work"
THRESHOLDS_VERSION = 3  # published in the owner's ledger (decision 0044)
LOOKAHEAD_RUNS = 2  # gate 00's truncation reruns (decision 0029)
WORKERS = 4  # LEAN runs at once (decision 0064)
ENTRY_RANGE, EXIT_RANGE = (40, 100), (10, 30)  # exit always shorter than entry (0076)


@dataclass(frozen=True)
class TrendMarket:
    snapshot: Path
    sessions_before_last_trade: int
    months: list[int] | None


# Decision 0076: 6E and 6J are physically delivered, so they roll 5 sessions before the
# last trade and hold the quarterly months; MBT and MET are cash settled, every month, 3.
MARKETS = {
    "MBT": TrendMarket(SNAPSHOTS / "mbt-from-btc-20241201", 3, None),
    "MET": TrendMarket(SNAPSHOTS / "met-from-eth-20241201", 3, None),
    "6E": TrendMarket(SNAPSHOTS / "6e-databento-20241201", 5, [3, 6, 9, 12]),
    "6J": TrendMarket(SNAPSHOTS / "6j-databento-20241201", 5, [3, 6, 9, 12]),
}
KNOWN_ANSWERS = REPO / "engine" / "known_answers"


class RefusedError(RuntimeError):
    """The trial cannot start as asked; nothing was written."""


def warmup_days() -> int:
    """Calendar days of closes before the window: twice the longest entry channel the
    spec allows, so every grid point and neighbour has the same warm-up (0076)."""
    return 2 * ENTRY_RANGE[1]


def donchian_spec(root: str, entry_days: int = 55, exit_days: int = 20,
                  market: TrendMarket | None = None) -> Spec:  # fmt: skip
    """The strategy as a spec. ``market`` defaults to the root's (tests pass their own)."""
    m = market or MARKETS[root]
    for name, value, (low, high) in (("entry_days", entry_days, ENTRY_RANGE),
                                     ("exit_days", exit_days, EXIT_RANGE)):  # fmt: skip
        if not low <= value <= high:
            raise RefusedError(f"{name} must be within {low} to {high}")
    roll: dict[str, object] = {"rule": "sessions_before_last_trade",
                               "sessions": m.sessions_before_last_trade}  # fmt: skip
    if m.months is not None:
        roll["months"] = m.months
    return Spec.model_validate({
        "schema_version": 1,
        "name": f"{root} Donchian {entry_days}/{exit_days}-day trend",
        "source": "code",
        "universe": {"root": root, "roll": roll},
        "signal": {"channel": "highest_and_lowest_daily_close_before_the_latest",
                   "daily_close": "last_bar_of_the_cme_trade_date"},
        "entry": {"long": "close_above_entry_channel_high",
                  "short": "close_below_entry_channel_low", "contracts": 1,
                  "at": "first_bar_of_the_next_session"},
        "exit": {"long": "close_below_exit_channel_low", "short": "close_above_exit_channel_high",
                 "reversal": "opposite_entry_signal"},
        "weighting": {"scheme": "fixed_contracts"},
        "index_changes": "not_applicable",
        "costs": {"slippage_ticks": 1,
                  "commission_per_contract": COMMISSION.get(root, "2.25")},
        "parameters": {
            "entry_days": {"value": entry_days, "range": list(ENTRY_RANGE)},
            "exit_days": {"value": exit_days, "range": list(EXIT_RANGE)},
        },
        "rationale": "Classic Donchian channel breakout, long and short (decision 0076).",
        "expected_behaviour": {"positions": 1, "holding_days": "30",
                               "turnover_per_week": "0.5", "trades_per_year": 12},
        "applicable_gates": "all",
        "design_choices": [],
        "provenance": {s.value: "user_text" for s in Section},
    })  # fmt: skip


def _root(spec: Spec) -> str:
    if not isinstance(spec.universe, FuturesUniverse) or not isinstance(spec.costs, FuturesCosts):
        raise ValueError("not a futures spec")
    return spec.universe.root


def donchian_window(tables: FuturesTables, spec: Spec, *, start: date, end: date,
                    warmup: int) -> dict[str, str]:  # fmt: skip
    """The parameters that depend on the window and its data: the window, the contracts
    held (the spec's roll rule), the sessions with no bars (0060) and the dates LEAN may
    ask for that no data can exist for (0076), over the warm-up as well."""
    root = _root(spec)
    schedule = roll_schedule(tables, root, roll_rule(spec))
    first = start - timedelta(days=warmup)
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "contracts": contracts_parameter(tables, root, schedule, start, end),
        MISSING_SESSIONS: ",".join(d.isoformat() for d in empty_sessions(tables, root, first, end)),
        CLOSED_DATES: ",".join(d.isoformat() for d in closed_dates(tables, root, first, end)),
    }


def donchian_parameters(tables: FuturesTables, spec: Spec, *, start: date, end: date,
                        cash: int, margin: tuple[int, int]) -> dict[str, str]:  # fmt: skip
    """The algorithm's parameters, all derived from the spec and the snapshot."""
    root = _root(spec)
    if not isinstance(spec.costs, FuturesCosts):
        raise ValueError("not a futures spec")
    return {
        **donchian_window(tables, spec, start=start, end=end, warmup=warmup_days()),
        "cash": str(cash),
        "slippage_ticks": str(spec.costs.slippage_ticks),
        "commission": format(Decimal(spec.costs.commission_per_contract), "f"),
        **{name: str(p.value) for name, p in spec.parameters.items()},
        "warmup_days": str(warmup_days()),
        "root": root,
        "lean_future": root,
        "margin_initial": str(margin[0]),
        "margin_maintenance": str(margin[1]),
    }


def window(
    tables: FuturesTables, holdout: HoldoutWindows, root: str, start: date | None = None,
    *, skip_missing: bool = False,
) -> tuple[date, date]:  # fmt: skip
    """The first session whose warm-up lies inside the data (or ``start``) to the
    snapshot's last session. Refused if the data reaches the holdout, if the warm-up
    would start before the data (fewer closes, and LEAN would fail to load them), or if
    a session in the window has no bars (data the vendor lost, 0060), unless
    ``skip_missing``: such a session then has no decision, the trial names it in its
    parameters, and LEAN may fail to load exactly those days."""
    calendar = str(tables.roots.set_index("root").loc[root, "calendar"])
    s = tables.sessions[tables.sessions["calendar"] == calendar]
    days = sorted(d.date() for d in s["date"])
    # The history request reads from the evening before the first counted trade date.
    earliest = days[0] + timedelta(days=warmup_days() + 1)
    first = start or next(d for d in days if d >= earliest)
    last = days[-1]
    if first < earliest:
        raise RefusedError(f"the warm-up would start before the data: start on or after {earliest}")
    if first > last:
        raise RefusedError(f"the window starts after the snapshot's last session, {last}")
    starts = holdout.starts.get(root)
    if starts is None:
        raise RefusedError(f"no holdout window is set for {root}")
    if last >= starts:
        raise RefusedError(f"the snapshot reaches the holdout, which starts {starts}")
    empty = empty_sessions(tables, root, first, last)
    if empty and not skip_missing:
        listed = ", ".join(d.isoformat() for d in empty)
        raise RefusedError(f"{len(empty)} sessions in the window have no bars: {listed}")
    return first, last


@dataclass(frozen=True)
class Plan:
    strategy_id: str
    spec: Spec
    parameters: dict[str, str]
    grid: list[dict[str, str]]
    neighbours: list[dict[str, str]]
    known_answers: Path
    seed: int

    @property
    def lean_runs(self) -> int:
        cases = len(load_known_answers(self.known_answers).cases)
        return (1 + LOOKAHEAD_RUNS + cases + len(self.neighbours) + len(self.grid)
                + N_PERMUTATIONS)  # fmt: skip


def plan(tables: FuturesTables, holdout: HoldoutWindows, *, root: str, strategy_id: str,
         cash: int, margin: tuple[int, int], seed: int, entry_days: int = 55,
         exit_days: int = 20, start: date | None = None, market: TrendMarket | None = None,
         known_answers: Path | None = None, skip_missing: bool = False) -> Plan:  # fmt: skip
    """The trial to run."""
    if cash <= 0 or margin[0] <= 0 or margin[1] <= 0 or margin[1] > margin[0]:
        raise RefusedError("cash and margins must be positive, maintenance at most initial")
    spec = donchian_spec(root, entry_days, exit_days, market)
    first, last = window(tables, holdout, root, start, skip_missing=skip_missing)
    params = donchian_parameters(tables, spec, start=first, end=last, cash=cash, margin=margin)
    grid = configuration_grid(spec.parameters, np.random.default_rng(seed))
    answers = known_answers or KNOWN_ANSWERS / f"donchian_{root.lower()}.json"
    return Plan(strategy_id, spec, params, [{**params, **g} for g in grid],
                neighbour_parameters(spec.parameters, params), answers, seed)  # fmt: skip


def run(
    db: Engine, p: Plan, *, snapshot: Path, holdout: HoldoutWindows, outputs: OutputStore,
    work: Path, pipeline_version: str, backtest: Backtest = run_backtest, workers: int = 1,
) -> TrialResult:  # fmt: skip
    """Record and run the planned trial. Refuses a dirty working tree."""
    if pipeline_version.endswith("-dirty"):
        raise RefusedError("tracked files have uncommitted changes; commit or stash them first")
    spec = p.spec

    def case_window(tables: FuturesTables, first: date, last: date) -> dict[str, str]:
        # A case brings its own closes: no warm-up (its parameters set warmup_days 0).
        return donchian_window(tables, spec, start=first, end=last, warmup=0)

    return run_trial(
        db, workspace_id=WORKSPACE, strategy_id=p.strategy_id, algorithm=ALGORITHM,
        snapshot_dir=snapshot, parameters=p.parameters, seed=p.seed,
        pipeline_version=pipeline_version, work=work, clock=lambda: datetime.now(UTC),
        thresholds=load_thresholds(THRESHOLDS_VERSION), mode=Mode.DIAGNOSTIC,
        gates=futures_gates(spec, p.parameters), applies=spec.applies,
        spec_hash=spec_hash(spec), backtest=backtest, grid=p.grid, market=Market.FUTURES,
        lookahead=True, neighbours=p.neighbours, permutations=N_PERMUTATIONS,
        outputs=outputs, holdout=holdout,
        known_answers=KnownAnswerSetup(load_known_answers(p.known_answers), case_window),
        workers=workers, progress=ProgressFile(progress_dir()),
    )  # fmt: skip


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pipeline.trend_trial",
                                     description=(__doc__ or "").split("\n")[0])  # fmt: skip
    parser.add_argument("--root", required=True, choices=sorted(MARKETS))
    parser.add_argument("--strategy-id", required=True)
    parser.add_argument("--cash", type=int, required=True, help="stated capital, US dollars")
    parser.add_argument("--margin", type=int, nargs=2, required=True,
                        metavar=("INITIAL", "MAINTENANCE"),
                        help="per contract, US dollars")  # fmt: skip
    parser.add_argument("--entry-days", type=int, default=55)
    parser.add_argument("--exit-days", type=int, default=20)
    parser.add_argument("--start", type=date.fromisoformat, help="first session")
    parser.add_argument("--seed", type=int, help="default: a new random seed, recorded")
    parser.add_argument("--skip-missing", action="store_true",
                        help="sessions with no bars: no decision, named in the trial")  # fmt: skip
    parser.add_argument("--workers", type=int, default=WORKERS)
    parser.add_argument("--confirm", action="store_true", help="write the ledger and run")
    args = parser.parse_args(argv)
    seed = args.seed if args.seed is not None else secrets.randbits(62)
    holdout = load_holdout_windows()
    snapshot = MARKETS[args.root].snapshot
    try:
        tables = read_futures_snapshot(snapshot).tables
        p = plan(tables, holdout, root=args.root, strategy_id=args.strategy_id,
                 cash=args.cash, margin=(args.margin[0], args.margin[1]), seed=seed,
                 entry_days=args.entry_days, exit_days=args.exit_days,
                 start=args.start, skip_missing=args.skip_missing)  # fmt: skip
    except RefusedError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    print(f"strategy {p.strategy_id}, {p.spec.name}, seed {p.seed}, "
          f"commission {p.parameters['commission']} a contract a side")  # fmt: skip
    print(f"window {p.parameters['start']} to {p.parameters['end']} (development snapshot), "
          f"warm-up {p.parameters['warmup_days']} days")  # fmt: skip
    if p.parameters[MISSING_SESSIONS]:
        print(f"sessions with no bars, no decision: {p.parameters[MISSING_SESSIONS]}")
    print(f"cash {args.cash}, margin {args.margin[0]} / {args.margin[1]}, thresholds "
          f"version {THRESHOLDS_VERSION}, diagnostic mode, gates 00 to 08")  # fmt: skip
    print(f"LEAN runs: {p.lean_runs}")
    if not args.confirm:
        print("plan only: nothing written. Add --confirm to record the trial and run it.")
        return 0
    _, app = local_engines(OWNER_DATABASE)
    work = WORK / datetime.now(UTC).strftime("trial-%Y%m%dT%H%M%SZ")
    try:
        result = run(app, p, snapshot=snapshot, holdout=holdout,
                     outputs=local_outputs(OWNER_OUTPUTS_BUCKET), work=work,
                     pipeline_version=git_pipeline_version(REPO), workers=args.workers)  # fmt: skip
    except RefusedError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    except EngineError as exc:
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
