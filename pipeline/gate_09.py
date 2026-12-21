"""Gate 09: one run on the locked holdout (CLAUDE.md rule 6; docs/03; decision 0047).

``run_gate_09`` is the only code that reads the holdout store. For a gated trial that
cleared gates 00 to 08, it:

1. checks, without spending the read, everything that could make the read useless: the
   trial's thresholds version is published, unchanged and has a mark for gate 09; the
   algorithm folder is the trial's code; the holdout snapshot is in the holdout store;
   the trial's development equity is kept in the results store;
2. records the read (``open_holdout``, decision 0046), committed before any data is read;
3. reads the holdout snapshot, writes its data for LEAN and runs the trial's code and
   parameters on the holdout sessions only: the window-dependent parameters (``start``,
   ``end``, and for the opening-range template the contracts held and sessions skipped)
   are rederived for the holdout by ``window``; earlier bars are there for warm-up;
4. measures gate 09 (``pipeline.gates.holdout_sharpe``) against the development equity,
   judges it with the trial's thresholds and records it as the trial's gate 09 result.

A micro (MNQ, MBT, MET) has no holdout copy of its own: its prices are the full-size
contract's (decisions 0070, 0074). Gate 09 reads the full-size copy and derives the micro
from it with ``micro_tables``, the rule its development snapshot was built by, provided
the two share a holdout start (checked before the read).

Anything that goes wrong after the read is recorded as gate 09 ``error``: the read is
spent either way (rule 5: a gate that could not run is an error, never a pass). The
LEAN copy of the holdout data is deleted when the run ends.
"""

import shutil
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import numpy as np
from sqlalchemy import Engine, text

from engine.runner import run_backtest
from pipeline.gates.holdout_sharpe import holdout_sharpe_percentile
from pipeline.gates.publishing import require_published
from pipeline.gates.runner import Gate, GateResult, Measurement, Mode, run_gates
from pipeline.gates.thresholds import THRESHOLDS_DIR, load_thresholds
from pipeline.holdout import HoldoutWindows
from pipeline.holdout_read import open_holdout
from pipeline.holdout_store import in_holdout_store
from pipeline.ledger.store import set_workspace
from pipeline.marketdata.futures import FuturesTables, _read_futures_snapshot
from pipeline.marketdata.micro import MICROS, micro_tables
from pipeline.outputs import OutputStore
from pipeline.runs import Backtest, append_gate_result, futures_trial_data, hash_code, load_run

GATE_09_STREAM = 9


def _equity(result: object) -> list[Decimal]:
    if not isinstance(result, dict) or not isinstance(result.get("equity"), list):
        raise ValueError("the trial's stored result has no equity")
    return [Decimal(str(point[1])) for point in result["equity"]]


def run_gate_09(
    db: Engine,
    *,
    workspace_id: str,
    run_id: str,
    algorithm: Path,
    holdout_snapshot: Path,
    holdout: HoldoutWindows,
    outputs: OutputStore,
    work: Path,
    clock: Callable[[], datetime],
    backtest: Backtest = run_backtest,
    window: Callable[[FuturesTables, date, date], dict[str, str]],
    thresholds_directory: Path = THRESHOLDS_DIR,
) -> GateResult:
    """Run gate 09 for gated trial ``run_id`` and return its recorded result.

    ``window(tables, first, last)`` gives the parameters that depend on the window and
    its data (for the opening-range template, ``opening_range_window``): it must set
    ``start`` and ``end`` and may replace only parameters the trial already has. Every
    other parameter is the trial's own."""
    with db.begin() as conn:
        set_workspace(conn, workspace_id)
        run = load_run(conn, workspace_id, run_id)
        version = run.thresholds_version or ""
        if not version.isdigit():
            raise ValueError("the trial was judged by draft marks: publish them and run it again")
        thresholds = load_thresholds(int(version), thresholds_directory)
        require_published(conn, workspace_id, thresholds)
        result_hash = conn.execute(text(
            "SELECT payload->>'result_hash' FROM run_closes WHERE workspace_id = :w AND run_id = :r"
        ), {"w": workspace_id, "r": run_id}).scalar()  # fmt: skip
    if "09" not in thresholds.gates:
        raise ValueError(f"thresholds version {version} has no mark for gate 09")
    if hash_code(algorithm) != run.code_hash:
        raise ValueError("the algorithm folder is not the trial's code")
    if not in_holdout_store(holdout_snapshot):
        raise PermissionError("holdout data is read only from the holdout store")
    if not isinstance(result_hash, str):
        raise ValueError("the trial did not complete")
    root = run.parameters["root"]
    if root in MICROS and holdout.starts.get(root) != holdout.starts.get(MICROS[root].full):
        raise ValueError(f"{root}'s holdout must start on the same day as {MICROS[root].full}'s")
    development = _equity(outputs.get(workspace_id, run_id, result_hash))
    work.mkdir(parents=True, exist_ok=False)

    read = open_holdout(db, workspace_id=workspace_id, run_id=run_id, holdout=holdout,
                        clock=clock)  # fmt: skip
    # From here the read is spent: every failure is gate 09's error.

    def measure() -> Measurement:
        snapshot = _read_futures_snapshot(holdout_snapshot)
        if root in MICROS and root not in set(snapshot.tables.roots["root"]):
            snapshot = replace(snapshot, tables=micro_tables(snapshot.tables, root))
        data = futures_trial_data(snapshot, dict(run.parameters), None)
        sessions = [d for d in data.sessions if d >= read.start]
        if len(sessions) < 3:
            raise ValueError("the holdout has fewer than three sessions")
        if not isinstance(data.tables, FuturesTables):
            raise TypeError("gate 09 runs futures trials only")
        derived = window(data.tables, sessions[0], sessions[-1])
        if not {"start", "end"} <= set(derived) <= set(run.parameters):
            raise ValueError("the window parameters must set start and end and add nothing")
        if (derived["start"], derived["end"]) != (
            sessions[0].isoformat(),
            sessions[-1].isoformat(),
        ):
            raise ValueError("the window parameters must cover the holdout sessions")
        parameters = {**run.parameters, **derived}
        try:
            output = data.closes(backtest(
                lean_data=data.write_lean(work / "lean"), algorithm=algorithm,
                parameters=parameters, work=work / "run", data_mount=data.mount,
            ))  # fmt: skip
        finally:
            shutil.rmtree(work / "lean", ignore_errors=True)
        rng = np.random.default_rng([run.seed, GATE_09_STREAM])
        return holdout_sharpe_percentile(development, [v for _, v in output.equity], rng)

    (result,) = run_gates([Gate("09", measure)], thresholds, mode=Mode.STANDARD,
                          applies=lambda _g: True).results  # fmt: skip
    with db.begin() as conn:
        set_workspace(conn, workspace_id)
        append_gate_result(conn, run, result, clock())
    return result
