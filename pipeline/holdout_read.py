"""Opening the holdout: one read per strategy, recorded first (decision 0046).

CLAUDE.md rule 6 and docs/03, "The holdout lock": holdout data is read only by gate 09,
once per strategy, and each read is a ledger event written before the data is used.
``open_holdout`` is the only way to get a ``HoldoutRead``, and gate 09's runner (phase A3,
step 4) will need one to read the store. It writes ``holdout_read`` and commits it
before returning, and refuses unless all of these hold:

- the run is a standard gated trial (a diagnostic run never opens the holdout, rule 4)
  that completed;
- it was judged by a published thresholds version (a run on one is recorded only if its
  ledger published it, 0044);
- each of gates 00 to 08 has a result, and every one is ``pass`` or ``reported``. A gate
  with no result, ``not_applicable`` or ``not_run`` does not count as cleared;
- its data ended before its root's holdout;
- neither its strategy nor its code has read the holdout before in this workspace (owner,
  8 Dec: the code check stops a renamed strategy reading it again).

The database enforces the last rule as well, with unique indexes (migration 0010), so
two reads started at once can't both commit.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import NoResultFound

from pipeline.gates.runner import Mode, Outcome
from pipeline.holdout import HoldoutWindows
from pipeline.ledger.canonical import JSONValue, payload_hash
from pipeline.ledger.chain import EventKind, LedgerEntry, LedgerRecord
from pipeline.ledger.store import append_event, set_workspace
from pipeline.runs import RunRecord, load_gate_results, load_run
from pipeline.spec.schema import GateId

GATES_BEFORE_HOLDOUT: tuple[GateId, ...] = ("00", "01", "02", "03", "04", "05", "06", "07", "08")
CLEARED = frozenset({Outcome.PASS, Outcome.REPORTED})


@dataclass(frozen=True)
class HoldoutRead:
    """A committed ``holdout_read``: what gate 09's runner needs before it reads data."""

    run: RunRecord
    root: str
    start: date
    record: LedgerRecord


def holdout_read_payload(
    run_id: str, root: str, start: date, windows_version: int
) -> dict[str, JSONValue]:
    """The payload ``holdout_read`` commits to. Every field can be recomputed from the
    run and the holdout windows config."""
    return {"run_id": run_id, "root": root, "holdout_start": start.isoformat(),
            "windows_version": windows_version}  # fmt: skip


def _scalar(conn: Connection, sql: str, params: dict[str, str]) -> object:
    return conn.execute(text(sql), params).scalar()


def _refuse_unless_eligible(
    conn: Connection, workspace_id: str, run: RunRecord, holdout: HoldoutWindows
) -> tuple[str, date]:
    if run.mode is not Mode.STANDARD:
        raise ValueError("only a standard gated trial opens the holdout")
    status = _scalar(conn, "SELECT payload->>'status' FROM run_closes"
                     " WHERE workspace_id = :w AND run_id = :r",
                     {"w": workspace_id, "r": run.run_id})  # fmt: skip
    if status != "completed":
        raise ValueError(f"the trial did not complete (status {status or 'open'})")
    version = run.thresholds_version or ""
    if not version or version.endswith("-draft"):
        raise ValueError("the trial was judged by draft marks: publish them and run it again")
    results = {r.gate: r.result for r in load_gate_results(conn, workspace_id, run.run_id)}
    blocked = [f"{g} {results[g].value if g in results else 'missing'}"
               for g in GATES_BEFORE_HOLDOUT if results.get(g) not in CLEARED]  # fmt: skip
    if blocked:
        raise ValueError(f"gates 00 to 08 must pass or be reported: {', '.join(blocked)}")
    root = run.parameters.get("root", "")
    if root not in holdout.starts:
        raise ValueError(f"no holdout window is set for root {root or '(none)'}")
    start = holdout.starts[root]
    if run.data_until is None or run.data_until >= start:
        raise ValueError("the trial's data did not end before the holdout")
    earlier = _scalar(conn, "SELECT count(*) FROM ledger WHERE workspace_id = :w"
                      " AND kind = 'holdout_read' AND (strategy_id = :s OR code_hash = :c)",
                      {"w": workspace_id, "s": run.strategy_id, "c": run.code_hash})  # fmt: skip
    if earlier:
        raise ValueError("this strategy, or its code, has already read the holdout")
    return root, start


def open_holdout(
    db: Engine, *, workspace_id: str, run_id: str, holdout: HoldoutWindows,
    clock: Callable[[], datetime],
) -> HoldoutRead:  # fmt: skip
    """Record ``holdout_read`` for gated trial ``run_id`` and return it, or refuse."""
    with db.begin() as conn:
        set_workspace(conn, workspace_id)
        try:
            run = load_run(conn, workspace_id, run_id)
        except NoResultFound:
            raise ValueError("no such run in this workspace") from None
        root, start = _refuse_unless_eligible(conn, workspace_id, run, holdout)
        record = append_event(conn, LedgerEntry(
            workspace_id=workspace_id, kind=EventKind.HOLDOUT_READ, created_at=clock(),
            payload_hash=payload_hash(holdout_read_payload(run_id, root, start, holdout.version)),
            strategy_id=run.strategy_id, trial_number=run.trial_number, run_id=run_id,
            spec_hash=run.spec_hash, code_hash=run.code_hash,
            data_snapshot_id=run.data_snapshot_id, thresholds_version=run.thresholds_version,
            engine_version=run.engine_version, seed=run.seed,
        ))  # fmt: skip
    return HoldoutRead(run, root, start, record)
