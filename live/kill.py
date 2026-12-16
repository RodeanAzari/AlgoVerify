"""The kill switch: stop every running deployment with one command (docs/12-owner-first.md;
decision 0051).

    uv run python -m live.kill --database algoverify_owner --workspace <id> [--root runs/live]

1. Write ``control/kill`` with the time now into every deployment marked running under
   the root. Each guard sees it within a second (the IBKR runner, live/runner.py) or on
   its next data slice (LEAN, live/lean/algoverify_guard.py), cancels its orders, closes
   its positions and quits once flat.
2. Record ``kill_switch`` in the ledger, naming the deployments it reached. The files
   are written first: stopping trading matters more than the record, and a failed
   record is reported loudly.
3. Wait for each to stop. Any still running after the wait has its LEAN container
   stopped, if it has one, and the command says plainly that its positions may still be
   open at the broker.
"""

import argparse
import os
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import Engine

from live.ledger import record_kill_switch
from live.simulated import CONTROL, LABEL, RUNNING

ROOT = Path(__file__).resolve().parents[1] / "runs" / "live"
WAIT_SECONDS = 180  # LEAN checks once a minute of data; two minutes plus margin


def running(root: Path) -> list[str]:
    """The deployments under ``root`` marked running."""
    return sorted(p.parent.name for p in root.glob(f"*/{RUNNING}"))


def write_kill_files(root: Path, now: datetime) -> list[str]:
    """Step 1. Returns the deployments reached."""
    if now.utcoffset() is None:
        raise ValueError("the kill time must be timezone-aware")
    reached = running(root)
    for deployment_id in reached:
        control = root / deployment_id / CONTROL
        partial = control / "kill.partial"
        partial.write_text(now.astimezone(UTC).isoformat() + "\n")
        os.replace(partial, control / "kill")  # the guard never reads half a file
    return reached


def send_kill(
    db: Engine, workspace_id: str, root: Path, clock: Callable[[], datetime]
) -> list[str]:
    """Steps 1 and 2. Returns the deployments reached."""
    now = clock()
    reached = write_kill_files(root, now)
    record_kill_switch(db, workspace_id, reached, now, clock)
    return reached


def await_stopped(
    root: Path, deployment_ids: Sequence[str], *, wait_seconds: float,
    monotonic: Callable[[], float], sleep: Callable[[float], None],
    stop_container: Callable[[str], None],
) -> list[str]:  # fmt: skip
    """Step 3. Returns the deployments whose containers had to be stopped."""
    deadline = monotonic() + wait_seconds
    left = [d for d in deployment_ids if (root / d / RUNNING).exists()]
    while left and monotonic() < deadline:
        sleep(1)
        left = [d for d in left if (root / d / RUNNING).exists()]
    for deployment_id in left:
        stop_container(deployment_id)
    return left


def _docker_stop(deployment_id: str) -> None:
    ids = subprocess.run(  # noqa: S603 (fixed argument list)
        ["docker", "ps", "-q", "--filter", f"label={LABEL}={deployment_id}"],  # noqa: S607
        capture_output=True, text=True, check=True,
    ).stdout.split()  # fmt: skip
    if ids:
        subprocess.run(["docker", "stop", *ids], check=True)  # noqa: S603, S607


def main(argv: Sequence[str] | None = None) -> int:
    from pipeline.futures_trial import local_engines

    parser = argparse.ArgumentParser(prog="live.kill", description=__doc__.split("\n")[0])
    parser.add_argument("--database", required=True)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    now = datetime.now(UTC)
    reached = write_kill_files(args.root, now)
    print(f"kill sent to {len(reached)} deployment(s): {', '.join(reached) or 'none'}")
    status = 0
    try:
        _, app = local_engines(args.database)
        record_kill_switch(app, args.workspace, reached, now, lambda: datetime.now(UTC))
    except Exception as exc:  # noqa: BLE001 (any failure: the kill must still be awaited)
        print(f"THE LEDGER RECORD FAILED ({type(exc).__name__}): record this kill by hand.",
              file=sys.stderr)  # fmt: skip
        status = 1
    forced = await_stopped(args.root, reached, wait_seconds=WAIT_SECONDS,
                           monotonic=time.monotonic, sleep=time.sleep,
                           stop_container=_docker_stop)  # fmt: skip
    if forced:
        print(f"NOT STOPPED BY THE GUARD: {', '.join(forced)} (LEAN containers stopped). Their "
              "positions may still be open at the broker: check and close them there.",
              file=sys.stderr)  # fmt: skip
        status = 1
    return status


if __name__ == "__main__":
    raise SystemExit(main())
