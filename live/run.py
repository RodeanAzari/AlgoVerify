"""Paper trading on IBKR: one deployment of the opening-range strategy's live version, on
NQ or MNQ (docs/12-owner-first.md, "Paper and live trading"; decisions 0052, 0071).

    uv run python -m live.run --database algoverify_owner --workspace <id> \\
        --strategy-id <id> --market MNQ --config 1 [--host 127.0.0.1] [--port 4002] \\
        [--client-id 11]

``--market`` has no default: NQ is ten times MNQ's size, so the contract is always named.

IB Gateway runs on Windows, logged in by hand, with its API enabled. The command:

1. Connects and reads the account. AlgoVerify trades paper accounts only, whatever the
   config (owner, 17 Dec; decision 0057); IBKR's paper accounts are named DU..., so
   anything else is refused before anything is recorded.
2. Records ``deployment_started`` (CLAUDE.md rule 1), then marks the deployment running
   under ``runs/live/<id>/`` so ``python -m live.kill`` reaches it.
3. Runs it (``live/runner.py``) until it stops; records ``deployment_stopped`` with the
   reason, the number of fills and an error's name; clears the mark.

Alerts (connection lost, stopping, errors) go to stderr and, from WSL, to a Windows
desktop notification. They carry no strategy content (rule 9).

The record, ``runs/live/<id>/events.jsonl``, stays on this machine.
"""

import argparse
import os
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from importlib.metadata import version
from pathlib import Path
from uuid import uuid4

from sqlalchemy import Engine

from live.broker import Broker, is_paper
from live.config import LiveConfig, load_live_config
from live.guard import Guard
from live.ledger import Deployment, record_started, record_stopped
from live.nq_opening_range import OpeningRange
from live.record import Recorder
from live.runner import Market, Outcome, Runner
from live.schedule import LISTINGS, live_schedule
from live.simulated import CONTROL, RUNNING
from live.stop import StopReason
from pipeline.ledger.canonical import payload_hash, sha256_hex
from pipeline.marketdata.rolls import SessionsBeforeLastTrade
from pipeline.runs import hash_code
from pipeline.spec.schema import FuturesUniverse, SessionsBeforeLastTradeRoll, Spec

LIVE = Path(__file__).resolve().parent
ROOT = LIVE.parent / "runs" / "live"
ALGORITHM = LIVE.parent / "engine" / "algorithms" / "nq_opening_range"  # the tested version
# The files that decide and send orders; their hash is recorded with each deployment.
TRADING_FILES = ("nq_opening_range.py", "runner.py", "guard.py", "bars.py", "broker.py",
                 "ibkr.py", "schedule.py", "record.py", "run.py", "stop.py")  # fmt: skip
SCHEDULE_DAYS = 60  # longer than any run between IBKR's weekly logins


class NotPaperError(RuntimeError):
    """AlgoVerify trades paper accounts only (decision 0057)."""


@dataclass(frozen=True)
class Plan:
    strategy_id: str
    spec: Spec
    config: LiveConfig
    account_is_paper: bool


def live_code_hash() -> str:
    return payload_hash({name: sha256_hex((LIVE / name).read_bytes()) for name in TRADING_FILES})


def opening_range(
    spec: Spec, today: date, days: int = SCHEDULE_DAYS
) -> tuple[OpeningRange, Market]:
    """The live version for ``spec``, scheduled from ``today`` for ``days``."""
    universe = spec.universe
    if not isinstance(universe, FuturesUniverse):
        raise ValueError("not a futures spec")
    if not isinstance(universe.roll, SessionsBeforeLastTradeRoll):
        raise ValueError("live trading supports the sessions-before-last-trade roll only")
    if set(spec.parameters) != {"range_minutes"}:
        raise ValueError("the opening-range strategy takes range_minutes only")
    rule = SessionsBeforeLastTrade(universe.roll.sessions)
    schedule = live_schedule(universe.root, today, today + timedelta(days=days), rule)
    minutes = int(spec.parameters["range_minutes"].value)
    listing = LISTINGS[universe.root]
    market = Market(universe.root, Decimal(listing.tick_size), Decimal(listing.multiplier))
    return OpeningRange(universe.root, schedule.held, schedule.skip, minutes), market


def deploy(
    db: Engine, workspace_id: str, plan: Plan, *, broker: Broker, strategy: OpeningRange,
    market: Market, root: Path, clock: Callable[[], datetime], alert: Callable[[str], None],
) -> Outcome:  # fmt: skip
    """Record, run and record the end of one deployment."""
    if not plan.account_is_paper:
        raise NotPaperError("not a paper account: AlgoVerify trades paper accounts only")
    deployment_id = uuid4().hex
    folder = root / deployment_id
    (folder / CONTROL).mkdir(parents=True)
    d = Deployment(
        deployment_id=deployment_id, strategy_id=plan.strategy_id,
        broker="ibkr-paper", code_hash=hash_code(ALGORITHM),
        guard_hash=sha256_hex((LIVE / "guard.py").read_bytes()),
        parameters_hash=payload_hash({k: str(p.value) for k, p in plan.spec.parameters.items()}),
        config=plan.config, engine_version=f"ib_async {version('ib_async')}",
        live_code_hash=live_code_hash(), root=market.root,
    )  # fmt: skip
    record_started(db, workspace_id, d, clock)
    (folder / RUNNING).touch()
    recorder = Recorder(folder)
    try:
        runner = Runner(deployment_id=deployment_id, broker=broker, strategy=strategy,
                        guard=Guard(plan.config.risk), recorder=recorder, market=market,
                        clock=clock, kill_file=folder / CONTROL / "kill", alert=alert)  # fmt: skip
        outcome = runner.run()
    except BaseException:  # a second Ctrl-C: quit now, but on the record
        record_stopped(db, workspace_id, d, StopReason.CANCELLED, clock)
        raise
    finally:
        recorder.close()
        (folder / RUNNING).unlink()
    record_stopped(db, workspace_id, d, outcome.reason, clock, fills=outcome.fills,
                   error=outcome.error)  # fmt: skip
    return outcome


_WINRT = "Windows.UI.Notifications, ContentType = WindowsRuntime"
_TOAST = f"""
$ErrorActionPreference = 'Stop'
$m = [Windows.UI.Notifications.ToastNotificationManager, {_WINRT}]
$t = $m::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$x = $t.GetElementsByTagName('text')
$x.Item(0).AppendChild($t.CreateTextNode('AlgoVerify')) | Out-Null
$x.Item(1).AppendChild($t.CreateTextNode($env:ALGOVERIFY_ALERT)) | Out-Null
$n = [Windows.UI.Notifications.ToastNotification]::new($t)
$app = '{{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}}\\WindowsPowerShell\\v1.0\\powershell.exe'
$m::CreateToastNotifier($app).Show($n)
"""


def windows_alert(text: str) -> None:
    """Print the alert, then show it as a Windows notification. The text goes in an
    environment variable, never into the script; WSLENV passes it to Windows (with no
    flag: "/u" would pass it only from Windows into WSL). A failed notification is reported on
    stderr; it does not stop the deployment."""
    print(f"ALERT {datetime.now(UTC).isoformat()}: {text}", file=sys.stderr, flush=True)
    env = {**os.environ, "ALGOVERIFY_ALERT": text,
           "WSLENV": f"{os.environ.get('WSLENV', '')}:ALGOVERIFY_ALERT".lstrip(":")}  # fmt: skip
    try:
        subprocess.run(  # noqa: S603 (fixed argument list, no shell)
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _TOAST],  # noqa: S607
            env=env, capture_output=True, timeout=30, check=True,
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"THE WINDOWS NOTIFICATION FAILED ({type(exc).__name__})", file=sys.stderr)


def main(argv: Sequence[str] | None = None) -> int:
    from live.ibkr import IBKRBroker
    from pipeline.futures_trial import local_engines, opening_range_spec

    parser = argparse.ArgumentParser(prog="live.run", description=__doc__.split("\n")[0])
    parser.add_argument("--database", required=True)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--strategy-id", required=True)
    parser.add_argument("--market", required=True, choices=sorted(LISTINGS))
    parser.add_argument("--config", type=int, required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=4002)  # IB Gateway's paper port
    parser.add_argument("--client-id", type=int, default=11)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)

    config = load_live_config(args.config)
    spec = opening_range_spec(args.market)
    strategy, market = opening_range(spec, datetime.now(UTC).date())
    _, app = local_engines(args.database)
    broker = IBKRBroker.connect(args.host, args.port, args.client_id)
    try:
        plan = Plan(args.strategy_id, spec, config, is_paper(broker.ib.managedAccounts()))
        outcome = deploy(app, args.workspace, plan, broker=broker, strategy=strategy,
                         market=market, root=args.root, clock=lambda: datetime.now(UTC),
                         alert=windows_alert)  # fmt: skip
    except NotPaperError as exc:
        print(f"REFUSED: {exc}.", file=sys.stderr)
        return 2
    finally:
        broker.ib.disconnect()
    print(f"deployment ended: {outcome.reason.value}, {outcome.fills} fill(s)"
          + (f", error {outcome.error}" if outcome.error else ""))  # fmt: skip
    return 0 if outcome.error is None else 1


if __name__ == "__main__":
    raise SystemExit(main())
