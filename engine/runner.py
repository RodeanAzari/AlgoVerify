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
import re
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

LEAN_IMAGE = (
    "quantconnect/lean@sha256:4103ef14c396709d036aac5ab7e90540f74ba210fc7b0dd026e30ea30bf4d18b"
)
ALGORITHM_CLASS = "Strategy"
_MAX_RESULT_BYTES = 50 * 1024 * 1024
# The tag an algorithm cancels its own unfilled order with (decision 0054). Any other
# cancel, such as LEAN's own on an expired contract, is an unfilled order and an error.
STRATEGY_CANCEL = "cancelled by the strategy"
_NEW_YORK = ZoneInfo("America/New_York")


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
    # (unix seconds, equity): LEAN's samples from parse_results, or one close per
    # session after session_closes.
    equity: list[tuple[int, Decimal]]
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


EQUITY_MOUNT = "/Lean/Data/equity/usa"
FUTURES_CME_MOUNT = "/Lean/Data/future/cme"


def docker_command(
    *,
    data: Path,
    algorithm: Path,
    config: Path,
    results: Path,
    limits: Limits,
    data_mount: str = EQUITY_MOUNT,
) -> list[str]:
    """The sandboxed ``docker run`` command. Paths must be absolute. ``data`` is mounted
    read-only at ``data_mount``, over the image's own data for that market."""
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
        "-v", f"{data}:{data_mount}:ro",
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
    data_mount: str = EQUITY_MOUNT,
) -> RunOutput:
    """Run ``algorithm/main.py`` (class ``Strategy``) on ``lean_data`` inside the sandbox.

    ``lean_data`` is the ``equity/usa`` folder written by ``engine.lean_data``, or with
    ``data_mount=FUTURES_CME_MOUNT`` a ``future/cme`` folder (``engine.futures_sample``). ``work``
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
        data_mount=data_mount,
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
    return parse_results(results, missing_days(parameters))


MISSING_SESSIONS = "missing_sessions"  # a run's parameter: sessions known to have no data
_FAILED_FILE = re.compile(r"/(\d{8})_[a-z]+\.zip$")


# A run's parameter: dates with no session of the root's calendar on them or on the next
# day, so no data can exist for them. LEAN's extended-hours schedule can still ask for
# them (decision 0076).
CLOSED_DATES = "closed_dates"


def missing_days(parameters: dict[str, str]) -> frozenset[str]:
    """The days a run declares to have no data, as LEAN names their files (YYYYMMDD): its
    missing sessions (decision 0060), its closed dates (0076), and the day after its
    ``end``: LEAN runs to midnight New York on the end date, which is in the next UTC
    date's file, and nothing after the end session's close counts (0076). The
    declarations are parameters, so they are part of the run's record."""
    text = parameters.get(MISSING_SESSIONS, "") + "," + parameters.get(CLOSED_DATES, "")
    days = {d.replace("-", "") for d in text.split(",") if d}
    end = parameters.get("end", "")
    if end:
        days.add((date.fromisoformat(end) + timedelta(days=1)).strftime("%Y%m%d"))
    return frozenset(days)


def _only_declared_failures(results: Path, report: dict[str, Any], missing: frozenset[str]) -> bool:
    """True when every data request LEAN failed is for a file of a declared missing day."""
    if not missing:
        return False
    name = report.get("failed-data-requests-file")
    path = results / name if isinstance(name, str) and "/" not in name else None
    if path is None or not path.is_file():
        return False
    lines = [line.strip() for line in path.read_text().splitlines() if line.strip()]
    found = [_FAILED_FILE.search(line) for line in lines]
    return bool(lines) and all(m is not None and m.group(1) in missing for m in found)


def _withdrawn(order: dict[str, Any]) -> bool:
    """Cancelled by the algorithm itself, with nothing filled."""
    return (
        order["status"] == 5  # Canceled
        and order.get("tag") == STRATEGY_CANCEL
        and order.get("lastFillTime") is None
    )


def parse_results(results: Path, missing: frozenset[str] = frozenset()) -> RunOutput:
    """Read fills and daily equity from LEAN's output folder. Raises EngineError.

    A data request LEAN could not load is an error, unless every failed request is for a
    day in ``missing``, the sessions the run declared to have no data."""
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
    if monitor.get("failed-data-requests-count") != 0 and not _only_declared_failures(
        results, monitor, missing
    ):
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
    unfilled = [o for o in doc["orders"].values() if o["status"] != 3 and not _withdrawn(o)]
    if unfilled:
        first = min(unfilled, key=lambda o: str(o.get("createdTime") or ""))
        since = str(first.get("createdTime") or "")[:10]
        if "Insufficient buying power" in log:
            # The account could no longer cover a contract's margin: LEAN refused every
            # order from then on. Still an error (the run is not the strategy's rules),
            # named as what it is; counts and a date only (rule 9).
            raise EngineError(
                f"the account could not cover margin: {len(unfilled)} orders refused from {since}"
            )
        ids = [int(o["id"]) for o in unfilled]
        shown = ids[:10]
        more = f" and {len(ids) - len(shown)} more" if len(ids) > len(shown) else ""
        raise EngineError(f"orders not filled: {shown}{more}")
    return RunOutput(sorted(fills, key=lambda f: f.order_id), equity, log)


def _day_closed(t: int) -> date:
    """The New York day a LEAN equity sample closes: a midnight sample closes the day
    before, any other sample its own day."""
    local = datetime.fromtimestamp(t, UTC).astimezone(_NEW_YORK)
    if (local.hour, local.minute, local.second, local.microsecond) == (0, 0, 0, 0):
        return local.date() - timedelta(days=1)
    return local.date()


def session_closes(output: RunOutput, sessions: Sequence[date]) -> RunOutput:
    """``output`` with one equity value per exchange session (decision 0018).

    LEAN samples equity at midnight New York on every calendar day, weekends included,
    and at 16:00 on sessions where data arrived. Each sample is the state after
    everything before it, so a session's close is the last sample after its midnight
    and up to the next one: the 16:00 sample, or the next midnight, which also holds a
    delisting sale at the last close. Each close is stamped 16:00 New York.

    The series runs from the first session with a sample to the last. A session in
    between with no sample is an ``EngineError``: a gap would silently become a
    two-session return. Samples on days that are not sessions repeat the last close.
    """
    last: dict[date, Decimal] = {}
    for t, v in sorted(output.equity, key=lambda point: point[0]):
        last[_day_closed(t)] = v  # the latest sample of the day wins
    calendar = sorted(sessions)
    days = [d for d in calendar if d in last]
    if not days:
        raise EngineError("LEAN reported no equity on any exchange session")
    window = calendar[calendar.index(days[0]) : calendar.index(days[-1]) + 1]
    if len(window) != len(days):
        raise EngineError("LEAN reported no equity on an exchange session")
    closes = [
        (int(datetime(d.year, d.month, d.day, 16, tzinfo=_NEW_YORK).timestamp()), last[d])
        for d in days
    ]
    return RunOutput(output.fills, closes, output.log)


def futures_session_closes(
    output: RunOutput, sessions: Sequence[tuple[date, datetime]]
) -> RunOutput:
    """``output`` with one equity value per futures session, stamped at its close.

    ``sessions`` holds each session's label and its close (tz-aware), in order. CME
    sessions end at 17:00 New York and the next one opens at 18:00, so a midnight sample
    can already belong to the next session; the stock rule (``session_closes``, decision
    0018) does not apply. A session's close is the last sample after the previous
    session's close and at or before its own. For a minute-data run LEAN samples equity
    every few minutes of regular hours plus each midnight (tests/engine/test_session_closes.py).

    The series runs from the first session with a sample to the last; a session in
    between with no sample is an ``EngineError``.
    """
    points = sorted(output.equity, key=lambda point: point[0])
    ends = [(d, int(close.timestamp())) for d, close in sorted(sessions)]
    closes: list[tuple[int, Decimal] | None] = []
    i = 0
    for _, end in ends:
        value = None
        while i < len(points) and points[i][0] <= end:  # samples since the last close
            value = points[i][1]
            i += 1
        closes.append(None if value is None else (end, value))
    present = [k for k, c in enumerate(closes) if c is not None]
    if not present:
        raise EngineError("LEAN reported no equity on any exchange session")
    window = closes[present[0] : present[-1] + 1]
    if any(c is None for c in window):
        raise EngineError("LEAN reported no equity on an exchange session")
    return RunOutput(output.fills, [c for c in window if c is not None], output.log)
