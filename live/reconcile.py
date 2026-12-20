"""Reconciliation: a deployment's fills against a LEAN rerun over the bars it recorded
(gate 11; A4 step 3; decision 0055).

    uv run python -m live.reconcile --database algoverify_owner --workspace <id> \\
        --deployment <deployment id>

The live version (``live/nq_opening_range.py``) and the LEAN version
(``engine/algorithms/nq_opening_range``) saw the same minute bars, so they should make
the same decisions. Each order the runner asked for is paired with the rerun's fill: the
fill is due at the end of the contract's first recorded bar starting at or after the
minute of the request (decision 0054's rule). Pairs, misses and extras are listed with
the reason the record gives, when it gives one; what is left is unexplained.

Prices and trades stay in the report beside the record, on this machine (CLAUDE.md
rule 9). The command prints counts and the report's path only.
"""

import argparse
import bisect
import json
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
from sqlalchemy import Engine

from engine.futures_reference import early_closes
from engine.lean_futures import LEAN_FUTURES, write_lean_futures
from engine.runner import FUTURES_CME_MOUNT, LEAN_IMAGE, RunOutput, run_backtest
from live.bars import MinuteBar
from live.broker import Execution
from live.ledger import DeploymentOnRecord, deployment_on_record, record_reconciliation
from live.record import (
    FILE,
    Entry,
    OrderNotSent,
    OrderPlaced,
    OrderRefused,
    OrderRequest,
    Record,
    RecordError,
    Stopping,
    read_record,
)
from live.run import ALGORITHM, ROOT
from live.schedule import LISTINGS, calendar_tables
from pipeline.futures_trial import CASH, MARGIN, opening_range_parameters, opening_range_spec
from pipeline.gates.futures import roll_rule
from pipeline.ledger.canonical import JSONValue, payload_hash, sha256_hex
from pipeline.marketdata.futures import FuturesTables
from pipeline.marketdata.rolls import roll_schedule
from pipeline.runs import hash_code
from pipeline.spec.schema import FuturesUniverse, Spec

NY = ZoneInfo("America/New_York")
RANGE_OPEN, CLOSE_OUT = time(9, 30), time(15, 45)
MINUTE = timedelta(minutes=1)
REPORTS = "reconciliation"
_MONTH_CODES = {"F": 1, "G": 2, "H": 3, "J": 4, "K": 5, "M": 6,
                "N": 7, "Q": 8, "U": 9, "V": 10, "X": 11, "Z": 12}  # fmt: skip
# LEAN's symbol value: root, expiry day, month code, year, e.g. NQ15H24 (seen in its output).
_CONTRACT = re.compile(r"[A-Z]+\d{2}([FGHJKMNQUVXZ])(\d{2})")


class RefusedError(RuntimeError):
    """The deployment cannot be reconciled as it stands; nothing was written."""


@dataclass(frozen=True)
class RerunFill:
    time: datetime  # UTC: the end of the bar it filled on
    month: int
    quantity: int
    price: Decimal


@dataclass(frozen=True)
class LiveOrder:
    ref: str
    requested: datetime
    month: int
    quantity: int  # asked for
    filled: int  # the executions, signed
    price: Decimal | None  # their average price; None when nothing filled
    due: datetime | None  # when the rerun would fill it; None when no bar came after


@dataclass(frozen=True)
class Matched:
    order: LiveOrder
    rerun: RerunFill
    ticks: Decimal  # live minus rerun, in ticks, positive when the live fill was worse


@dataclass(frozen=True)
class Missed:
    rerun: RerunFill
    why: str | None


@dataclass(frozen=True)
class Extra:
    order: LiveOrder
    why: str | None


@dataclass(frozen=True)
class Reconciliation:
    sessions: tuple[date, ...]  # rerun
    not_rerun: tuple[date, ...]  # recorded, but cut short
    matched: tuple[Matched, ...]
    missed: tuple[Missed, ...]
    extra: tuple[Extra, ...]
    unfilled: tuple[LiveOrder, ...]  # asked for, nothing filled
    partial_end: bool

    @property
    def unexplained(self) -> int:
        return sum(m.why is None for m in self.missed) + sum(e.why is None for e in self.extra)


def recorded_bars(entries: Sequence[Entry], root: str) -> pd.DataFrame:
    """Every minute bar the strategy saw, live or rebuilt, in the snapshot's form."""
    bars = [e for e in entries if isinstance(e, MinuteBar) and e.root == root]
    frame = pd.DataFrame({
        "root": pd.Series([b.root for b in bars], dtype="str"),
        "month": pd.Series([b.month for b in bars], dtype="int64"),
        "time": pd.Series(pd.DatetimeIndex([b.time for b in bars], tz=UTC).as_unit("ns")),
        **{k: pd.Series([getattr(b, k) for b in bars], dtype="int64")
           for k in ("open", "high", "low", "close", "volume")},
    })  # fmt: skip
    if frame.duplicated(["month", "time"]).any():
        raise RecordError("the record holds the same minute twice")
    return frame.sort_values(["month", "time"], ignore_index=True)


def _ny(day: date, at: time) -> pd.Timestamp:
    return pd.Timestamp(datetime.combine(day, at, NY)).tz_convert(UTC)


def split_sessions(
    tables: FuturesTables, root: str, held: dict[date, int]
) -> tuple[list[date], list[date]]:
    """The recorded sessions LEAN can rerun, and the rest: a session is rerun when its
    held contract has a recorded bar starting at or before 09:30 New York and one
    starting at or after 15:45. Early closes are neither: the strategy skips them."""
    bars = tables.bars[tables.bars["root"] == root]
    if bars.empty:
        return [], []
    calendar = str(tables.roots.set_index("root").loc[root, "calendar"])
    skipped = set(early_closes(tables, calendar))
    local = bars["time"].dt.tz_convert(NY)
    first, last = local.min().date(), local.max().date()
    rerun: list[date] = []
    cut: list[date] = []
    for day in sorted(d for d in held if first <= d <= last and d not in skipped):
        times = bars.loc[(bars["month"] == held[day]) & (local.dt.date == day), "time"]
        full = (times <= _ny(day, RANGE_OPEN)).any() and (times >= _ny(day, CLOSE_OUT)).any()
        (rerun if full else cut).append(day)
    return rerun, cut


def recorded_sessions(
    entries: Sequence[Entry], spec: Spec
) -> tuple[FuturesTables, list[date], list[date]]:
    """The calendar with the recorded bars, then ``split_sessions`` on the spec's roll.
    Raises RefusedError if the record holds no bars."""
    market = _spec_root(spec)
    bars = recorded_bars(entries, market)
    if bars.empty:
        raise RefusedError("the record holds no bars")
    local = bars["time"].dt.tz_convert(NY)
    tables = replace(calendar_tables(market, local.min().date(), local.max().date()), bars=bars)
    schedule = roll_schedule(tables, market, roll_rule(spec))
    held = {d.date(): int(m) for d, m in zip(schedule["date"], schedule["month"], strict=True)}
    return tables, *split_sessions(tables, market, held)


def _due(starts: dict[int, list[pd.Timestamp]], month: int, at: datetime) -> datetime | None:
    """The end of the contract's first bar starting at or after ``at``'s minute."""
    minute = pd.Timestamp(at).tz_convert(UTC).floor("min")
    times = starts.get(month, [])
    i = bisect.bisect_left(times, minute)
    return None if i == len(times) else (times[i] + MINUTE).to_pydatetime()


def live_orders(entries: Sequence[Entry], starts: dict[int, list[pd.Timestamp]]) -> list[LiveOrder]:
    ids = {e.ref: e.order_id for e in entries if isinstance(e, OrderPlaced)}
    fills: dict[int, list[Execution]] = {}
    for e in entries:
        if isinstance(e, Execution):
            fills.setdefault(e.order_id, []).append(e)
    orders = []
    for r in (e for e in entries if isinstance(e, OrderRequest)):
        done = fills.get(ids[r.ref], []) if r.ref in ids else []
        filled = sum(x.quantity for x in done)
        size = sum(abs(x.quantity) for x in done)
        price = sum((x.price * abs(x.quantity) for x in done), Decimal(0)) / size if done else None
        orders.append(LiveOrder(r.ref, r.time, r.contract.month, r.quantity, filled, price,
                                _due(starts, r.contract.month, r.time)))  # fmt: skip
    return orders


def compare(
    entries: Sequence[Entry], tables: FuturesTables, root: str, rerun: Sequence[RerunFill],
    *, sessions: Sequence[date], not_rerun: Sequence[date], tick: Decimal, partial_end: bool,
) -> Reconciliation:  # fmt: skip
    bars = tables.bars[tables.bars["root"] == root]
    starts = {int(m): sorted(bars.loc[bars["month"] == m, "time"]) for m in bars["month"].unique()}
    orders = live_orders(entries, starts)
    stopping = next((e.time for e in entries if isinstance(e, Stopping)), None)
    left = list(rerun)
    matched: list[Matched] = []
    extra: list[Extra] = []
    for o in orders:
        if o.filled == 0 or o.price is None:
            continue
        hit = next((f for f in left if (f.month, f.quantity, f.time) == (o.month, o.filled, o.due)),
                   None)  # fmt: skip
        if hit is None:
            extra.append(Extra(o, _why_extra(o, stopping, not_rerun)))
            continue
        left.remove(hit)
        side = 1 if o.filled > 0 else -1
        matched.append(Matched(o, hit, (o.price - hit.price) / tick * side))
    unfilled = [o for o in orders if o.filled == 0]
    missed = _closes_explained(
        [Missed(f, _why_missed(f, entries, starts, unfilled, stopping))
         for f in sorted(left, key=lambda f: f.time)]
    )  # fmt: skip
    return Reconciliation(tuple(sessions), tuple(not_rerun), tuple(matched), tuple(missed),
                          tuple(extra), tuple(unfilled), partial_end)  # fmt: skip


def _session(at: datetime) -> date:
    return at.astimezone(NY).date()


def _why_extra(o: LiveOrder, stopping: datetime | None, not_rerun: Sequence[date]) -> str | None:
    if _session(o.requested) in not_rerun:
        return "its session was not rerun"
    if stopping is not None and o.requested >= stopping:
        return "sent while the deployment was stopping"
    return None


def _why_missed(
    f: RerunFill, entries: Sequence[Entry], starts: dict[int, list[pd.Timestamp]],
    unfilled: Sequence[LiveOrder], stopping: datetime | None,
) -> str | None:  # fmt: skip
    def due(e: OrderNotSent | OrderRefused) -> bool:
        return (e.contract.month, e.quantity, _due(starts, e.contract.month, e.time)) == (
            f.month, f.quantity, f.time)  # fmt: skip

    if any(isinstance(e, OrderNotSent) and due(e) for e in entries):
        return "due before the deployment started (late start)"
    refused = next((e for e in entries if isinstance(e, OrderRefused) and due(e)), None)
    if refused is not None:
        return f"refused: {refused.reason}"
    if any((o.month, o.quantity, o.due) == (f.month, f.quantity, f.time) for o in unfilled):
        return "the live order did not fill"
    if stopping is not None and f.time - MINUTE >= stopping:
        return "after the deployment began stopping"
    return None


def _closes_explained(missed: list[Missed]) -> list[Missed]:
    """A rerun fill that closes a position opened by explained misses is explained too:
    the deployment never held that position, so it had nothing to close."""
    open_: dict[int, int] = {}  # month -> the explained misses' net position
    out = []
    for m in missed:
        f, held = m.rerun, open_.get(m.rerun.month, 0)
        if m.why is None and held and f.quantity * held < 0 and abs(f.quantity) <= abs(held):
            m = Missed(f, "closes a position the deployment did not open")
        if m.why is not None:
            open_[f.month] = held + f.quantity
        out.append(m)
    return out


def rerun_fills(output: RunOutput) -> list[RerunFill]:
    """LEAN's fills; the contract month is read from its symbol, e.g. NQ15H24."""
    fills = []
    for f in output.fills:
        found = _CONTRACT.fullmatch(f.symbol)
        if found is None:
            raise ValueError("a LEAN fill on a symbol that is not a futures contract")
        code, year = found.groups()
        when = datetime.fromisoformat(f.time_utc.replace("Z", "+00:00")).astimezone(UTC)
        fills.append(RerunFill(when, (2000 + int(year)) * 100 + _MONTH_CODES[code],
                               int(f.quantity), f.price))  # fmt: skip
    return fills


def report_json(r: Reconciliation) -> dict[str, Any]:
    def order(o: LiveOrder) -> dict[str, Any]:
        return {"requested": o.requested.isoformat(), "month": o.month, "quantity": o.quantity,
                "filled": o.filled, "price": None if o.price is None else str(o.price),
                "due": None if o.due is None else o.due.isoformat()}  # fmt: skip

    def fill(f: RerunFill) -> dict[str, Any]:
        return {"time": f.time.isoformat(), "month": f.month, "quantity": f.quantity,
                "price": str(f.price)}  # fmt: skip

    return {
        "sessions": [d.isoformat() for d in r.sessions],
        "not_rerun": [d.isoformat() for d in r.not_rerun],
        "counts": {
            "matched": len(r.matched),
            "missed": len(r.missed),
            "extra": len(r.extra),
            "unfilled": len(r.unfilled),
            "unexplained": r.unexplained,
        },
        "matched": [
            {"live": order(m.order), "rerun": fill(m.rerun), "ticks": str(m.ticks)}
            for m in r.matched
        ],
        "missed": [{"rerun": fill(m.rerun), "why": m.why} for m in r.missed],
        "extra": [{"live": order(e.order), "why": e.why} for e in r.extra],
        "unfilled": [order(o) for o in r.unfilled],
        "partial_end": r.partial_end,
    }


def _spec_root(spec: Spec) -> str:
    if not isinstance(spec.universe, FuturesUniverse):
        raise ValueError("not a futures spec")
    return spec.universe.root


def market_spec(root: object) -> Spec:
    """The opening-range spec on the market a trial or deployment recorded, NQ or MNQ."""
    if not isinstance(root, str) or root not in LISTINGS:
        raise RefusedError(f"live trading knows no market {root!r}")
    return opening_range_spec(root)


def check(on_record: DeploymentOnRecord, spec: Spec, algorithm: Path) -> None:
    """Refuse a deployment still running, one on another market, or one whose code or
    parameters have changed."""
    if not on_record.stopped:
        raise RefusedError("the deployment has not stopped")
    if on_record.started.get("root") != _spec_root(spec):
        raise RefusedError(f"the deployment traded {on_record.started.get('root')!r}, "
                           f"not {_spec_root(spec)}")  # fmt: skip
    if hash_code(algorithm) != on_record.code_hash:
        raise RefusedError("the LEAN algorithm has changed since the deployment ran")
    params = payload_hash({k: str(p.value) for k, p in spec.parameters.items()})
    if params != on_record.started.get("parameters_hash"):
        raise RefusedError("the strategy's parameters differ from the deployment's")


def rerun_parameters(
    tables: FuturesTables, spec: Spec, sessions: Sequence[date], cut: Sequence[date]
) -> dict[str, str]:
    """The algorithm's parameters as its trials have them, from the first session rerun
    to the last; sessions cut short between them are skipped, as early closes are."""
    root = _spec_root(spec)
    parameters = opening_range_parameters(tables, spec, start=sessions[0], end=sessions[-1],
                                          cash=CASH, margin=MARGIN, lean_future=root)  # fmt: skip
    skip = {d for d in parameters["skip"].split(",") if d}
    skip |= {d.isoformat() for d in cut if sessions[0] <= d <= sessions[-1]}
    parameters["skip"] = ",".join(sorted(skip))
    return parameters


# (bars, parameters, the algorithm's folder, a new work folder) -> LEAN's output
Rerun = Callable[[FuturesTables, dict[str, str], Path, Path], RunOutput]


def lean_rerun(
    tables: FuturesTables, parameters: dict[str, str], algorithm: Path, work: Path
) -> RunOutput:
    root = parameters["root"]
    data = write_lean_futures(tables, root, LEAN_FUTURES[root], work / "data", margin=MARGIN)
    return run_backtest(lean_data=data, algorithm=algorithm, parameters=parameters,
                        work=work / "lean", data_mount=FUTURES_CME_MOUNT)  # fmt: skip


def reconcile(
    db: Engine, workspace_id: str, deployment_id: str, *, spec: Spec, root: Path = ROOT,
    algorithm: Path = ALGORITHM, rerun: Rerun = lean_rerun, clock: Callable[[], datetime],
) -> tuple[Reconciliation, Path]:  # fmt: skip
    """Check, record, rerun and compare one deployment. Returns the result and the
    report's path."""
    on_record = deployment_on_record(db, workspace_id, deployment_id)
    check(on_record, spec, algorithm)
    folder = root / deployment_id
    record: Record = read_record(folder)
    market = _spec_root(spec)
    tables, sessions, cut = recorded_sessions(record.entries, spec)
    if not sessions:
        raise RefusedError("no session was recorded from 09:30 to 15:45")
    parameters = rerun_parameters(tables, spec, sessions, cut)
    payload: dict[str, JSONValue] = {
        "deployment_id": deployment_id,
        "record_sha256": sha256_hex((folder / FILE).read_bytes()),
        "sessions": [d.isoformat() for d in sessions],
        "not_rerun": [d.isoformat() for d in cut],
        "parameters_hash": on_record.started["parameters_hash"],
    }
    entry = record_reconciliation(db, workspace_id, on_record, payload, LEAN_IMAGE, clock)
    work = folder / REPORTS / str(entry.seq)
    work.mkdir(parents=True)
    output = rerun(tables, parameters, algorithm, work)  # the folder whose hash was checked
    result = compare(record.entries, tables, market, rerun_fills(output), sessions=sessions,
                     not_rerun=cut, tick=Decimal(LISTINGS[market].tick_size),
                     partial_end=record.partial_end)  # fmt: skip
    report = work / "report.json"
    report.write_text(json.dumps(report_json(result), indent=1) + "\n")
    return result, report


def main(argv: Sequence[str] | None = None) -> int:
    from pipeline.futures_trial import local_engines

    parser = argparse.ArgumentParser(prog="live.reconcile", description=__doc__.split("\n")[0])
    parser.add_argument("--database", required=True)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--deployment", required=True)
    args = parser.parse_args(argv)
    _, app = local_engines(args.database)
    try:
        traded = deployment_on_record(app, args.workspace, args.deployment).started.get("root")
        result, report = reconcile(app, args.workspace, args.deployment,
                                   spec=market_spec(traded),
                                   clock=lambda: datetime.now(UTC))  # fmt: skip
    except (RefusedError, LookupError) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    print(f"sessions rerun {len(result.sessions)}, not rerun {len(result.not_rerun)}; "
          f"matched {len(result.matched)}, missed {len(result.missed)}, "
          f"extra {len(result.extra)}, unfilled {len(result.unfilled)}; "
          f"UNEXPLAINED {result.unexplained}")  # fmt: skip
    print(f"report: {report}")
    return 0 if result.unexplained == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
