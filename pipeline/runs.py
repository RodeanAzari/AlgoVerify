"""Run a trial and log it in the ledger (CLAUDE.md rule 1, docs/03, decision 0008).

``run_trial`` commits the run's reproducibility record (a ``runs`` row) and its
``trial_started`` ledger record in one transaction before the engine starts. Then it
appends exactly one closing record:

- ``run_finished`` with status ``completed``, the hash of the result (every fill and the
  equity at each session's close, decision 0018), the mode and the verdict. It is
  committed in one transaction with a ``robustness_run`` ledger record for every grid
  run, a ``gate_results`` row and a ``gate_result`` ledger record for every gate, and a
  ``trial_sharpes`` row, so a run's results are recorded completely or not at all;
- ``run_finished`` with status ``error`` if anything raised, after a ``robustness_run``
  record for each grid run that had finished, and the error is re-raised;
- ``run_cancelled`` if the run was interrupted (``KeyboardInterrupt`` and the like).

A process that dies mid-run leaves ``trial_started`` without a closing record. It still
counts as a trial.

Parameters are strategy content (rule 9): they go in the ``runs`` row, which can be
erased later, and only their hash goes in the ledger. Error records carry the type of an
unexpected exception, never its message, which could quote strategy code or parameters.
"""

import shutil
import subprocess
from collections import deque
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from fractions import Fraction
from pathlib import Path
from typing import Protocol, overload
from uuid import uuid4

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, Engine, bindparam, text
from sqlalchemy.dialects.postgresql import JSONB

from engine.lean_data import write_lean_data
from engine.lean_futures import LEAN_FUTURES, write_lean_futures
from engine.runner import (
    EQUITY_MOUNT,
    FUTURES_CME_MOUNT,
    LEAN_IMAGE,
    EngineError,
    RunOutput,
    futures_session_closes,
    run_backtest,
    session_closes,
)
from pipeline.gates.known_answers import (
    KnownAnswerRun,
    KnownAnswers,
    KnownAnswerSetup,
    case_parameters,
    case_tables,
)
from pipeline.gates.publishing import require_published
from pipeline.gates.runner import Gate, GateResult, Mode, Outcome, Verdict, run_gates
from pipeline.gates.thresholds import Op, Thresholds
from pipeline.holdout import HoldoutWindows
from pipeline.ledger.canonical import JSONValue, payload_hash, sha256_hex
from pipeline.ledger.chain import EventKind, LedgerEntry, Sha256Hex, UtcDatetime
from pipeline.ledger.store import append_event, next_trial_number, set_workspace
from pipeline.marketdata.futures import FuturesSnapshot, FuturesTables, read_futures_snapshot
from pipeline.marketdata.permute import permute_futures
from pipeline.marketdata.snapshot import SnapshotTables, read_snapshot
from pipeline.outputs import OutputStore
from pipeline.progress import (
    ExtraRun,
    GateJudged,
    ProgressEvent,
    ProgressSink,
    Stage,
    TrialEnded,
    TrialStarted,
)
from pipeline.spec.schema import GateId
from pipeline.stats.annualisation import sharpe_ratio, simple_returns


class Backtest(Protocol):
    def __call__(
        self,
        *,
        lean_data: Path,
        algorithm: Path,
        parameters: dict[str, str],
        work: Path,
        data_mount: str = EQUITY_MOUNT,
    ) -> RunOutput: ...


class Market(StrEnum):
    EQUITY = "equity"
    FUTURES = "futures"


# A futures trial names its data in its parameters, so the run record reproduces it:
# the snapshot root, LEAN's ticker for it (LEAN_FUTURES) and the margin per contract in
# dollars, which the snapshot does not hold (decision 0025).
FUTURES_DATA_PARAMETERS = ("root", "lean_future", "margin_initial", "margin_maintenance")


@dataclass(frozen=True)
class _TrialData:
    snapshot_id: str
    tables: SnapshotTables | FuturesTables
    mount: str
    write_lean: Callable[[Path], Path]
    closes: Callable[[RunOutput], RunOutput]
    # (dest, cut) -> LEAN data holding only bars up to the cut session's close (decision
    # 0029); None where look-ahead reruns are not built (equity).
    write_lean_until: Callable[[Path, date], Path] | None = None
    sessions: tuple[date, ...] = ()
    # (dest, rng) -> LEAN data of a permuted market (decision 0033); None for equity.
    write_lean_permuted: Callable[[Path, np.random.Generator], Path] | None = None
    # The last session kept when the data was cut before the root's holdout (0043).
    data_until: date | None = None


def _equity_data(snapshot_dir: Path) -> _TrialData:
    snapshot = read_snapshot(snapshot_dir)
    sessions = [d.date() for d in snapshot.tables.sessions["date"]]

    def write(dest: Path) -> Path:
        write_lean_data(snapshot, dest)
        return dest / "equity/usa"

    return _TrialData(snapshot.snapshot_id, snapshot.tables, EQUITY_MOUNT, write,
                      lambda output: session_closes(output, sessions))  # fmt: skip


def _futures_data(
    snapshot_dir: Path, parameters: dict[str, str], holdout: HoldoutWindows | None = None
) -> _TrialData:
    """A futures trial's data. With ``holdout``, the snapshot's tables are cut first at
    the close of the root's last session before its holdout (decision 0043): the bars
    and sessions after it are dropped, so nothing built from this data (LEAN's data, the
    gates' tables, look-ahead reruns, permuted markets) can read the holdout."""
    missing = [k for k in FUTURES_DATA_PARAMETERS if k not in parameters]
    if missing:
        raise ValueError(f"a futures trial needs parameters {missing}")
    if parameters["lean_future"] not in LEAN_FUTURES:
        raise ValueError("lean_future is not a futures ticker the engine knows")
    return futures_trial_data(read_futures_snapshot(snapshot_dir), parameters, holdout)


def _indices_until(indices: pd.DataFrame | None, last: date) -> pd.DataFrame | None:
    """Index closes up to and including ``last`` (decision 0073): a cut before the holdout,
    or a look-ahead rerun's cut, keeps no index value from after it."""
    return None if indices is None else indices[indices["date"] <= pd.Timestamp(last)]


def futures_trial_data(
    snapshot: FuturesSnapshot, parameters: dict[str, str], holdout: HoldoutWindows | None
) -> _TrialData:
    """``_futures_data`` for a snapshot already read: gate 09 reads its snapshot from the
    holdout store (decision 0047) and passes no holdout windows, so nothing is cut."""
    tables, root = snapshot.tables, parameters["root"]
    lean = LEAN_FUTURES[parameters["lean_future"]]
    margin = (int(parameters["margin_initial"]), int(parameters["margin_maintenance"]))
    roots = tables.roots.set_index("root")
    if root not in roots.index:
        raise ValueError("root is not in the snapshot")
    s = tables.sessions[tables.sessions["calendar"] == roots.loc[root, "calendar"]]
    sessions = [(d.date(), c.to_pydatetime()) for d, c in zip(s["date"], s["close"], strict=True)]
    data_until = None
    if holdout is not None:
        data_until = holdout.last_development_session(root, [d for d, _ in sessions])
        close = pd.Timestamp(dict(sessions)[data_until])
        tables = replace(
            tables,
            bars=tables.bars[tables.bars["time"] < close],
            sessions=tables.sessions[tables.sessions["close"] <= close],
            indices=_indices_until(tables.indices, data_until),
        )
        sessions = [(d, c) for d, c in sessions if d <= data_until]

    def write(dest: Path) -> Path:
        return write_lean_futures(tables, root, lean, dest, margin=margin)

    closes_at = dict(sessions)

    def write_until(dest: Path, cut: date) -> Path:
        end = pd.Timestamp(closes_at[cut])
        cut_tables = replace(tables, bars=tables.bars[tables.bars["time"] < end],
                             indices=_indices_until(tables.indices, cut))  # fmt: skip
        return write_lean_futures(cut_tables, root, lean, dest, margin=margin)

    def write_permuted(dest: Path, rng: np.random.Generator) -> Path:
        return write_lean_futures(permute_futures(tables, root, rng), root, lean, dest,
                                  margin=margin)  # fmt: skip

    return _TrialData(snapshot.snapshot_id, tables, FUTURES_CME_MOUNT, write,
                      lambda output: futures_session_closes(output, sessions), write_until,
                      tuple(d for d, _ in sessions), write_permuted, data_until)  # fmt: skip


class RunRecord(BaseModel):
    """Everything needed to reproduce a run (docs/02-architecture.md, "Reproducibility")."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    workspace_id: str = Field(min_length=1)
    run_id: str = Field(min_length=1)
    strategy_id: str = Field(min_length=1)
    trial_number: int = Field(ge=1)
    created_at: UtcDatetime
    spec_hash: Sha256Hex | None
    code_hash: Sha256Hex
    parameters: dict[str, str]
    seed: int = Field(ge=0, lt=2**63)
    data_snapshot_id: Sha256Hex
    engine_version: str = Field(min_length=1)
    pipeline_version: str = Field(min_length=1)
    thresholds_version: str | None
    mode: Mode | None  # None only for runs from before gates existed
    # Research runs (decision 0036): the last session whose data was mounted, and the
    # run this one repeats with the same code, parameters and data, if any.
    data_until: date | None = None
    rerun_of: str | None = None
    # A cell of a counted sweep (decision 0037): its sweep and its index in the grid.
    sweep_id: str | None = None
    sweep_cell: int | None = Field(default=None, ge=0)


@dataclass(frozen=True)
class TrialHistory:
    """What gate 06 needs from the strategy's other trials (decision 0015).

    ``n_trials`` is this trial's number: every trial started before it, crashed and
    cancelled ones included, plus itself. ``sharpes`` holds the per-period Sharpe of each
    completed trial up to and including this one, in trial order, where it is defined.
    """

    n_trials: int
    sharpes: tuple[float, ...]


@dataclass(frozen=True)
class GridRun:
    """One configuration of the gate 05 grid and its backtest. Part of the trial, not a
    trial (decision 0017)."""

    parameters: dict[str, str]
    output: RunOutput


@dataclass(frozen=True)
class LookaheadRun:
    """The trial rerun on data that ends at the close of session ``cut``, with its
    ``end`` parameter set to ``cut`` (gate 00, decision 0029). Part of the trial, not a
    trial. ``output`` is LEAN's, not reduced to session closes."""

    cut: date
    parameters: dict[str, str]
    output: RunOutput


class LazyRuns[T](Sequence[T]):
    """A trial's extra runs for one gate, made when the gate first reads them (decision
    0041). A standard run stops at its first failed gate, so the runs of the gates after
    it are never made. ``make`` runs them once; if it raises, every read raises."""

    def __init__(self, make: Callable[[], Sequence[T]]) -> None:
        self._make: Callable[[], Sequence[T]] | None = make
        self._runs: tuple[T, ...] = ()
        self._failed: Exception | None = None

    def _get(self) -> tuple[T, ...]:
        if self._failed is not None:
            raise self._failed
        if self._make is not None:
            make, self._make = self._make, None
            try:
                self._runs = tuple(make())
            except Exception as exc:
                self._failed = exc
                raise
        return self._runs

    @overload
    def __getitem__(self, index: int) -> T: ...
    @overload
    def __getitem__(self, index: slice) -> Sequence[T]: ...
    def __getitem__(self, index: int | slice) -> T | Sequence[T]:
        return self._get()[index]

    def __len__(self) -> int:
        return len(self._get())


@dataclass(frozen=True)
class GateInputs:
    """What a gate builder gets: the trial's output, its history, its grid runs, the
    snapshot it ran on, its recorded seed, from which gates draw randomness, its
    look-ahead reruns, its gate 04 neighbour runs and its gate 06 permutation runs, and
    gate 01's known-answer cases with their runs (None and empty when the trial has no
    cases, decision 0050). In ``run_trial`` the five sets of runs are ``LazyRuns``: a
    gate builder must not read them, only pass them to the gates that measure them."""

    output: RunOutput
    history: TrialHistory
    grid: Sequence[GridRun]
    tables: SnapshotTables | FuturesTables
    seed: int
    lookahead: Sequence[LookaheadRun] = ()
    neighbours: Sequence[GridRun] = ()
    permutations: Sequence[GridRun] = ()
    known_answers: KnownAnswers | None = None
    known_answer_runs: Sequence[KnownAnswerRun] = ()


@dataclass(frozen=True)
class TrialResult:
    record: RunRecord
    output: RunOutput
    result_hash: str
    verdict: Verdict


@dataclass(frozen=True)
class ExplorationResult:
    record: RunRecord
    output: RunOutput
    result_hash: str


_RUN_COLUMNS = tuple(RunRecord.model_fields)


def record_payload(record: RunRecord) -> dict[str, JSONValue]:
    """The opening record's payload. Its hash is that record's ``payload_hash``.

    ``data_until``, ``rerun_of``, ``sweep_id`` and ``sweep_cell`` appear only when set,
    so the payloads of runs recorded before they existed keep their hashes."""
    values = record.model_dump(exclude={"data_until", "rerun_of", "sweep_id", "sweep_cell"})
    values["created_at"] = record.created_at.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    if record.data_until is not None:
        values["data_until"] = record.data_until.isoformat()
    if record.rerun_of is not None:
        values["rerun_of"] = record.rerun_of
    if record.sweep_id is not None:
        values["sweep_id"] = record.sweep_id
    if record.sweep_cell is not None:
        values["sweep_cell"] = record.sweep_cell
    return values


def result_payload(output: RunOutput) -> dict[str, JSONValue]:
    """Fills and daily equity in canonical form: decimals as strings, never floats."""
    return {
        "fills": [
            {
                "order_id": f.order_id,
                "symbol": f.symbol,
                "time_utc": f.time_utc,
                "quantity": str(f.quantity),
                "price": str(f.price),
            }
            for f in output.fills
        ],
        "equity": [[t, str(v)] for t, v in output.equity],
    }


def hash_code(directory: Path) -> str:
    """SHA-256 over every file in an algorithm folder: relative path and contents.

    Symbolic links and special files are refused: the hash must cover exactly what the
    sandbox mounts. Empty folders do not change what runs, so they are not hashed.
    """
    files: dict[str, JSONValue] = {}
    for path in sorted(directory.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"symbolic link in algorithm folder: {path.relative_to(directory)}")
        if path.is_dir():
            continue
        if not path.is_file():
            raise ValueError(f"not a regular file: {path.relative_to(directory)}")
        files[path.relative_to(directory).as_posix()] = sha256_hex(path.read_bytes())
    if not files:
        raise ValueError(f"no files in algorithm folder {directory}")
    return payload_hash({"files": files})


def git_pipeline_version(repo: Path) -> str:
    """The commit the pipeline runs from, with ``-dirty`` if tracked files are changed."""
    head = subprocess.run(  # noqa: S603 (fixed argument list)
        ["git", "-C", str(repo), "rev-parse", "HEAD"],  # noqa: S607 (git from PATH)
        capture_output=True, text=True, check=True,
    ).stdout.strip()  # fmt: skip
    changes = subprocess.run(  # noqa: S603 (fixed argument list)
        ["git", "-C", str(repo), "status", "--porcelain", "--untracked-files=no"],  # noqa: S607
        capture_output=True, text=True, check=True,
    ).stdout.strip()  # fmt: skip
    return head + ("-dirty" if changes else "")


def _insert_run(conn: Connection, record: RunRecord) -> None:
    conn.execute(
        text(
            f"INSERT INTO runs ({', '.join(_RUN_COLUMNS)}) "  # noqa: S608 (fixed column list)
            f"VALUES ({', '.join(':' + c for c in _RUN_COLUMNS)})"
        ).bindparams(bindparam("parameters", type_=JSONB)),
        record.model_dump(),
    )


def load_run(conn: Connection, workspace_id: str, run_id: str) -> RunRecord:
    """A run's record. The caller scopes the transaction with ``set_workspace``."""
    row = (
        conn.execute(
            text(
                f"SELECT {', '.join(_RUN_COLUMNS)} FROM runs "  # noqa: S608 (fixed column list)
                "WHERE workspace_id = :w AND run_id = :r"
            ),
            {"w": workspace_id, "r": run_id},
        )
        .mappings()
        .one()
    )
    fields = dict(row)
    fields["created_at"] = fields["created_at"].astimezone(UTC)
    fields["mode"] = None if fields["mode"] is None else Mode(fields["mode"])
    return RunRecord.model_validate(fields)


def gate_payload(run_id: str, r: GateResult) -> dict[str, JSONValue]:
    """A ``gate_result`` payload. Its hash is the ledger record's ``payload_hash``."""
    return {
        "run_id": run_id,
        "gate": r.gate,
        "result": r.result.value,
        "statistic": r.statistic,
        "value": None if r.value is None else str(r.value),
        "op": None if r.op is None else r.op.value,
        "mark": r.mark,
        "details": r.details,
        "thresholds_version": r.thresholds_version,
        "after_rejection": r.after_rejection,
    }


_INSERT_GATE = text(
    "INSERT INTO gate_results (workspace_id, run_id, gate, result, statistic, value, op, mark,"
    " details, thresholds_version, after_rejection, created_at) VALUES (:workspace_id,"
    " :run_id, :gate, :result, :statistic, :value, :op, :mark, :details,"
    " :thresholds_version, :after_rejection, :created_at)"
).bindparams(bindparam("details", type_=JSONB))


# The closing payload in readable form; its hash is the closing record's (decision 0038).
_INSERT_CLOSE = text(
    "INSERT INTO run_closes (workspace_id, run_id, kind, payload, created_at)"
    " VALUES (:workspace_id, :run_id, :kind, :payload, :created_at)"
).bindparams(bindparam("payload", type_=JSONB))

_INSERT_SHARPE = text(
    "INSERT INTO trial_sharpes (workspace_id, run_id, sharpe, n_returns, created_at)"
    " VALUES (:workspace_id, :run_id, :sharpe, :n_returns, :created_at)"
)


def robustness_payload(
    run_id: str,
    index: int,
    run: GridRun | LookaheadRun | KnownAnswerRun,
    purpose: str = "gate_05_grid",
) -> dict[str, JSONValue]:
    """A ``robustness_run`` payload: hashes only, since parameters are strategy content.
    ``purpose`` is ``gate_05_grid``, ``gate_04_neighbour``, ``gate_00_lookahead``,
    ``gate_06_permutation`` or ``gate_01_known_answer``."""
    return {
        "run_id": run_id,
        "purpose": purpose,
        "index": index,
        "parameters_hash": payload_hash(dict(run.parameters)),
        "result_hash": payload_hash(result_payload(run.output)),
    }


def append_gate_result(
    conn: Connection, record: RunRecord, r: GateResult, created_at: datetime
) -> None:
    """Write one gate's result row and its ``gate_result`` record, in the caller's
    transaction scoped to the run's workspace."""
    e = LedgerEntry(
        workspace_id=record.workspace_id, kind=EventKind.GATE_RESULT, created_at=created_at,
        payload_hash=payload_hash(gate_payload(record.run_id, r)),
        strategy_id=record.strategy_id, trial_number=record.trial_number,
        run_id=record.run_id, thresholds_version=r.thresholds_version,
    )  # fmt: skip
    conn.execute(_INSERT_GATE, {
        "workspace_id": record.workspace_id, "run_id": record.run_id, "gate": r.gate,
        "result": r.result.value, "statistic": r.statistic, "value": r.value,
        "op": None if r.op is None else r.op.value, "mark": r.mark,
        "details": r.details, "thresholds_version": r.thresholds_version,
        "after_rejection": r.after_rejection, "created_at": e.created_at,
    })  # fmt: skip
    append_event(conn, e)


def _close(
    db: Engine,
    record: RunRecord,
    kind: EventKind,
    payload: dict[str, JSONValue],
    clock: Callable[[], datetime],
    gate_results: Sequence[GateResult] = (),
    sharpe: tuple[float | None, int] | None = None,
    grid: Sequence[GridRun] = (),
    lookahead: Sequence[LookaheadRun] = (),
    neighbours: Sequence[GridRun] = (),
    permutations: Sequence[GridRun] = (),
    known_answers: Sequence[KnownAnswerRun] = (),
) -> None:
    """Append grid, neighbour, look-ahead, permutation and known-answer runs, gate
    results, trial Sharpe and the closing record in one transaction."""

    def entry(kind: EventKind, payload_hash_: str, thresholds_version: str | None) -> LedgerEntry:
        return LedgerEntry(
            workspace_id=record.workspace_id,
            kind=kind,
            created_at=clock(),
            payload_hash=payload_hash_,
            strategy_id=record.strategy_id,
            trial_number=record.trial_number,
            run_id=record.run_id,
            thresholds_version=thresholds_version,
        )

    with db.begin() as conn:
        set_workspace(conn, record.workspace_id)
        for i, run in enumerate(grid):
            payload_hash_ = payload_hash(robustness_payload(record.run_id, i, run))
            append_event(conn, entry(EventKind.ROBUSTNESS_RUN, payload_hash_, None))
        for i, run in enumerate(neighbours):
            payload_hash_ = payload_hash(
                robustness_payload(record.run_id, i, run, "gate_04_neighbour")
            )
            append_event(conn, entry(EventKind.ROBUSTNESS_RUN, payload_hash_, None))
        for i, cut_run in enumerate(lookahead):
            payload_hash_ = payload_hash(
                robustness_payload(record.run_id, i, cut_run, "gate_00_lookahead")
            )
            append_event(conn, entry(EventKind.ROBUSTNESS_RUN, payload_hash_, None))
        for i, run in enumerate(permutations):
            payload_hash_ = payload_hash(
                robustness_payload(record.run_id, i, run, "gate_06_permutation")
            )
            append_event(conn, entry(EventKind.ROBUSTNESS_RUN, payload_hash_, None))
        for case_run in known_answers:
            payload_hash_ = payload_hash(
                robustness_payload(record.run_id, case_run.index, case_run, "gate_01_known_answer")
            )
            append_event(conn, entry(EventKind.ROBUSTNESS_RUN, payload_hash_, None))
        for r in gate_results:
            append_gate_result(conn, record, r, clock())
        if sharpe is not None:
            conn.execute(_INSERT_SHARPE, {
                "workspace_id": record.workspace_id, "run_id": record.run_id,
                "sharpe": None if sharpe[0] is None else Decimal(repr(sharpe[0])),
                "n_returns": sharpe[1], "created_at": clock(),
            })  # fmt: skip
        closing_payload: dict[str, JSONValue] = {**payload, "run_id": record.run_id}
        e = entry(kind, payload_hash(closing_payload), record.thresholds_version)
        conn.execute(_INSERT_CLOSE, {
            "workspace_id": record.workspace_id, "run_id": record.run_id,
            "kind": kind.value, "payload": closing_payload, "created_at": e.created_at,
        })  # fmt: skip
        append_event(conn, e)


def load_gate_results(conn: Connection, workspace_id: str, run_id: str) -> list[GateResult]:
    """A run's gate results in gate order. The caller scopes the transaction."""
    rows = conn.execute(
        text(
            "SELECT gate, result, statistic, value, op, mark, details, thresholds_version,"
            " after_rejection FROM gate_results WHERE workspace_id = :w AND run_id = :r"
            " ORDER BY gate"
        ),
        {"w": workspace_id, "r": run_id},
    ).mappings()
    return [
        GateResult(
            gate=row["gate"], result=Outcome(row["result"]), statistic=row["statistic"],
            value=row["value"], op=None if row["op"] is None else Op(row["op"]),
            mark=row["mark"], details=row["details"],
            thresholds_version=row["thresholds_version"],
            after_rejection=row["after_rejection"],
        )
        for row in rows
    ]  # fmt: skip


def trial_sharpe(output: RunOutput) -> tuple[float | None, int]:
    """Per-period Sharpe of the daily equity and the number of returns.

    None when Sharpe is undefined (too few points, flat or non-positive equity).
    """
    values = [float(v) for _, v in output.equity]
    n_returns = max(len(values) - 1, 0)
    try:
        return sharpe_ratio(simple_returns(values)), n_returns
    except ValueError:
        return None, n_returns


def sharpes_by_trial(conn: Connection, workspace_id: str, strategy_id: str) -> dict[int, float]:
    """The defined Sharpe of each of the strategy's trials, by trial number.

    A research rerun shares its trial number with the run it repeats (decision 0036);
    the trial's Sharpe is its original run's (the earliest rerun's if the original has
    none, as when it crashed), so a trial is never counted twice."""
    rows = conn.execute(
        text(
            "SELECT DISTINCT ON (r.trial_number) r.trial_number, t.sharpe"
            " FROM trial_sharpes t JOIN runs r"
            " ON r.workspace_id = t.workspace_id AND r.run_id = t.run_id"
            " WHERE t.workspace_id = :w AND r.strategy_id = :s AND t.sharpe IS NOT NULL"
            " ORDER BY r.trial_number, r.rerun_of IS NOT NULL, r.created_at, r.run_id"
        ),
        {"w": workspace_id, "s": strategy_id},
    )
    return {int(n): float(v) for n, v in rows}


def _prior_sharpes(conn: Connection, record: RunRecord) -> list[float]:
    sharpes = sharpes_by_trial(conn, record.workspace_id, record.strategy_id)
    return [v for n, v in sorted(sharpes.items()) if n < record.trial_number]


def _keep(outputs: OutputStore | None, record: RunRecord, output: RunOutput) -> str:
    """The result's hash, after storing the result if there is a store (decision 0038).

    Called inside a run's ``try``: a result that cannot be kept closes the run as an
    error, which still counts, rather than leaving a completed run nobody can view.
    """
    result = result_payload(output)
    if outputs is None:
        return payload_hash(result)
    return outputs.put(record.workspace_id, record.run_id, result)


def _describe(exc: Exception) -> str:
    # EngineError messages are written to carry no strategy content (decision 0007).
    return f"EngineError: {exc}" if isinstance(exc, EngineError) else type(exc).__name__


LOOKAHEAD_FRACTIONS = (Fraction(1, 3), Fraction(2, 3))
PERMUTATION_STREAM = 6  # seeds permutation draws apart from the gates' (decision 0033)


def _lookahead_cuts(data: _TrialData, parameters: dict[str, str]) -> list[date]:
    """The cut sessions for gate 00's look-ahead reruns: the sessions a third and two
    thirds of the way through the window's sessions (decision 0029)."""
    if data.write_lean_until is None:
        raise ValueError("look-ahead reruns are built for futures trials only")
    try:
        start, end = date.fromisoformat(parameters["start"]), date.fromisoformat(parameters["end"])
    except (KeyError, ValueError) as exc:
        raise ValueError("look-ahead reruns need start and end parameters as dates") from exc
    window = [d for d in data.sessions if start <= d <= end]
    if len(window) < 3:
        raise ValueError("look-ahead reruns need at least three sessions in the window")
    return [window[int(len(window) * f)] for f in LOOKAHEAD_FRACTIONS]


def _known_answer_cases(
    setup: KnownAnswerSetup, tables: FuturesTables, parameters: dict[str, str]
) -> list[tuple[FuturesTables, dict[str, str]]]:
    """Each case's data and run parameters (decision 0050). Raises on a case that
    cannot be built, before the trial is recorded."""
    out = []
    for case in setup.answers.cases:
        case_data = case_tables(case, setup.answers.contract, parameters["root"], tables.roots)
        window = setup.window(case_data, case.sessions[0].date, case.sessions[-1].date)
        out.append((case_data, case_parameters(parameters, case, window)))
    return out


def _refuse_window_past(parameters: dict[str, str], data: _TrialData) -> None:
    if data.data_until is None or "end" not in parameters:
        return
    try:
        end = date.fromisoformat(parameters["end"])
    except ValueError as exc:
        raise ValueError("the end parameter must be a date") from exc
    if end > data.data_until:
        raise ValueError(
            f"the window ends after {data.data_until.isoformat()}, the last session before"
            " the holdout; only gate 09 reads the holdout"
        )


def in_order[T](jobs: Iterator[Callable[[], T]], workers: int, done: Callable[[T], None]) -> None:
    """Run ``jobs``, at most ``workers`` at once, passing each result to ``done`` in job
    order. Each job is taken from the iterator in this thread, in order, only when a
    place is free: whatever builds a job (a draw from a generator, converting data)
    happens exactly as it would one at a time. On the first failure, the jobs already
    running are waited for, nothing after the failed one is passed on, and it raises.
    The runs are separate LEAN processes, so threads are enough (decision 0064)."""
    if workers < 1:
        raise ValueError("workers must be at least 1")
    if workers == 1:
        for job in jobs:
            done(job())
        return
    with ThreadPoolExecutor(workers) as pool:
        running: deque[Future[T]] = deque()
        for job in jobs:
            running.append(pool.submit(job))
            if len(running) == workers:
                done(running.popleft().result())
        while running:
            done(running.popleft().result())


def run_trial(
    db: Engine,
    *,
    workspace_id: str,
    strategy_id: str,
    algorithm: Path,
    snapshot_dir: Path,
    parameters: dict[str, str],
    seed: int,
    pipeline_version: str,
    work: Path,
    clock: Callable[[], datetime],
    thresholds: Thresholds,
    mode: Mode,
    gates: Callable[[GateInputs], Sequence[Gate]],
    applies: Callable[[GateId], bool],
    spec_hash: str | None = None,
    backtest: Backtest = run_backtest,
    grid: Sequence[dict[str, str]] = (),
    market: Market = Market.EQUITY,
    lookahead: bool = False,
    neighbours: Sequence[dict[str, str]] = (),
    permutations: int = 0,
    outputs: OutputStore | None = None,
    holdout: HoldoutWindows | None = None,
    known_answers: KnownAnswerSetup | None = None,
    workers: int = 1,
    progress: ProgressSink | None = None,
) -> TrialResult:
    """Record a trial, run it on the snapshot, run its gates, and record how it ended.

    ``gates`` builds the gates from ``GateInputs``: the backtest's output, its equity
    reduced to one close per session (decision 0018), the strategy's trial history and
    the grid runs. ``grid`` is gate 05's parameter sets
    (``pipeline.gates.grid``), each backtested on the same data after the trial's own
    run. Every set of extra runs below is made only when its gate first reads it
    (``LazyRuns``, decision 0041): a standard run that stops at an earlier gate never
    makes them, and a run that fails while being made is that gate's error. ``market``
    picks the snapshot kind; a futures trial names its root, LEAN
    ticker and margins in its parameters (``FUTURES_DATA_PARAMETERS``) and its equity is
    reduced to one close per futures session. ``applies`` is the spec's
    declaration of which gates apply. The thresholds version is fixed when the trial
    starts and recorded with it, so the run keeps the version it started with.

    With ``lookahead`` (futures only; the parameters must hold ``start`` and ``end``)
    the trial is rerun on data cut at the close of the sessions a third and two thirds
    of the way through the window, each with ``end`` set to its cut session, for gate
    00 (decision 0029). Each rerun writes a ``robustness_run`` record. ``neighbours``
    are gate 04's parameter sets (``pipeline.gates.neighbours``, decision 0031), run on
    the same data, each logged the same way. ``permutations`` (futures
    only) reruns the trial that many times on permuted markets
    (``pipeline.marketdata.permute``, decision 0033) for gate 06, each logged the same
    way; the generator is seeded from the run's seed and ``PERMUTATION_STREAM``, and
    each permuted market's LEAN data is deleted once its run is done.

    A futures trial needs ``holdout``: its data is cut before the root's holdout
    (decision 0043; CLAUDE.md rule 6), the last session kept is recorded as
    ``data_until``, and a window whose ``end`` is after it is refused. Gate 09 (phase A3)
    will be the holdout's only reader.

    With ``known_answers`` (futures only, decision 0050) each case is built into its
    own data and run with the trial's code and the case's parameters, for gate 01; each
    run writes a ``robustness_run`` record. The cases are built before anything is
    recorded, so a case file that cannot be built is refused, not counted.

    ``workers`` is how many of the extra runs may run at once (``in_order``); it
    changes no result, so it is not recorded.

    ``progress`` is told what the trial is doing (``pipeline.progress``, decision 0068),
    from the moment it is recorded to after its ending is recorded. It changes no result.

    ``work`` must not exist yet. Inputs are checked first (the snapshot's hashes, the
    algorithm folder); a failure there raises before anything is recorded, since nothing
    ran. From the moment ``trial_started`` commits, the trial counts whatever happens.
    """
    if market is Market.EQUITY:
        data = _equity_data(snapshot_dir)
    else:
        if holdout is None:
            raise ValueError("a futures trial needs the holdout windows: gates never read them")
        data = _futures_data(snapshot_dir, dict(parameters), holdout)
        _refuse_window_past(parameters, data)
    cuts = _lookahead_cuts(data, parameters) if lookahead else []
    cases: list[tuple[FuturesTables, dict[str, str]]] = []
    if known_answers is not None:
        if not isinstance(data.tables, FuturesTables):
            raise ValueError("known-answer cases are built for futures trials only")
        cases = _known_answer_cases(known_answers, data.tables, dict(parameters))
    if permutations < 0 or (permutations and data.write_lean_permuted is None):
        raise ValueError("permutation runs are built for futures trials only")
    code_hash = hash_code(algorithm)
    work.mkdir(parents=True, exist_ok=False)

    with db.begin() as conn:
        set_workspace(conn, workspace_id)
        require_published(conn, workspace_id, thresholds)
        record = RunRecord(
            workspace_id=workspace_id,
            run_id=str(uuid4()),
            strategy_id=strategy_id,
            trial_number=next_trial_number(conn, workspace_id, strategy_id),
            created_at=clock(),
            spec_hash=spec_hash,
            code_hash=code_hash,
            parameters=dict(parameters),
            seed=seed,
            data_snapshot_id=data.snapshot_id,
            engine_version=LEAN_IMAGE,
            pipeline_version=pipeline_version,
            thresholds_version=thresholds.label,
            mode=mode,
            data_until=data.data_until,
        )
        _insert_run(conn, record)
        append_event(
            conn,
            LedgerEntry(
                workspace_id=workspace_id,
                kind=EventKind.TRIAL_STARTED,
                created_at=record.created_at,
                payload_hash=payload_hash(record_payload(record)),
                strategy_id=strategy_id,
                trial_number=record.trial_number,
                run_id=record.run_id,
                spec_hash=spec_hash,
                code_hash=code_hash,
                data_snapshot_id=record.data_snapshot_id,
                thresholds_version=record.thresholds_version,
                engine_version=record.engine_version,
                seed=seed,
            ),
        )

    def report(event: ProgressEvent) -> None:
        if progress is not None:
            progress(event)

    def counted[T](kind: str, total: int, runs: list[T]) -> Callable[[T], None]:
        def done(run: T) -> None:
            runs.append(run)
            report(ExtraRun(clock(), kind, len(runs), total))

        return done

    report(TrialStarted(clock(), record.run_id, strategy_id, record.trial_number, mode.value,
                        record.thresholds_version, record.data_until))  # fmt: skip
    grid_runs: list[GridRun] = []
    cut_runs: list[LookaheadRun] = []
    neighbour_runs: list[GridRun] = []
    permuted_runs: list[GridRun] = []
    case_runs: list[KnownAnswerRun] = []
    try:
        report(Stage(clock(), None))
        lean_data = data.write_lean(work / "lean")
        output = data.closes(
            backtest(
                lean_data=lean_data,
                algorithm=algorithm,
                parameters=record.parameters,
                work=work / "run",
                data_mount=data.mount,
            )
        )

        # Each job is made by a function, so it holds its own values, never a loop's.
        def run_on(lean: Path, params: dict[str, str], folder: Path) -> Callable[[], RunOutput]:
            return lambda: backtest(lean_data=lean, algorithm=algorithm, parameters=params,
                                    work=folder, data_mount=data.mount)  # fmt: skip

        def grid_job(params: dict[str, str], run: Callable[[], RunOutput]) -> Callable[[], GridRun]:
            return lambda: GridRun(params, data.closes(run()))

        def same_data(sets: Sequence[dict[str, str]], name: str, runs: list[GridRun]) -> None:
            def jobs() -> Iterator[Callable[[], GridRun]]:
                for i, params in enumerate(sets):
                    run = run_on(lean_data, dict(params), work / name / str(i))
                    yield grid_job(dict(params), run)

            in_order(jobs(), workers, counted(name, len(sets), runs))

        def make_grid() -> list[GridRun]:
            same_data(grid, "grid", grid_runs)
            return grid_runs

        def make_neighbours() -> list[GridRun]:
            same_data(neighbours, "neighbours", neighbour_runs)
            return neighbour_runs

        def make_lookahead() -> list[LookaheadRun]:
            write_until = data.write_lean_until
            if write_until is None:  # checked by _lookahead_cuts before recording
                raise ValueError("look-ahead reruns are built for futures trials only")

            def cut_job(cut: date, params: dict[str, str], run: Callable[[], RunOutput]
                        ) -> Callable[[], LookaheadRun]:  # fmt: skip
                return lambda: LookaheadRun(cut, params, run())

            def jobs() -> Iterator[Callable[[], LookaheadRun]]:
                for i, cut in enumerate(cuts):
                    cut_params = {**record.parameters, "end": cut.isoformat()}
                    lean = write_until(work / "lookahead" / str(i) / "lean", cut)
                    run = run_on(lean, cut_params, work / "lookahead" / str(i) / "run")
                    yield cut_job(cut, cut_params, run)

            in_order(jobs(), workers, counted("lookahead", len(cuts), cut_runs))
            return cut_runs

        def make_permutations() -> list[GridRun]:
            write_permuted = data.write_lean_permuted
            if write_permuted is None:  # checked before recording
                raise ValueError("permutation runs are built for futures trials only")
            rng = np.random.default_rng([record.seed, PERMUTATION_STREAM])

            def deleting(lean: Path, run: Callable[[], RunOutput]) -> Callable[[], RunOutput]:
                def job() -> RunOutput:
                    try:
                        return run()
                    finally:
                        shutil.rmtree(lean.parent)  # each permuted market's data, once run

                return job

            def jobs() -> Iterator[Callable[[], GridRun]]:
                for i in range(permutations):
                    folder = work / "permutations" / str(i)
                    lean = write_permuted(folder / "lean", rng)  # in order: the draws
                    run = run_on(lean, record.parameters, folder / "run")
                    yield grid_job(dict(record.parameters), deleting(lean, run))

            in_order(jobs(), workers, counted("permutations", permutations, permuted_runs))
            return permuted_runs

        def make_known_answers() -> list[KnownAnswerRun]:
            p = record.parameters
            lean = LEAN_FUTURES[p["lean_future"]]
            margin = (int(p["margin_initial"]), int(p["margin_maintenance"]))

            def case_job(i: int, params: dict[str, str], run: Callable[[], RunOutput]
                         ) -> Callable[[], KnownAnswerRun]:  # fmt: skip
                return lambda: KnownAnswerRun(i, params, run())

            def jobs() -> Iterator[Callable[[], KnownAnswerRun]]:
                for i, (tables, case_params) in enumerate(cases):
                    folder = work / "known_answers" / str(i)
                    data_ = write_lean_futures(tables, p["root"], lean, folder / "lean",
                                               margin=margin)  # fmt: skip
                    run = run_on(data_, case_params, folder / "run")
                    yield case_job(i, case_params, run)

            in_order(jobs(), workers, counted("known_answers", len(cases), case_runs))
            return case_runs

        sharpe = trial_sharpe(output)
        with db.begin() as conn:
            set_workspace(conn, workspace_id)
            prior = _prior_sharpes(conn, record)
        own = [] if sharpe[0] is None else [sharpe[0]]
        history = TrialHistory(record.trial_number, tuple(prior + own))
        inputs = GateInputs(output, history, LazyRuns(make_grid), data.tables, record.seed,
                            LazyRuns(make_lookahead), LazyRuns(make_neighbours),
                            LazyRuns(make_permutations),
                            None if known_answers is None else known_answers.answers,
                            LazyRuns(make_known_answers))  # fmt: skip
        verdict = run_gates(gates(inputs), thresholds, mode=mode, applies=applies,
                            starting=lambda g: report(Stage(clock(), g)),
                            judged=lambda r: report(GateJudged(clock(), r)))  # fmt: skip
        result_hash = _keep(outputs, record, output)
    except Exception as exc:
        _close(db, record, EventKind.RUN_FINISHED,
               {"status": "error", "error": _describe(exc)}, clock, grid=grid_runs,
               lookahead=cut_runs, neighbours=neighbour_runs,
               permutations=permuted_runs, known_answers=case_runs)  # fmt: skip
        report(TrialEnded(clock(), "error", error=_describe(exc)))
        raise
    except BaseException:
        _close(db, record, EventKind.RUN_CANCELLED, {"status": "cancelled"}, clock,
               grid=grid_runs, lookahead=cut_runs, neighbours=neighbour_runs,
               permutations=permuted_runs, known_answers=case_runs)  # fmt: skip
        report(TrialEnded(clock(), "cancelled"))
        raise

    finished: dict[str, JSONValue] = {
        "status": "completed",
        "result_hash": result_hash,
        "mode": mode.value,
        "first_failed": verdict.first_failed,
    }
    _close(db, record, EventKind.RUN_FINISHED, finished, clock, verdict.results, sharpe, grid_runs,
           cut_runs, neighbour_runs, permuted_runs, case_runs)  # fmt: skip
    report(TrialEnded(clock(), "completed", first_failed=verdict.first_failed))
    return TrialResult(record, output, result_hash, verdict)


_FIND_ORIGINAL = text(
    "SELECT run_id, trial_number FROM runs WHERE workspace_id = :w AND strategy_id = :s"
    " AND mode = 'research' AND rerun_of IS NULL AND code_hash = :c"
    " AND parameters = :p AND data_snapshot_id = :d AND data_until = :u"
    " ORDER BY trial_number LIMIT 1"  # sweep cells can repeat a setting: the first (0037)
).bindparams(bindparam("p", type_=JSONB))


def _open_research(conn: Connection, record: RunRecord) -> None:
    """Insert a research run's ``runs`` row and append its ``exploration_run`` record."""
    _insert_run(conn, record)
    append_event(
        conn,
        LedgerEntry(
            workspace_id=record.workspace_id,
            kind=EventKind.EXPLORATION_RUN,
            created_at=record.created_at,
            payload_hash=payload_hash(record_payload(record)),
            strategy_id=record.strategy_id,
            trial_number=record.trial_number,
            run_id=record.run_id,
            spec_hash=record.spec_hash,
            code_hash=record.code_hash,
            data_snapshot_id=record.data_snapshot_id,
            thresholds_version=record.thresholds_version,
            engine_version=record.engine_version,
            seed=record.seed,
        ),
    )


def _development_data(
    snapshot_dir: Path, parameters: dict[str, str], holdout: HoldoutWindows
) -> tuple[_TrialData, date, Callable[[Path, date], Path]]:
    """A research run's data, its last development session and the writer of LEAN data
    cut there. Refuses a window whose ``end`` parameter reaches past that session."""
    data = _futures_data(snapshot_dir, dict(parameters))
    write_until = data.write_lean_until
    if write_until is None:  # every futures snapshot can be cut
        raise ValueError("research runs need data that can be cut before the holdout")
    data_until = holdout.last_development_session(parameters["root"], data.sessions)
    try:
        end = date.fromisoformat(parameters["end"])
    except (KeyError, ValueError) as exc:
        raise ValueError("a research run needs an end parameter as a date") from exc
    if end > data_until:
        raise ValueError(
            f"the window ends after {data_until.isoformat()}, the last session before the"
            " holdout; research never sees holdout data"
        )
    return data, data_until, write_until


def run_exploration(
    db: Engine,
    *,
    workspace_id: str,
    strategy_id: str,
    algorithm: Path,
    snapshot_dir: Path,
    parameters: dict[str, str],
    seed: int,
    pipeline_version: str,
    work: Path,
    clock: Callable[[], datetime],
    thresholds: Thresholds,
    holdout: HoldoutWindows,
    spec_hash: str | None = None,
    backtest: Backtest = run_backtest,
    outputs: OutputStore | None = None,
) -> ExplorationResult:
    """Record a research run, then run it: one backtest with the trial's costs, no gates
    (docs/12-owner-first.md, "Research mode"; decision 0036). Futures only.

    It sees development data only. The LEAN data ends at the close of the root's last
    session before its holdout (``holdout``), recorded as ``data_until``, and a window
    whose ``end`` parameter reaches past that session is refused before anything is
    recorded.

    The run's ``exploration_run`` record and its ``runs`` row (mode ``research``) are
    committed before the engine starts, and it closes like ``run_trial``: ``run_finished``
    with the result hash and a ``trial_sharpes`` row, ``run_finished`` with an error, or
    ``run_cancelled``. It counts as one trial of the strategy, unless an earlier research
    run of the strategy had the same code hash, parameters, snapshot and ``data_until``:
    then it is a rerun, keeps that run's trial number and names it in ``rerun_of``.
    ``thresholds`` is recorded with the run; gate 06's mark is what research statistics
    measure against (``pipeline.research``).
    """
    data, data_until, write_until = _development_data(snapshot_dir, parameters, holdout)
    code_hash = hash_code(algorithm)
    work.mkdir(parents=True, exist_ok=False)

    with db.begin() as conn:
        set_workspace(conn, workspace_id)
        require_published(conn, workspace_id, thresholds)
        trial_number = next_trial_number(conn, workspace_id, strategy_id)  # takes the lock
        original = conn.execute(_FIND_ORIGINAL, {
            "w": workspace_id, "s": strategy_id, "c": code_hash, "p": dict(parameters),
            "d": data.snapshot_id, "u": data_until,
        }).first()  # fmt: skip
        record = RunRecord(
            workspace_id=workspace_id,
            run_id=str(uuid4()),
            strategy_id=strategy_id,
            trial_number=trial_number if original is None else int(original.trial_number),
            created_at=clock(),
            spec_hash=spec_hash,
            code_hash=code_hash,
            parameters=dict(parameters),
            seed=seed,
            data_snapshot_id=data.snapshot_id,
            engine_version=LEAN_IMAGE,
            pipeline_version=pipeline_version,
            thresholds_version=thresholds.label,
            mode=Mode.RESEARCH,
            data_until=data_until,
            rerun_of=None if original is None else str(original.run_id),
        )
        _open_research(conn, record)

    return _execute_research(db, record, data, lambda: write_until(work / "lean", data_until),
                             algorithm, work / "run", clock, backtest, outputs)  # fmt: skip


def _execute_research(
    db: Engine,
    record: RunRecord,
    data: _TrialData,
    lean_data: Callable[[], Path],
    algorithm: Path,
    work: Path,
    clock: Callable[[], datetime],
    backtest: Backtest,
    outputs: OutputStore | None,
) -> ExplorationResult:
    """Run a recorded research run and append its closing record; re-raise a failure."""
    try:
        output = data.closes(
            backtest(
                lean_data=lean_data(),
                algorithm=algorithm,
                parameters=record.parameters,
                work=work,
                data_mount=data.mount,
            )
        )
        result_hash = _keep(outputs, record, output)
    except Exception as exc:
        _close(db, record, EventKind.RUN_FINISHED,
               {"status": "error", "error": _describe(exc)}, clock)  # fmt: skip
        raise
    except BaseException:
        _close(db, record, EventKind.RUN_CANCELLED, {"status": "cancelled"}, clock)
        raise

    finished: dict[str, JSONValue] = {
        "status": "completed", "result_hash": result_hash, "mode": Mode.RESEARCH.value,
    }  # fmt: skip
    _close(db, record, EventKind.RUN_FINISHED, finished, clock, sharpe=trial_sharpe(output))
    return ExplorationResult(record, output, result_hash)


@dataclass(frozen=True)
class SweepCellRun:
    """One cell of a sweep: its run record, and its result or the type of its error."""

    record: RunRecord
    result: ExplorationResult | None
    error: str | None


_INSERT_SWEEP = text(
    "INSERT INTO sweeps (workspace_id, sweep_id, strategy_id, created_at, axes, n_cells,"
    " trials_before, shown) VALUES (:w, :id, :s, :t, :axes, :n, :before, :shown)"
).bindparams(bindparam("axes", type_=JSONB), bindparam("shown", type_=JSONB))


def run_sweep(
    db: Engine,
    *,
    workspace_id: str,
    strategy_id: str,
    algorithm: Path,
    snapshot_dir: Path,
    axes: dict[str, list[str]],
    cells: Sequence[dict[str, str]],
    trials_before: int,
    shown: dict[str, JSONValue],
    seed: int,
    pipeline_version: str,
    work: Path,
    clock: Callable[[], datetime],
    thresholds: Thresholds,
    holdout: HoldoutWindows,
    spec_hash: str | None = None,
    backtest: Backtest = run_backtest,
    outputs: OutputStore | None = None,
) -> tuple[str, list[SweepCellRun]]:
    """Record a counted sweep, then run each cell as a research run (docs/12, "Counted
    optimiser"; decision 0037). Returns the sweep id and every cell, in order.

    ``cells`` are the full parameter sets of the grid declared in ``axes``; ``shown`` is
    what was shown before it ran (``pipeline.sweep.plan_sweep``), computed with
    ``trials_before`` trials. If the strategy's trial count has changed since, nothing is
    recorded and the sweep must be planned again.

    In one transaction, before any cell runs: a ``sweeps`` row, a ``sweep_started``
    record, and for each cell a ``runs`` row (mode research, its ``sweep_id`` and
    ``sweep_cell``) with its ``exploration_run`` record. Every cell is a new trial, never a
    rerun (owner, 3 Dec), numbered ``trials_before + 1`` onward, so the whole sweep counts
    from the moment it starts. A cell that errors is closed with the error and the sweep
    goes on; an interruption closes the current cell and every cell after it as cancelled.
    """
    if not cells:
        raise ValueError("a sweep needs at least one cell")
    # Every cell is checked, but only the first cell's tables are kept: holding one copy
    # per cell filled memory at 256 cells (A2 exit harness, 6 Dec).
    data, data_until, write_until = _development_data(snapshot_dir, dict(cells[0]), holdout)

    def same_data(cell: dict[str, str]) -> bool:
        d, u, _ = _development_data(snapshot_dir, dict(cell), holdout)
        return (d.snapshot_id, u) == (data.snapshot_id, data_until)

    if not all(same_data(dict(c)) for c in cells[1:]):
        raise ValueError("every cell of a sweep must run on the same data")
    code_hash = hash_code(algorithm)
    work.mkdir(parents=True, exist_ok=False)
    sweep_id = str(uuid4())

    with db.begin() as conn:
        set_workspace(conn, workspace_id)
        require_published(conn, workspace_id, thresholds)
        if next_trial_number(conn, workspace_id, strategy_id) != trials_before + 1:
            raise ValueError("the trial count changed since the sweep was planned; plan again")
        created_at = clock()
        conn.execute(_INSERT_SWEEP, {
            "w": workspace_id, "id": sweep_id, "s": strategy_id, "t": created_at,
            "axes": axes, "n": len(cells), "before": trials_before, "shown": shown,
        })  # fmt: skip
        started: dict[str, JSONValue] = {
            "sweep_id": sweep_id,
            "n_cells": len(cells),
            "axes_hash": payload_hash({k: list(v) for k, v in axes.items()}),
            "cells_hash": payload_hash([dict(c) for c in cells]),
            "trials_before": trials_before,
            "shown": shown,
            "data_until": data_until.isoformat(),
        }
        append_event(conn, LedgerEntry(
            workspace_id=workspace_id, kind=EventKind.SWEEP_STARTED, created_at=created_at,
            payload_hash=payload_hash(started), strategy_id=strategy_id,
            spec_hash=spec_hash, code_hash=code_hash, data_snapshot_id=data.snapshot_id,
            thresholds_version=thresholds.label, engine_version=LEAN_IMAGE, seed=seed,
        ))  # fmt: skip
        records = []
        for i, params in enumerate(cells):
            record = RunRecord(
                workspace_id=workspace_id,
                run_id=str(uuid4()),
                strategy_id=strategy_id,
                trial_number=trials_before + 1 + i,
                created_at=clock(),
                spec_hash=spec_hash,
                code_hash=code_hash,
                parameters=dict(params),
                seed=seed,
                data_snapshot_id=data.snapshot_id,
                engine_version=LEAN_IMAGE,
                pipeline_version=pipeline_version,
                thresholds_version=thresholds.label,
                mode=Mode.RESEARCH,
                data_until=data_until,
                sweep_id=sweep_id,
                sweep_cell=i,
            )
            _open_research(conn, record)
            records.append(record)

    out: list[SweepCellRun] = []
    try:
        lean = write_until(work / "lean", data_until)
    except Exception as exc:
        for record in records:
            _close(db, record, EventKind.RUN_FINISHED,
                   {"status": "error", "error": _describe(exc)}, clock)  # fmt: skip
        raise
    except BaseException:
        for record in records:
            _close(db, record, EventKind.RUN_CANCELLED, {"status": "cancelled"}, clock)
        raise
    for i, record in enumerate(records):
        try:
            result = _execute_research(db, record, data, lambda: lean, algorithm,
                                       work / "cells" / str(i), clock, backtest,
                                       outputs)  # fmt: skip
        except Exception as exc:  # noqa: BLE001 (recorded by _execute_research; the sweep goes on)
            out.append(SweepCellRun(record, None, _describe(exc)))
            continue
        except BaseException:
            for later in records[i + 1 :]:
                _close(db, later, EventKind.RUN_CANCELLED, {"status": "cancelled"}, clock)
            raise
        out.append(SweepCellRun(record, result, None))
    return sweep_id, out
