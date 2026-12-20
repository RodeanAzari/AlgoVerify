"""The A4 exit check: thirty days of paper trading reconcile with a rerun over the same
dates (docs/12-owner-first.md; A4 step 5; decision 0061).

    uv run python -m live.exit_check --database algoverify_owner --workspace <id> \\
        --trial <run id> [--config 1]

It reads what reconciliation already did and judges it against the marks in
``live/exit_config/``. Counted are the paper deployments that ran the trial's code and
parameters (as monitoring counts them). Each stopped one is judged by its latest
reconciliation; one never reconciled, or whose rerun did not finish, keeps the check
from passing, so a bad deployment cannot be left out. A record changed since its
reconciliation is refused. The check writes nothing to the ledger. The report stays on
this machine (rule 9); the command prints counts, the outcome and its path.
"""

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine
from sqlalchemy.exc import NoResultFound

from live.ledger import DeploymentOnRecord, deployments_of, reconciliations_of
from live.monitor import counted
from live.reconcile import REPORTS as RECONCILIATION
from live.reconcile import RefusedError, market_spec
from live.record import FILE
from live.run import ROOT
from pipeline.ledger.canonical import JSONValue, payload_hash, sha256_hex
from pipeline.ledger.store import set_workspace
from pipeline.runs import RunRecord, load_run
from pipeline.spec.schema import Spec

CONFIG_DIR = Path(__file__).resolve().parent / "exit_config"
REPORTS = "exit_check"
BROKER = "ibkr-paper"  # the exit test is paper trading, never the simulated broker


class ExitConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    version: int = Field(ge=1)
    note: str
    set_by_owner: bool
    min_sessions: int = Field(ge=1)
    max_unexplained: int = Field(ge=0)
    max_mean_ticks: Decimal  # live worse than the rerun, on average over matched trades
    max_trade_ticks: Decimal = Field(ge=0)  # either way, on any one matched trade

    @property
    def hash(self) -> str:
        return payload_hash(self.model_dump(mode="json"))


def load_exit_config(version: int, directory: Path = CONFIG_DIR) -> ExitConfig:
    """Load one version. Raises if the file is missing, malformed or numbered wrongly."""
    config = ExitConfig.model_validate_json((directory / f"{version}.json").read_bytes())
    if config.version != version:
        raise ValueError(f"{version}.json declares version {config.version}")
    return config


class Outcome(StrEnum):
    PASS = "pass"  # noqa: S105 (a result label, not a password)
    FAIL = "fail"  # a mark is broken
    INCOMPLETE = "incomplete"  # no mark broken, but too few sessions or one not reconciled


@dataclass(frozen=True)
class Reconciled:
    """One deployment's latest reconciliation, as its report has it."""

    deployment_id: str
    seq: int
    sessions: tuple[date, ...]  # rerun
    not_rerun: tuple[date, ...]
    unexplained: int
    ticks: tuple[Decimal, ...]  # each matched trade, live minus rerun, positive when worse
    partial_end: bool


@dataclass(frozen=True)
class Judgement:
    outcome: Outcome
    sessions: int
    unexplained: int
    matched: int
    mean_ticks: Decimal | None
    worst_ticks: Decimal | None  # the largest difference either way
    reasons: tuple[str, ...]  # every broken mark and every gap, in words


def latest_reconciliations(
    found: dict[str, DeploymentOnRecord], ids: Sequence[str],
    on_ledger: dict[str, list[tuple[int, dict[str, JSONValue]]]], root: Path,
) -> tuple[list[Reconciled], dict[str, str]]:  # fmt: skip
    """The counted deployments' latest reconciliations, and why each other one has none.

    Refuses a record that changed after it was reconciled, or a report that does not
    cover the sessions its ledger entry names."""
    done: list[Reconciled] = []
    waiting: dict[str, str] = {}
    for d in ids:
        if not found[d].stopped:
            waiting[d] = "running"
            continue
        if d not in on_ledger:
            waiting[d] = "not reconciled"
            continue
        seq, payload = on_ledger[d][-1]
        report_file = root / d / RECONCILIATION / str(seq) / "report.json"
        if not report_file.is_file():
            waiting[d] = "its latest reconciliation did not finish"
            continue
        if sha256_hex((root / d / FILE).read_bytes()) != payload["record_sha256"]:
            raise RefusedError(f"deployment {d}'s record changed after it was reconciled")
        report = json.loads(report_file.read_text())
        if report["sessions"] != payload["sessions"] or report["not_rerun"] != payload["not_rerun"]:
            raise RefusedError(f"deployment {d}'s report does not match its ledger entry")
        done.append(Reconciled(
            d, seq, tuple(date.fromisoformat(s) for s in report["sessions"]),
            tuple(date.fromisoformat(s) for s in report["not_rerun"]),
            int(report["counts"]["unexplained"]),
            tuple(Decimal(m["ticks"]) for m in report["matched"]), bool(report["partial_end"]),
        ))  # fmt: skip
    return done, waiting


def judge(done: Sequence[Reconciled], waiting: dict[str, str], config: ExitConfig) -> Judgement:
    """Fail on any broken mark; otherwise incomplete while sessions are too few or a
    stopped deployment is unreconciled; otherwise pass."""
    days = [s for r in done for s in r.sessions]
    if len(set(days)) != len(days):
        raise RefusedError("two deployments reran the same session")
    unexplained = sum(r.unexplained for r in done)
    ticks = [t for r in done for t in r.ticks]
    mean = sum(ticks, Decimal(0)) / len(ticks) if ticks else None
    worst = max(ticks, key=abs) if ticks else None
    broken: list[str] = []
    if unexplained > config.max_unexplained:
        broken.append(f"{unexplained} unexplained difference(s), more than "
                      f"{config.max_unexplained}")  # fmt: skip
    if mean is not None and mean > config.max_mean_ticks:
        broken.append(f"live fills {mean:.2f} ticks worse on average, more than "
                      f"{config.max_mean_ticks}")  # fmt: skip
    if worst is not None and abs(worst) > config.max_trade_ticks:
        broken.append(f"a trade {abs(worst)} ticks from the rerun, more than "
                      f"{config.max_trade_ticks}")  # fmt: skip
    gaps: list[str] = []
    if len(days) < config.min_sessions:
        gaps.append(f"{len(days)} session(s) reconciled of {config.min_sessions}")
    stalled = sorted(d for d, why in waiting.items() if why != "running")
    if stalled:
        gaps.append(f"{len(stalled)} stopped deployment(s) without a finished reconciliation")
    outcome = Outcome.FAIL if broken else Outcome.INCOMPLETE if gaps else Outcome.PASS
    return Judgement(outcome, len(days), unexplained, len(ticks), mean, worst,
                     tuple(broken + gaps))  # fmt: skip


def trial_run(db: Engine, workspace_id: str, run_id: str) -> RunRecord:
    with db.begin() as conn:
        set_workspace(conn, workspace_id)
        try:
            return load_run(conn, workspace_id, run_id)
        except NoResultFound:
            raise LookupError(f"no trial {run_id} in workspace {workspace_id}") from None


def trial_spec(db: Engine, workspace_id: str, run_id: str) -> Spec:
    """The opening-range spec on the market the trial ran, as its parameters record it."""
    return market_spec(trial_run(db, workspace_id, run_id).parameters.get("root"))


def _deployment_json(r: Reconciled) -> dict[str, Any]:
    return {
        "deployment_id": r.deployment_id,
        "reconciliation": r.seq,
        "sessions": [d.isoformat() for d in r.sessions],
        "not_rerun": [d.isoformat() for d in r.not_rerun],
        "unexplained": r.unexplained,
        "matched": len(r.ticks),
        "partial_end": r.partial_end,
    }


def report_json(
    run: RunRecord, config: ExitConfig, done: Sequence[Reconciled], waiting: dict[str, str],
    not_counted: dict[str, str], j: Judgement, made_at: datetime,
) -> dict[str, Any]:  # fmt: skip
    return {
        "made_at": made_at.isoformat(),
        "trial": run.run_id,
        "strategy_id": run.strategy_id,
        "broker": BROKER,
        "config_version": config.version,
        "config_hash": config.hash,
        "set_by_owner": config.set_by_owner,
        "marks": config.model_dump(mode="json", exclude={"version", "note", "set_by_owner"}),
        "outcome": j.outcome.value,
        "reasons": list(j.reasons),
        "sessions": j.sessions,
        "unexplained": j.unexplained,
        "matched": j.matched,
        "mean_ticks": None if j.mean_ticks is None else f"{j.mean_ticks:.4f}",
        "worst_ticks": None if j.worst_ticks is None else str(j.worst_ticks),
        "deployments": [_deployment_json(r) for r in done],
        "waiting": waiting,
        "not_counted": not_counted,
    }


@dataclass(frozen=True)
class ExitCheck:
    judgement: Judgement
    report: Path


def exit_check(
    db: Engine, workspace_id: str, trial_id: str, *, spec: Spec, config: ExitConfig,
    root: Path = ROOT, clock: Callable[[], datetime],
) -> ExitCheck:  # fmt: skip
    """Judge every paper deployment of the trial's code and parameters."""
    run = trial_run(db, workspace_id, trial_id)
    found = deployments_of(db, workspace_id, run.strategy_id)
    ids, not_counted = counted(found, run.code_hash, run.parameters, spec, BROKER)
    on_ledger = reconciliations_of(db, workspace_id, run.strategy_id)
    done, waiting = latest_reconciliations(found, ids, on_ledger, root)
    j = judge(done, waiting, config)
    folder = root / REPORTS / trial_id
    folder.mkdir(parents=True, exist_ok=True)
    report = folder / "report.json"
    body = report_json(run, config, done, waiting, not_counted, j, clock())
    report.write_text(json.dumps(body, indent=1) + "\n")
    return ExitCheck(j, report)


def main(argv: Sequence[str] | None = None) -> int:
    from pipeline.futures_trial import local_engines

    parser = argparse.ArgumentParser(prog="live.exit_check", description=__doc__.split("\n")[0])
    parser.add_argument("--database", required=True)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--trial", required=True)
    parser.add_argument("--config", type=int, default=1)
    args = parser.parse_args(argv)
    _, app = local_engines(args.database)
    config = load_exit_config(args.config)
    try:
        spec = trial_spec(app, args.workspace, args.trial)
        e = exit_check(app, args.workspace, args.trial, spec=spec,
                       config=config, clock=lambda: datetime.now(UTC))  # fmt: skip
    except (RefusedError, LookupError) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    j = e.judgement
    print(f"{j.sessions} session(s) reconciled, {j.unexplained} unexplained, "
          f"{j.matched} trade(s) matched: {j.outcome.value.upper()}"
          f"{'' if config.set_by_owner else ' (draft marks, not set by the owner)'}")  # fmt: skip
    for reason in j.reasons:
        print(f"  {reason}")
    print(f"report: {e.report}")
    return 0 if j.outcome is Outcome.PASS else 1


if __name__ == "__main__":
    raise SystemExit(main())
