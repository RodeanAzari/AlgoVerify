"""A deployment on LEAN's simulated broker: the guard, the records and the kill switch
end to end, with no broker account (decision 0051).

A deployment is prepared, then run. ``prepare`` builds the guarded algorithm under
``<root>/<deployment id>/``, records ``deployment_started`` and marks the deployment
running (the file ``running``), so the kill switch can reach it from then on. ``run``
starts LEAN with ``<root>/<id>/control`` mounted read-only at ``/Control``, records
``deployment_stopped`` with the reason the guard gave, and clears the mark. The IBKR
connection will use the same two steps.

The engine's output is untrusted: only orders, their events and the guard's statistic
are read.
"""

import json
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from sqlalchemy import Engine

from engine.runner import (
    ALGORITHM_CLASS,
    LEAN_IMAGE,
    EngineError,
    Fill,
    Limits,
    docker_command,
    lean_config,
)
from live.config import LiveConfig
from live.deploy import GUARD, Broker, build_algorithm
from live.ledger import Deployment, record_started, record_stopped
from live.stop import StopReason
from pipeline.ledger.canonical import payload_hash, sha256_hex
from pipeline.runs import hash_code

RUNNING = "running"
CONTROL = "control"
LABEL = "algoverify.deployment"
_FILLED, _INVALID = 3, 7  # LEAN's OrderStatus
_GUARD_CODE = "Code: AlgoVerifyGuard - "  # how LEAN reports the guard's refusal


@dataclass(frozen=True)
class Prepared:
    deployment: Deployment
    folder: Path
    parameters: dict[str, str]


@dataclass(frozen=True)
class SimulatedResult:
    reason: StopReason
    fills: list[Fill]
    refused: list[str]  # the guard's reason for each order it refused


def prepare(
    db: Engine, workspace_id: str, *, root: Path, strategy_id: str, strategy: Path,
    parameters: dict[str, str], config: LiveConfig, clock: Callable[[], datetime],
) -> Prepared:  # fmt: skip
    """Build, record and mark a simulated deployment. The config's limits are the guard's;
    the strategy's parameters may not name them."""
    clash = sorted(k for k in parameters if k.startswith("risk_"))
    if clash:
        raise ValueError(f"the strategy's parameters may not set the guard's limits: {clash}")
    deployment_id = uuid4().hex
    folder = root / deployment_id
    folder.mkdir(parents=True)
    build_algorithm(strategy, folder / "algorithm", Broker.SIMULATED)
    (folder / CONTROL).mkdir()
    full = {**parameters, **config.risk.parameters()}
    deployment = Deployment(
        deployment_id=deployment_id, strategy_id=strategy_id, broker="simulated",
        code_hash=hash_code(strategy), guard_hash=sha256_hex(GUARD.read_bytes()),
        parameters_hash=payload_hash(dict(parameters)), config=config,
        engine_version=LEAN_IMAGE,
    )  # fmt: skip
    record_started(db, workspace_id, deployment, clock)
    (folder / RUNNING).touch()
    return Prepared(deployment, folder, full)


def run(
    db: Engine, workspace_id: str, prepared: Prepared, *, lean_data: Path, data_mount: str,
    clock: Callable[[], datetime], limits: Limits | None = None,
) -> SimulatedResult:  # fmt: skip
    """Run a prepared deployment to its end and record how it ended."""
    limits = limits or Limits()
    d, folder = prepared.deployment, prepared.folder
    try:
        results = folder / "results"
        results.mkdir()
        config = folder / "config.json"
        config.write_text(json.dumps(lean_config(prepared.parameters), indent=1, sort_keys=True))
        cmd = docker_command(
            data=lean_data.resolve(), algorithm=(folder / "algorithm").resolve(),
            config=config.resolve(), results=results.resolve(), limits=limits,
            data_mount=data_mount,
        )  # fmt: skip
        at = cmd.index(LEAN_IMAGE)
        cmd[at:at] = ["-v", f"{(folder / CONTROL).resolve()}:/Control:ro",
                      "--label", f"{LABEL}={d.deployment_id}"]  # fmt: skip
        try:
            proc = subprocess.run(  # noqa: S603 (fixed argument list, no shell)
                cmd, capture_output=True, text=True, timeout=limits.timeout_seconds,
                check=False,
            )  # fmt: skip
        except subprocess.TimeoutExpired as exc:
            raise EngineError(f"LEAN exceeded {limits.timeout_seconds}s") from exc
        (folder / "engine.log").write_text(proc.stdout + proc.stderr)
        if proc.returncode != 0:
            raise EngineError(f"LEAN exited with code {proc.returncode}")
        result = parse(results)
        _check_data(results)
    except Exception as exc:
        record_stopped(db, workspace_id, d, StopReason.ERROR, clock, error=type(exc).__name__)
        (folder / RUNNING).unlink()
        raise
    except BaseException:
        record_stopped(db, workspace_id, d, StopReason.CANCELLED, clock)
        (folder / RUNNING).unlink()
        raise
    record_stopped(db, workspace_id, d, result.reason, clock, fills=len(result.fills))
    (folder / RUNNING).unlink()
    return result


def parse(results: Path) -> SimulatedResult:
    """Fills, refusals and the stop reason from LEAN's output. Raises EngineError."""
    try:
        doc = json.loads((results / f"{ALGORITHM_CLASS}.json").read_text(), parse_float=Decimal)
        events = json.loads((results / f"{ALGORITHM_CLASS}-order-events.json").read_text())
        state = doc["state"]
        if state["RuntimeError"] or state["StackTrace"]:
            raise EngineError("the algorithm raised a runtime error")
        if state["Status"] != "Completed":
            raise EngineError("LEAN did not complete the run")
        guard = (doc.get("runtimeStatistics") or {}).get("guard")
        reason = StopReason.FINISHED if guard is None else StopReason(guard)
        orders = list(doc["orders"].values())
        fills = [
            Fill(order_id=int(o["id"]), symbol=str(o["symbol"]["value"]),
                 time_utc=str(o["lastFillTime"]), quantity=Decimal(o["quantity"]),
                 price=Decimal(str(e["fillPrice"])))
            for o in orders if o["status"] == _FILLED
            for e in events if e["orderId"] == o["id"] and e["status"] == "filled"
        ]  # fmt: skip
        if any(e["status"] == "partiallyFilled" for e in events):
            raise EngineError("a partial fill: not supported yet")
        if len(fills) != sum(o["status"] == _FILLED for o in orders):
            raise EngineError("a filled order without exactly one fill event")
        invalid = {int(o["id"]) for o in orders if o["status"] == _INVALID}
        messages = [str(e.get("message") or "") for e in events
                    if e["orderId"] in invalid and e["status"] == "invalid"]  # fmt: skip
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise EngineError("LEAN's output has an unexpected shape") from exc
    refused = [m.split(_GUARD_CODE, 1)[1] for m in messages if _GUARD_CODE in m]
    if len(refused) != len(invalid) or len(messages) != len(invalid):
        raise EngineError("an order was refused by something other than the guard")
    return SimulatedResult(reason, sorted(fills, key=lambda f: f.order_id), refused)


def _check_data(results: Path) -> None:
    """As engine.runner.parse_results: every data request served, and some data read."""
    reports = list(results.glob("data-monitor-report-*.json"))
    if len(reports) != 1:
        raise EngineError("LEAN wrote no single data monitor report")
    monitor = json.loads(reports[0].read_text())
    if monitor.get("failed-data-requests-count") != 0:
        raise EngineError("LEAN could not load some data it requested")
    if not monitor.get("succeeded-data-requests-count"):
        raise EngineError("the run read no data")
