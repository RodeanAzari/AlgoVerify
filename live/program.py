"""The hand-over program's entry point (A4 step 5; decision 0063).

AlgoVerify never runs this against a real-money account (rule 16). ``make handover``
copies it, with the trading files it imports, into a folder the owner runs on their own
IB Gateway:

    python run.py [--host 127.0.0.1] [--port 4001] [--client-id 21] [--check]

The folder's ``plan.json`` holds what was fixed at hand-over: the strategy's parameters,
the contract to trade each session and the sessions to skip (a year, from the exchange
calendar), and the owner's risk limits. The program:

1. Refuses to start before the schedule begins, within 14 days of its end (build the
   program again), or while a ``KILL`` file is in the folder.
2. Reads the accounts IB Gateway is logged in to. A paper login (DU...) starts at once.
   A live login starts only for a single account, after the owner types its id.
3. Runs the same runner, guard and strategy as paper trading, writing every event to
   ``runs/<start time>-<paper|live>/events.jsonl`` in the folder. Creating a file named
   ``KILL`` in the folder (empty, or holding a UTC time) stops it: no new position,
   open orders cancelled, positions closed.

``--check`` reads the plan and the dates and connects to nothing.
"""

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from live.broker import PAPER_PREFIX, Broker, is_paper
from live.config import RiskLimits
from live.guard import Guard
from live.nq_opening_range import OpeningRange
from live.record import Recorder
from live.runner import Market, Outcome, Runner

NY = ZoneInfo("America/New_York")
PLAN = "plan.json"
KILL = "KILL"
RUNS = "runs"
PLAN_FORMAT = 1
MIN_DAYS_LEFT = 14


class RefusedError(RuntimeError):
    """The program will not start as things stand; nothing was sent."""


@dataclass(frozen=True)
class ProgramPlan:
    strategy_id: str
    trial: str
    root: str
    tick: Decimal
    multiplier: Decimal
    range_minutes: int
    risk: RiskLimits
    held: dict[date, int]  # session -> contract month, e.g. 202703
    skip: set[date]  # sessions not traded: early closes
    start: date
    end: date


def plan_json(p: ProgramPlan) -> dict[str, Any]:
    return {
        "format": PLAN_FORMAT,
        "strategy_id": p.strategy_id,
        "trial": p.trial,
        "root": p.root,
        "tick": str(p.tick),
        "multiplier": str(p.multiplier),
        "range_minutes": p.range_minutes,
        "risk": p.risk.model_dump(mode="json"),
        "schedule": {
            "start": p.start.isoformat(),
            "end": p.end.isoformat(),
            "held": {d.isoformat(): m for d, m in sorted(p.held.items())},
            "skip": sorted(d.isoformat() for d in p.skip),
        },
    }


def load_plan(path: Path) -> ProgramPlan:
    """Read ``plan.json``. Raises RefusedError if it is not one this program reads."""
    try:
        body = json.loads(path.read_text())
        if body["format"] != PLAN_FORMAT:
            raise RefusedError(f"{path.name} is format {body['format']}, not {PLAN_FORMAT}")
        s = body["schedule"]
        plan = ProgramPlan(
            strategy_id=str(body["strategy_id"]), trial=str(body["trial"]),
            root=str(body["root"]), tick=Decimal(body["tick"]),
            multiplier=Decimal(body["multiplier"]), range_minutes=int(body["range_minutes"]),
            risk=RiskLimits.model_validate(body["risk"]),
            held={date.fromisoformat(d): int(m) for d, m in s["held"].items()},
            skip={date.fromisoformat(d) for d in s["skip"]},
            start=date.fromisoformat(s["start"]), end=date.fromisoformat(s["end"]),
        )  # fmt: skip
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RefusedError(f"cannot read {path.name} ({type(exc).__name__})") from None
    if not plan.held or min(plan.held) < plan.start or max(plan.held) > plan.end:
        raise RefusedError(f"{path.name}'s schedule does not fit its dates")
    return plan


def check_dates(plan: ProgramPlan, today: date) -> None:
    if today < plan.start:
        raise RefusedError(f"the schedule starts {plan.start}")
    if today > plan.end - timedelta(days=MIN_DAYS_LEFT):
        raise RefusedError(f"the schedule ends {plan.end}: build the program again")


def account_kind(accounts: Sequence[str], ask: Callable[[str], str]) -> str:
    """'paper' or 'live'. A live login must be one account, confirmed by typing its id."""
    if not accounts:
        raise RefusedError("IB Gateway reported no account")
    if is_paper(accounts):
        return "paper"
    if any(a.startswith(PAPER_PREFIX) for a in accounts):
        raise RefusedError("the login mixes paper and live accounts")
    if len(accounts) != 1:
        raise RefusedError("the login manages more than one live account")
    typed = ask(f"LIVE account {accounts[0]}: real money. Type its id to trade it: ")
    if typed.strip() != accounts[0]:
        raise RefusedError("the live account was not confirmed")
    return "live"


def run(
    plan: ProgramPlan, *, broker: Broker, accounts: Sequence[str], ask: Callable[[str], str],
    folder: Path, clock: Callable[[], datetime], alert: Callable[[str], None],
) -> tuple[Outcome, Path]:  # fmt: skip
    """Check, then run one deployment. Returns how it ended and its record's folder."""
    started = clock()
    check_dates(plan, started.astimezone(NY).date())
    kill = folder / KILL
    if kill.exists():
        raise RefusedError(f"remove {KILL} from the folder first")
    kind = account_kind(accounts, ask)
    run_id = f"{started.astimezone(UTC):%Y%m%dT%H%M%SZ}-{kind}"
    out = folder / RUNS / run_id
    out.mkdir(parents=True)
    recorder = Recorder(out)
    try:
        runner = Runner(
            deployment_id=run_id, broker=broker,
            strategy=OpeningRange(plan.root, plan.held, plan.skip, plan.range_minutes),
            guard=Guard(plan.risk), recorder=recorder,
            market=Market(plan.root, plan.tick, plan.multiplier), clock=clock,
            kill_file=kill, alert=alert,
        )  # fmt: skip
        return runner.run(), out
    finally:
        recorder.close()


def _alert(text: str) -> None:
    print(f"ALERT {datetime.now(UTC).isoformat()}: {text}", file=sys.stderr, flush=True)


def main(argv: Sequence[str] | None = None, folder: Path | None = None) -> int:
    parser = argparse.ArgumentParser(prog="run.py", description=__doc__.split("\n")[0])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=4001)  # IB Gateway's live port
    parser.add_argument("--client-id", type=int, default=21)
    parser.add_argument("--check", action="store_true", help="check the plan; connect to nothing")
    args = parser.parse_args(argv)
    here = folder or Path(__file__).resolve().parent.parent
    try:
        plan = load_plan(here / PLAN)
        check_dates(plan, datetime.now(NY).date())
    except RefusedError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    if args.check:
        r = plan.risk
        print(f"plan for {plan.strategy_id} (trial {plan.trial}): schedule {plan.start} to "
              f"{plan.end}; limits {r.max_position} contract(s), daily loss "
              f"${r.max_daily_loss}, {r.max_open_orders} open order(s)")  # fmt: skip
        return 0
    from live.ibkr import IBKRBroker

    broker = IBKRBroker.connect(args.host, args.port, args.client_id)
    try:
        outcome, out = run(plan, broker=broker, accounts=broker.ib.managedAccounts(), ask=input,
                           folder=here, clock=lambda: datetime.now(UTC), alert=_alert)  # fmt: skip
    except RefusedError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    finally:
        broker.ib.disconnect()
    print(f"ended: {outcome.reason.value}, {outcome.fills} fill(s)"
          + (f", error {outcome.error}" if outcome.error else "") + f"; record {out}")  # fmt: skip
    return 0 if outcome.error is None else 1


if __name__ == "__main__":
    raise SystemExit(main())
