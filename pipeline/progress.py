"""A running trial's progress, for the live run page (decision 0068).

``run_trial`` reports events to an optional callback: the trial recorded, each gate
starting and judged, each extra LEAN run done, and how the trial ended. Nothing here is
the record: the ledger is. Progress is a convenience for watching a long run; a run
whose progress is lost still counts and keeps every result (CLAUDE.md rule 1).

``ProgressFile`` keeps one JSON file per run under a folder outside the repository,
written whole and replaced atomically, so a reader never sees half a file. It holds the
run's results as the gates report them and plain-word log lines; never the strategy's
parameters or code (CLAUDE.md rule 9). If the file cannot be written the trial goes on:
the failure is printed once to stderr and writing stops.
"""

import json
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from pipeline.gates.runner import GateResult
from pipeline.ledger.canonical import JSONValue

PROGRESS_DIR_ENV = "ALGOVERIFY_PROGRESS_DIR"
LOG_LINES = 300  # the newest kept; a full trial writes about 180


def progress_dir() -> Path:
    return Path(os.environ.get(PROGRESS_DIR_ENV, Path.home() / "algoverify-data" / "progress"))


@dataclass(frozen=True)
class TrialStarted:
    at: datetime
    run_id: str
    strategy_id: str
    trial_number: int
    mode: str
    thresholds_version: str | None
    data_until: date | None


@dataclass(frozen=True)
class Stage:
    """Work begins: the trial's own backtest (gate None) or a gate."""

    at: datetime
    gate: str | None


@dataclass(frozen=True)
class ExtraRun:
    """One more of a gate's extra LEAN runs is done."""

    at: datetime
    kind: str  # grid, neighbours, lookahead, permutations, known_answers
    done: int
    total: int


@dataclass(frozen=True)
class GateJudged:
    at: datetime
    result: GateResult


@dataclass(frozen=True)
class TrialEnded:
    at: datetime
    status: str  # completed, error, cancelled
    first_failed: str | None = None
    error: str | None = None


type ProgressEvent = TrialStarted | Stage | ExtraRun | GateJudged | TrialEnded
type ProgressSink = Callable[[ProgressEvent], None]

EXTRA_NAMES = {
    "grid": "grid runs",
    "neighbours": "neighbour runs",
    "lookahead": "look-ahead reruns",
    "permutations": "permuted markets",
    "known_answers": "known-answer cases",
}
_OPS = {">=": "≥", ">": ">", "<=": "≤", "<": "<"}


def _judged_text(r: GateResult) -> str:
    if r.value is None:
        return f"gate {r.gate}: {r.result.value}"
    mark = (
        ""
        if r.op is None or r.mark is None
        else f" (mark {_OPS.get(r.op.value, r.op.value)} {r.mark})"
    )
    return f"gate {r.gate}: {r.result.value}, {r.statistic} {r.value:.4g}{mark}"


class ProgressFile:
    """A ``ProgressSink`` that keeps ``<folder>/<run_id>.json`` up to date."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        self._state: dict[str, JSONValue] = {}
        self._log: list[JSONValue] = []
        self._gates: list[JSONValue] = []
        self._broken = False

    @property
    def path(self) -> Path | None:
        run_id = self._state.get("run_id")
        return None if not isinstance(run_id, str) else self._folder / f"{run_id}.json"

    def __call__(self, event: ProgressEvent) -> None:
        at = event.at.isoformat()
        match event:
            case TrialStarted():
                self._state = {
                    "version": 1, "run_id": event.run_id, "strategy_id": event.strategy_id,
                    "trial_number": event.trial_number, "mode": event.mode,
                    "thresholds_version": event.thresholds_version,
                    "data_until": None if event.data_until is None
                    else event.data_until.isoformat(),
                    "started_at": at, "status": "running", "gate": None, "extra": None,
                    "first_failed": None, "error": None,
                }  # fmt: skip
                self._line(at, f"trial {event.trial_number} recorded, {event.mode} run")
            case Stage():
                self._state["gate"], self._state["extra"] = event.gate, None
                self._line(
                    at, "backtest running" if event.gate is None else f"gate {event.gate} running"
                )
            case ExtraRun():
                self._state["extra"] = {
                    "kind": event.kind,
                    "done": event.done,
                    "total": event.total,
                }
                name = EXTRA_NAMES.get(event.kind, event.kind)
                self._line(at, f"{name}: {event.done} of {event.total} done")
            case GateJudged():
                r = event.result
                self._gates.append({
                    "gate": r.gate, "result": r.result.value, "statistic": r.statistic,
                    "value": None if r.value is None else str(r.value),
                    "op": None if r.op is None else r.op.value, "mark": r.mark,
                    "after_rejection": r.after_rejection, "at": at,
                })  # fmt: skip
                self._state["extra"] = None
                self._line(at, _judged_text(r))
            case TrialEnded():
                self._state.update(status=event.status, gate=None, extra=None,
                                   first_failed=event.first_failed, error=event.error)  # fmt: skip
                ending = {
                    "completed": "run finished"
                    + (
                        f": verdict gate {event.first_failed}"
                        if event.first_failed
                        else ": no gate failed"
                    ),
                    "error": f"run ended in error: {event.error}",
                    "cancelled": "run cancelled; the trial still counts",
                }
                self._line(at, ending.get(event.status, event.status))
        self._state["updated_at"] = at
        self._write()

    def _line(self, at: str, text: str) -> None:
        line: dict[str, JSONValue] = {"at": at, "text": text}
        self._log = [*self._log, line][-LOG_LINES:]

    def _write(self) -> None:
        path = self.path
        if self._broken or path is None:
            return
        body = {**self._state, "gates": self._gates, "log": self._log}
        try:
            self._folder.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, path)
        except OSError as exc:
            self._broken = True
            print(f"progress: cannot write {path} ({exc}); the trial goes on", file=sys.stderr)
