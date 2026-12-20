"""Monitoring: a strategy's deployments against the range its trial predicted (gate 11;
A4 step 4; decision 0056).

    uv run python -m live.monitor --database algoverify_owner --workspace <id> \\
        --trial <run id> [--broker ibkr-paper] [--config 1]

Live session P&L comes from the broker's executions and commissions in each
deployment's record. The expected range is gate 08's resampling of the trial's
development session P&L, cumulated over as many sessions as have run live. The report
stays on this machine (rule 9); the command prints counts, the status and its path.
"""

import argparse
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Engine, text
from sqlalchemy.exc import NoResultFound

from live.broker import Commission, Execution
from live.ledger import DeploymentOnRecord, deployments_of
from live.reconcile import RefusedError, recorded_sessions
from live.record import Entry, RecordError, read_record
from live.run import ROOT
from live.schedule import LISTINGS
from pipeline.gates.runner import Outcome
from pipeline.ledger.canonical import JSONValue, payload_hash
from pipeline.ledger.store import set_workspace
from pipeline.outputs import OutputStore, OutputStoreError
from pipeline.runs import RunRecord, load_gate_results, load_run
from pipeline.spec.schema import FuturesUniverse, Spec

NY = ZoneInfo("America/New_York")
CONFIG_DIR = Path(__file__).resolve().parent / "monitor_config"
MONITOR_STREAM = 11  # the trial's seed stream for monitoring draws (gate 08 is 8, gate 09 is 9)
REPORTS = "monitoring"


class MonitorConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    version: int = Field(ge=1)
    note: str
    set_by_owner: bool
    n_paths: int = Field(ge=100)
    lower_percentile: int = Field(ge=0, le=100)
    upper_percentile: int = Field(ge=0, le=100)
    alert_after_sessions: int = Field(ge=1)

    @model_validator(mode="after")
    def _ordered(self) -> "MonitorConfig":
        if self.lower_percentile >= self.upper_percentile:
            raise ValueError("the lower percentile must be below the upper")
        return self

    @property
    def hash(self) -> str:
        return payload_hash(self.model_dump(mode="json"))


def load_monitor_config(version: int, directory: Path = CONFIG_DIR) -> MonitorConfig:
    """Load one version. Raises if the file is missing, malformed or numbered wrongly."""
    config = MonitorConfig.model_validate_json((directory / f"{version}.json").read_bytes())
    if config.version != version:
        raise ValueError(f"{version}.json declares version {config.version}")
    return config


@dataclass(frozen=True)
class LiveSession:
    day: date  # the New York trading date
    pnl: Decimal  # US dollars, after commissions
    executions: int


def _executions(entries: Sequence[Entry]) -> list[tuple[Execution, Decimal]]:
    """Each execution once, with its commission. A repeated execution must be identical;
    one with no commission report is an error, never a zero."""
    seen: dict[str, Execution] = {}
    for e in entries:
        if isinstance(e, Execution):
            if e.exec_id in seen and seen[e.exec_id] != e:
                raise RecordError(f"execution {e.exec_id} was reported twice, differently")
            seen[e.exec_id] = e
    paid: dict[str, Decimal] = {}
    for e in entries:
        if isinstance(e, Commission):
            if e.exec_id in paid and paid[e.exec_id] != e.amount:
                raise RecordError(f"execution {e.exec_id} has two different commissions")
            paid[e.exec_id] = e.amount
    missing = [x for x in seen if x not in paid]
    if missing:
        raise RecordError(f"{len(missing)} execution(s) have no commission report")
    return [(x, paid[x.exec_id]) for x in seen.values()]


def live_sessions(
    entries: Sequence[Entry], multiplier: Decimal, full: Sequence[date], *, running: bool
) -> tuple[list[LiveSession], date | None]:
    """The record's session P&L, and the session left out as in progress, if any.

    A session counts if it was recorded in full or has executions. Its executions must
    leave every contract flat; if they do not, that is an error, except on the record's
    last session while the deployment is still running, which is in progress. So is a
    last session not recorded in full while running."""
    by_day: dict[date, list[tuple[Execution, Decimal]]] = {}
    for x, fee in _executions(entries):
        by_day.setdefault(x.time.astimezone(NY).date(), []).append((x, fee))
    days = sorted(set(full) | set(by_day))
    if not days:
        return [], None
    last = days[-1]
    sessions: list[LiveSession] = []
    in_progress: date | None = None
    for day in days:
        done = by_day.get(day, [])
        held: dict[int, int] = {}
        for x, _ in done:
            held[x.contract.month] = held.get(x.contract.month, 0) + x.quantity
        flat = all(q == 0 for q in held.values())
        if running and day == last and (not flat or day not in full):
            in_progress = day
            continue
        if not flat:
            raise RecordError(f"a position was still open at the end of {day}")
        pnl = sum((-x.quantity * x.price * multiplier - fee for x, fee in done), Decimal(0))
        sessions.append(LiveSession(day, pnl, len(done)))
    return sessions, in_progress


@dataclass(frozen=True)
class Point:
    session: date
    live: Decimal  # cumulative P&L, US dollars
    low: float
    median: float
    high: float
    percentile: float  # share of paths strictly below the live value
    outside: str | None  # "below", "above" or None


@dataclass(frozen=True)
class Assessment:
    points: list[Point]
    outside_run: int  # the latest sessions in a row outside the range
    alert: bool


def assess(
    live: Sequence[LiveSession], development_pnl: np.ndarray, config: MonitorConfig,
    rng: np.random.Generator,
) -> Assessment:  # fmt: skip
    """Live cumulative P&L against resampled development paths of the same length."""
    if development_pnl.size < 2:
        raise ValueError("the trial has fewer than two development sessions")
    n = len(live)
    if n == 0:
        return Assessment([], 0, False)
    draws = development_pnl[rng.integers(0, development_pnl.size, size=(config.n_paths, n))]
    paths = np.cumsum(draws, axis=1)
    lows, medians, highs = np.percentile(
        paths, [config.lower_percentile, 50, config.upper_percentile], axis=0
    )
    points: list[Point] = []
    total = Decimal(0)
    for k, s in enumerate(live):
        total += s.pnl
        value = float(total)
        outside = "below" if value < lows[k] else "above" if value > highs[k] else None
        below = int(np.count_nonzero(paths[:, k] < value))
        points.append(Point(s.day, total, float(lows[k]), float(medians[k]), float(highs[k]),
                            below / config.n_paths, outside))  # fmt: skip
    run = 0
    for p in reversed(points):
        if p.outside is None:
            break
        run += 1
    return Assessment(points, run, run >= config.alert_after_sessions)


def development_pnl(result: JSONValue, cash: Decimal) -> np.ndarray:
    """Session P&L of the trial's stored equity, the first counted from the cash (as
    gate 08's ``session_pnl``)."""
    points = result.get("equity") if isinstance(result, dict) else None
    if not isinstance(points, list) or not all(isinstance(p, list) for p in points):
        raise ValueError("the trial's stored result has no equity")
    equity = np.array([float(Decimal(str(p[1]))) for p in points if isinstance(p, list)])
    return np.diff(np.concatenate([[float(cash)], equity]))


def _parameters_hash(parameters: Mapping[str, str], spec: Spec) -> str:
    """The deployment's parameters hash the trial would have (live/run.py's rule)."""
    if any(k not in parameters for k in spec.parameters):
        raise RefusedError("the trial lacks the strategy's parameters")
    return payload_hash({k: parameters[k] for k in spec.parameters})


def counted(
    found: dict[str, DeploymentOnRecord], code_hash: str, parameters: Mapping[str, str],
    spec: Spec, broker: str,
) -> tuple[list[str], dict[str, str]]:  # fmt: skip
    """The deployments that ran the trial's code and parameters on the broker and the
    spec's market, and why each other deployment of the strategy is not counted."""
    if not isinstance(spec.universe, FuturesUniverse):
        raise ValueError("not a futures spec")
    params = _parameters_hash(parameters, spec)
    ok: list[str] = []
    other: dict[str, str] = {}
    for d, on in found.items():
        if on.code_hash != code_hash:
            other[d] = "different code"
        elif on.started.get("parameters_hash") != params:
            other[d] = "different parameters"
        elif on.started.get("broker") != broker:
            other[d] = "a different broker"
        elif on.started.get("root") != spec.universe.root:
            other[d] = "a different market"
        else:
            ok.append(d)
    return ok, other


@dataclass(frozen=True)
class Trial:
    run: RunRecord
    result_hash: str
    gate_08_after_rejection: bool


def trial_on_record(db: Engine, workspace_id: str, run_id: str) -> Trial:
    """The trial, refused unless gate 08 ran on it and its result was kept."""
    with db.begin() as conn:
        set_workspace(conn, workspace_id)
        try:
            run = load_run(conn, workspace_id, run_id)
        except NoResultFound:
            raise LookupError(f"no trial {run_id} in workspace {workspace_id}") from None
        gates = {g.gate: g for g in load_gate_results(conn, workspace_id, run_id)}
        result_hash = conn.execute(text(
            "SELECT payload->>'result_hash' FROM run_closes WHERE workspace_id = :w AND run_id = :r"
        ), {"w": workspace_id, "r": run_id}).scalar()  # fmt: skip
    g08 = gates.get("08")
    if g08 is None or g08.result not in (Outcome.REPORTED, Outcome.PASS):
        raise RefusedError("gate 08 has not run on the trial, so it has no expected range")
    if not isinstance(result_hash, str):
        raise RefusedError("the trial's results were not kept")
    return Trial(run, result_hash, g08.after_rejection)


def _money(x: Decimal | float) -> str:
    return format(Decimal(str(x)).quantize(Decimal("0.01")), "f")


def report_json(
    trial: Trial, config: MonitorConfig, broker: str, deployments: list[str],
    not_counted: dict[str, str], sessions: list[LiveSession], in_progress: list[date],
    a: Assessment, made_at: datetime,
) -> dict[str, Any]:  # fmt: skip
    return {
        "made_at": made_at.isoformat(),
        "trial": trial.run.run_id,
        "strategy_id": trial.run.strategy_id,
        "gate_08_after_rejection": trial.gate_08_after_rejection,
        "broker": broker,
        "config_version": config.version,
        "config_hash": config.hash,
        "set_by_owner": config.set_by_owner,
        "percentiles": [config.lower_percentile, config.upper_percentile],
        "alert_after_sessions": config.alert_after_sessions,
        "deployments": deployments,
        "not_counted": not_counted,
        "in_progress": [d.isoformat() for d in in_progress],
        "sessions": [
            {
                "session": s.day.isoformat(),
                "pnl": _money(s.pnl),
                "executions": s.executions,
                "cumulative": _money(p.live),
                "low": _money(p.low),
                "median": _money(p.median),
                "high": _money(p.high),
                "percentile": round(p.percentile, 4),
                "outside": p.outside,
            }
            for s, p in zip(sessions, a.points, strict=True)
        ],
        "outside_run": a.outside_run,
        "alert": a.alert,
    }


@dataclass(frozen=True)
class Monitoring:
    sessions: int
    in_progress: int
    assessment: Assessment
    report: Path


def monitor(
    db: Engine, workspace_id: str, trial_id: str, *, spec: Spec, outputs: OutputStore,
    config: MonitorConfig, broker: str = "ibkr-paper", root: Path = ROOT,
    alert: Callable[[str], None], clock: Callable[[], datetime],
) -> Monitoring:  # fmt: skip
    """Measure every counted deployment of the trial's strategy against its range."""
    if not isinstance(spec.universe, FuturesUniverse):
        raise ValueError("not a futures spec")
    trial = trial_on_record(db, workspace_id, trial_id)
    if "cash" not in trial.run.parameters:
        raise RefusedError("the trial does not state its cash")
    dev = development_pnl(outputs.get(workspace_id, trial_id, trial.result_hash),
                          Decimal(trial.run.parameters["cash"]))  # fmt: skip
    found = deployments_of(db, workspace_id, trial.run.strategy_id)
    ids, not_counted = counted(found, trial.run.code_hash, trial.run.parameters, spec, broker)
    multiplier = Decimal(LISTINGS[spec.universe.root].multiplier)
    sessions: list[LiveSession] = []
    in_progress: list[date] = []
    for d in ids:
        record = read_record(root / d)
        try:
            _, full, _ = recorded_sessions(record.entries, spec)
        except RefusedError:
            full = []  # no bars: only executions can make a session
        got, open_day = live_sessions(record.entries, multiplier, full,
                                      running=not found[d].stopped)  # fmt: skip
        sessions += got
        in_progress += [open_day] if open_day else []
    days = [s.day for s in sessions]
    if len(set(days)) != len(days):
        raise RefusedError("two deployments cover the same session")
    sessions.sort(key=lambda s: s.day)
    rng = np.random.default_rng([trial.run.seed, MONITOR_STREAM])
    a = assess(sessions, dev, config, rng)
    folder = root / REPORTS / trial_id
    folder.mkdir(parents=True, exist_ok=True)
    report = folder / "report.json"
    body = report_json(trial, config, broker, ids, not_counted, sessions, in_progress, a, clock())
    report.write_text(json.dumps(body, indent=1) + "\n")
    if a.alert:
        alert(f"Gate 11: strategy {trial.run.strategy_id} has been outside its expected range "
              f"for {a.outside_run} sessions.")  # fmt: skip
    return Monitoring(len(sessions), len(in_progress), a, report)


def main(argv: Sequence[str] | None = None) -> int:
    from live.exit_check import trial_spec
    from live.run import windows_alert
    from pipeline.futures_trial import local_engines, local_outputs
    from pipeline.owner_db import OWNER_OUTPUTS_BUCKET

    parser = argparse.ArgumentParser(prog="live.monitor", description=__doc__.split("\n")[0])
    parser.add_argument("--database", required=True)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--trial", required=True)
    parser.add_argument("--broker", default="ibkr-paper")
    parser.add_argument("--config", type=int, default=1)
    args = parser.parse_args(argv)
    _, app = local_engines(args.database)
    try:
        spec = trial_spec(app, args.workspace, args.trial)
        m = monitor(app, args.workspace, args.trial, spec=spec,
                    outputs=local_outputs(OWNER_OUTPUTS_BUCKET),
                    config=load_monitor_config(args.config), broker=args.broker,
                    alert=windows_alert, clock=lambda: datetime.now(UTC))  # fmt: skip
    except (RefusedError, LookupError, OutputStoreError) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    a = m.assessment
    status = "too few sessions" if not a.points else (
        "inside the range" if a.points[-1].outside is None
        else f"{a.points[-1].outside} the range for {a.outside_run} session(s)")  # fmt: skip
    print(f"{m.sessions} session(s) counted, {m.in_progress} in progress: {status}"
          f"{'; ALERT sent' if a.alert else ''}")  # fmt: skip
    print(f"report: {m.report}")
    return 1 if a.alert else 0


if __name__ == "__main__":
    raise SystemExit(main())
