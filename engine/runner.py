"""Run a LEAN backtest in a sandboxed container (docs/06-security-privacy.md, decision 0007).

The container has no network, a read-only root filesystem, every capability dropped,
no privilege escalation, a non-root user, and limits on CPU, memory, processes and
wall-clock time. Market data and the algorithm are mounted read-only; ``/Results`` is
the one writable directory. Plain containers are allowed for the owner's own code until
phase 5; stronger isolation is required before anyone else's code runs.

A run that cannot finish cleanly is an ``EngineError``, never a result (CLAUDE.md rule
5): a non-zero exit, a timeout, a missing result file, a run state other than
"Completed" or carrying a runtime error, any failed data request (LEAN otherwise
carries on without the data), or no data read at all (LEAN reports such a run as
"Completed").

The container output is untrusted. Only orders and the daily equity series are read
from it, through ``parse_results``.
"""

import json
import os
import subprocess
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

LEAN_IMAGE = (
    "quantconnect/lean@sha256:4103ef14c396709d036aac5ab7e90540f74ba210fc7b0dd026e30ea30bf4d18b"
)
ALGORITHM_CLASS = "Strategy"
_MAX_RESULT_BYTES = 50 * 1024 * 1024


class EngineError(RuntimeError):
    """The engine could not produce a trustworthy result."""


@dataclass(frozen=True)
class Limits:
    cpus: str = "2"
    memory: str = "4g"
    pids: int = 512
    tmp: str = "512m"
    timeout_seconds: int = 900


@dataclass(frozen=True)
class Fill:
    order_id: int
    symbol: str
    time_utc: str  # ISO 8601, as LEAN reports it
    quantity: Decimal
    price: Decimal


@dataclass(frozen=True)
class RunOutput:
    fills: list[Fill]
    equity: list[tuple[int, Decimal]]  # (unix seconds, closing equity)
    log: str


def lean_config(parameters: dict[str, str]) -> dict[str, Any]:
    return {
        "environment": "backtesting",
        "algorithm-type-name": ALGORITHM_CLASS,
        "algorithm-language": "Python",
        "algorithm-location": "/Algorithm/main.py",
        "data-folder": "/Lean/Data/",
        "results-destination-folder": "/Results",
        "object-store-root": "/tmp/storage",  # noqa: S108 (container-private tmpfs)
        "close-automatically": True,
        "parameters": parameters,
        "log-handler": "QuantConnect.Logging.CompositeLogHandler",
        "messaging-handler": "QuantConnect.Messaging.Messaging",
        "job-queue-handler": "QuantConnect.Queues.JobQueue",
        "api-handler": "QuantConnect.Api.Api",
        "map-file-provider": "QuantConnect.Data.Auxiliary.LocalDiskMapFileProvider",
        "factor-file-provider": "QuantConnect.Data.Auxiliary.LocalDiskFactorFileProvider",
        "data-provider": "QuantConnect.Lean.Engine.DataFeeds.DefaultDataProvider",
        "object-store": "QuantConnect.Lean.Engine.Storage.LocalObjectStore",
        "data-aggregator": "QuantConnect.Lean.Engine.DataFeeds.AggregationManager",
    }


def docker_command(
    *, data: Path, algorithm: Path, config: Path, results: Path, limits: Limits
) -> list[str]:
    """The sandboxed ``docker run`` command. Paths must be absolute."""
    uid = f"{os.getuid()}:{os.getgid()}"  # non-root; matches the owner of ``results``
    return [
        "docker", "run", "--rm",
        "--network", "none",
        "--read-only",
        "--tmpfs", f"/tmp:rw,size={limits.tmp}",  # noqa: S108 (container-private)
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges",
        "--cpus", limits.cpus,
        "--memory", limits.memory,
        "--pids-limit", str(limits.pids),
        "--user", uid,
        "-e", "HOME=/tmp",
        "-e", "PYTHONDONTWRITEBYTECODE=1",
        # Our data hides the licensed sample data that ships in the image.
        "-v", f"{data}:/Lean/Data/equity/usa:ro",
        "-v", f"{algorithm}:/Algorithm:ro",
        "-v", f"{config}:/Run/config.json:ro",
        "-v", f"{results}:/Results:rw",
        LEAN_IMAGE,
        "--config", "/Run/config.json",
    ]  # fmt: skip


def run_backtest(
    *,
    lean_data: Path,
    algorithm: Path,
    parameters: dict[str, str],
    work: Path,
    limits: Limits | None = None,
) -> RunOutput:
    """Run ``algorithm/main.py`` (class ``Strategy``) on ``lean_data`` inside the sandbox.

    ``lean_data`` is the ``equity/usa`` folder written by ``engine.lean_data``. ``work``
    must be a new, empty directory; it receives the config and LEAN's raw output.
    """
    limits = limits or Limits()
    work.mkdir(parents=True, exist_ok=False)
    results = work / "results"
    results.mkdir()
    config = work / "config.json"
    config.write_text(json.dumps(lean_config(parameters), indent=1, sort_keys=True))
    cmd = docker_command(
        data=lean_data.resolve(),
        algorithm=algorithm.resolve(),
        config=config.resolve(),
        results=results.resolve(),
        limits=limits,
    )
    try:
        proc = subprocess.run(  # noqa: S603 (fixed argument list, no shell)
            cmd, capture_output=True, text=True, timeout=limits.timeout_seconds, check=False
        )
    except subprocess.TimeoutExpired as exc:
        raise EngineError(f"LEAN exceeded {limits.timeout_seconds}s") from exc
    (work / "engine.log").write_text(proc.stdout + proc.stderr)
    if proc.returncode != 0:
        raise EngineError(f"LEAN exited with code {proc.returncode}; see {work / 'engine.log'}")
    return parse_results(results)


def parse_results(results: Path) -> RunOutput:
    """Read fills and daily equity from LEAN's output folder. Raises EngineError."""
    main = results / f"{ALGORITHM_CLASS}.json"
    if not main.is_file():
        raise EngineError("LEAN wrote no result file")
    if main.stat().st_size > _MAX_RESULT_BYTES:
        raise EngineError("LEAN result file exceeds the size limit")
    log_path = results / f"{ALGORITHM_CLASS}-log.txt"
    log = log_path.read_text() if log_path.is_file() else ""
    reports = list(results.glob("data-monitor-report-*.json"))
    if len(reports) != 1:
        raise EngineError("LEAN wrote no single data monitor report")
    monitor = json.loads(reports[0].read_text())
    if monitor.get("failed-data-requests-count") != 0:
        raise EngineError("LEAN could not load some data it requested")
    if not monitor.get("succeeded-data-requests-count"):
        raise EngineError("the backtest read no data")

    try:
        doc = json.loads(main.read_text(), parse_float=Decimal)
        state = doc["state"]
        # The message stays generic: a stack trace can contain strategy code (rule 9).
        if state["RuntimeError"] or state["StackTrace"]:
            raise EngineError("the algorithm raised a runtime error")
        if state["Status"] != "Completed":
            raise EngineError("LEAN did not complete the backtest")
        fills = [
            Fill(
                order_id=int(o["id"]),
                symbol=str(o["symbol"]["value"]),
                time_utc=str(o["lastFillTime"]),
                quantity=Decimal(o["quantity"]),
                price=Decimal(o["price"]),
            )
            for o in doc["orders"].values()
            if o["status"] == 3  # Filled
        ]
        series = doc["charts"]["Strategy Equity"]["series"]["Equity"]["values"]
        equity = [(int(v[0]), Decimal(v[4])) for v in series]  # [time, open, high, low, close]
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        raise EngineError("LEAN result file has an unexpected shape") from exc
    unfilled = [o["id"] for o in doc["orders"].values() if o["status"] != 3]
    if unfilled:
        raise EngineError(f"orders not filled: {unfilled}")
    return RunOutput(sorted(fills, key=lambda f: f.order_id), equity, log)
