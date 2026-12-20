"""The hand-over rule sheet (A4 step 5; decisions 0057, 0062).

    uv run python -m live.rule_sheet --database algoverify_owner --workspace <id> \\
        --trial <run id> [--exit-config 1] [--draft]

For a strategy that passed gates 00 to 09 and its paper period, the sheet states what
the owner would trade by hand on their own account: the rules in words, parameters,
contract and roll, costs assumed, the risk limits it was paper traded under, every gate
result, and the paper reconciliation and monitoring. Without ``--draft`` it is refused
unless every condition is met; a draft says on its first line that it is not a
hand-over and lists what is missing. It holds strategy content, so it is written under
``runs/live/handover/`` on this machine and never logged or sent (rule 9); the command
prints the outcome and the path. It writes nothing to the ledger.
"""

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import Engine

from live.exit_check import ExitCheck, ExitConfig, Outcome, exit_check, load_exit_config, trial_spec
from live.exit_check import trial_run as load_trial
from live.ledger import deployments_of
from live.monitor import REPORTS as MONITORING
from live.monitor import counted
from live.reconcile import RefusedError
from live.run import ROOT
from pipeline.gates.runner import GateResult, Mode
from pipeline.gates.runner import Outcome as GateOutcome
from pipeline.ledger.store import set_workspace
from pipeline.runs import RunRecord, load_gate_results
from pipeline.spec.schema import (
    FuturesCosts,
    FuturesUniverse,
    GateId,
    SessionsBeforeLastTradeRoll,
    Spec,
    VolumeCrossoverRoll,
)

REPORTS = "handover"
BROKER = "ibkr-paper"
# As docs/03-validation-pipeline.md names them (web/lib/gates.ts has the same list).
GATE_NAMES: dict[GateId, str] = {
    "00": "Data and spec audit", "01": "Fidelity", "02": "Baseline", "03": "Cost stress",
    "04": "Parameter robustness", "05": "Out-of-sample structure", "06": "Significance",
    "07": "Regimes and stress", "08": "Risk sizing", "09": "Locked holdout",
}  # fmt: skip
# A gate that does not apply, or gate 08 (which reports), is not a failure.
CLEARED = {GateOutcome.PASS, GateOutcome.REPORTED, GateOutcome.NOT_APPLICABLE}


def _hhmm(t: time) -> str:
    return t.strftime("%H:%M")


def _after_open(minutes: int) -> time:
    return (datetime.combine(date.min, time(9, 30)) + timedelta(minutes=minutes)).time()


def rules_in_words(spec: Spec, parameters: dict[str, str]) -> list[str]:
    """The spec's rules as sentences, with the trial's parameter values in them. Raises
    RefusedError on any rule this sheet has no exact wording for."""
    if not isinstance(spec.universe, FuturesUniverse):
        raise RefusedError("the rule sheet covers futures strategies only")
    for p in spec.parameters:
        if p not in parameters:
            raise RefusedError(f"the trial does not state parameter {p}")
    said: list[str] = []
    known: dict[tuple[str, str, object], Callable[[], str]] = {
        ("signal", "range", "bars_ending_0931_to_0930_plus_range_minutes"): lambda: (
            "Opening range: the highest high and lowest low of the one-minute bars ending "
            f"09:31 to {_hhmm(_after_open(int(parameters['range_minutes'])))} New York time "
            f"(range_minutes = {parameters['range_minutes']})."
        ),
        ("signal", "breakout", "close_outside_range"): lambda: (
            "Signal: a one-minute bar that closes above the range high is a long signal; one "
            "that closes below the range low is a short signal."
        ),
        ("entry", "window", "bars_after_the_range_to_1530"): lambda: (
            "Entry: act on the first signal from the bar after the range up to the bar ending "
            "15:30 New York time: buy on a long signal, sell on a short one, with a market "
            "order sent as that bar completes."
        ),
        ("exit", "at", "15:45"): lambda: (
            "Exit: at 15:45 New York time, cancel any open order and close any position with a "
            "market order. No position is held overnight."
        ),
        ("weighting", "scheme", "fixed_contracts"): lambda: "Size: a fixed number of contracts.",
    }
    for section in ("signal", "entry", "exit", "weighting"):
        for key, value in getattr(spec, section).items():
            if section == "entry" and key == "contracts":
                said.append(f"Contracts per entry: {value}.")
            elif section == "entry" and key == "per_session":
                said.append(f"Entries per session: at most {value}.")
            elif (section, key, value) in known:
                said.append(known[(section, key, value)]())
            else:
                raise RefusedError(f"the sheet has no wording for the {section} rule {key}")
    said.append("Sessions that close early (exchange half days) are not traded.")
    return said


def roll_in_words(u: FuturesUniverse) -> str:
    if isinstance(u.roll, SessionsBeforeLastTradeRoll):
        return (f"{u.root}: trade the front contract until {u.roll.sessions} sessions before its "
                "last trading day, then the next contract.")  # fmt: skip
    if isinstance(u.roll, VolumeCrossoverRoll):
        return f"{u.root}: roll as the spec's volume crossover rule states ({u.roll})."
    raise RefusedError("the sheet has no wording for this roll rule")


@dataclass(frozen=True)
class Paper:
    deployments: list[str]
    live_code: list[str]  # the live version's code hashes the deployments recorded
    limits: dict[int, tuple[dict[str, Any], bool]]  # config version -> (risk, set by owner)
    exit: ExitCheck
    exit_config: ExitConfig
    monitoring: dict[str, Any] | None  # the latest monitoring report, if one was made


def unmet(run: RunRecord, gates: Sequence[GateResult], paper: Paper) -> list[str]:
    """Every condition for a hand-over that is not met, in words."""
    missing: list[str] = []
    if run.mode is not Mode.STANDARD:
        missing.append(f"the trial ran in {run.mode} mode, not standard")
    by_id = {g.gate: g for g in gates}
    for gate in GATE_NAMES:
        g = by_id.get(gate)
        if g is None:
            missing.append(f"gate {gate} has no result")
        elif g.result not in CLEARED or (gate == "09" and g.result is not GateOutcome.PASS):
            missing.append(f"gate {gate} result is {g.result.value}")
    if paper.exit.judgement.outcome is not Outcome.PASS:
        missing.append(f"the paper exit check is {paper.exit.judgement.outcome.value}")
    if not paper.exit_config.set_by_owner:
        missing.append("the exit check's marks were not set by the owner")
    if not paper.limits:
        missing.append("no paper deployment ran this trial's code and parameters")
    elif not all(owner for _, owner in paper.limits.values()):
        missing.append("a paper deployment ran under risk limits not set by the owner")
    if paper.monitoring is None:
        missing.append("monitoring has not been run for this trial")
    elif paper.monitoring.get("alert"):
        missing.append("monitoring's latest report has an alert")
    return missing


def _gate_line(g: GateResult) -> str:
    measured = ""
    if g.statistic is not None and g.value is not None:
        mark = f" {g.op.value} {g.mark}" if g.op is not None and g.mark is not None else ""
        measured = f" ({g.statistic} = {g.value}{mark})"
    return f"| {g.gate} | {GATE_NAMES.get(g.gate, '')} | {g.result.value}{measured} |"


def render(
    run: RunRecord, spec: Spec, gates: Sequence[GateResult], paper: Paper, missing: list[str],
    made_at: datetime,
) -> str:  # fmt: skip
    u = spec.universe
    costs = spec.costs
    if not isinstance(u, FuturesUniverse) or not isinstance(costs, FuturesCosts):
        raise RefusedError("the rule sheet covers futures strategies only")
    j = paper.exit.judgement
    lines: list[str] = []
    if missing:
        lines += ["**DRAFT: NOT A HAND-OVER.** Conditions not met:", ""]
        lines += [f"- {m}" for m in missing] + [""]
    lines += [
        f"# Rule sheet: {run.strategy_id}",
        "",
        f"Made {made_at.isoformat()} from trial {run.run_id} (trial {run.trial_number} of this "
        "strategy on record). Hypothetical results from historical data and paper trading. "
        "This sheet describes test results; it is not advice.",
        "",
        "## Rules",
        "",
        *[f"- {s}" for s in rules_in_words(spec, run.parameters)],
        "",
        "## Contract and roll",
        "",
        f"- {roll_in_words(u)}",
        "",
        "## Parameters",
        "",
        *[f"- {k} = {run.parameters[k]} (tested range {p.range[0]} to {p.range[1]})"
          for k, p in spec.parameters.items()],
        "",
        "## Costs the tests assumed",
        "",
        f"- Slippage: {costs.slippage_ticks} tick(s) a fill.",
        f"- Commission: ${costs.commission_per_contract} a contract a side.",
        *([f"- Cash stated: ${run.parameters['cash']}."] if "cash" in run.parameters else []),
        "",
        "## Risk limits it was paper traded under",
        "",
    ]  # fmt: skip
    for version, (risk, owner) in sorted(paper.limits.items()):
        lines.append(
            f"- Config {version}{'' if owner else ' (placeholders, not set by the owner)'}: "
            f"at most {risk['max_position']} contract(s), daily loss ${risk['max_daily_loss']}, "
            f"{risk['max_open_orders']} open order(s)."
        )
    if not paper.limits:
        lines.append("- None: no paper deployment.")
    lines += [
        "",
        f"## Gate results (thresholds {run.thresholds_version}, {run.mode} mode)",
        "",
        "| Gate | Name | Result |",
        "|---|---|---|",
        *[_gate_line(g) for g in gates],
        "",
        "## Paper trading",
        "",
        f"- Exit check: {j.outcome.value}. {j.sessions} session(s) reconciled, "
        f"{j.unexplained} unexplained difference(s), {j.matched} trade(s) matched"
        + ("" if j.mean_ticks is None else
           f", live fills {j.mean_ticks:.2f} ticks worse than the rerun on average, "
           f"largest difference {j.worst_ticks} ticks") + ".",
        f"- Exit marks, config {paper.exit_config.version}"
        f"{'' if paper.exit_config.set_by_owner else ' (drafts, not set by the owner)'}: "
        f"at least {paper.exit_config.min_sessions} sessions, at most "
        f"{paper.exit_config.max_unexplained} unexplained, {paper.exit_config.max_mean_ticks} "
        f"tick(s) mean, {paper.exit_config.max_trade_ticks} on any trade.",
        *[f"  - {r}" for r in j.reasons],
        f"- Deployments counted: {len(paper.deployments)}.",
    ]  # fmt: skip
    m = paper.monitoring
    if m is None:
        lines.append("- Monitoring: not run.")
    else:
        lines.append(
            f"- Monitoring ({m['made_at']}): {len(m['sessions'])} session(s) against gate 08's "
            f"{m['percentiles'][0]}th to {m['percentiles'][1]}th percentile range; "
            f"{'ALERT, ' if m['alert'] else 'no alert, '}"
            f"{m['outside_run']} session(s) outside in a row."
        )
    lines += [
        "",
        "## What was tested",
        "",
        f"- Code hash {run.code_hash}; data snapshot {run.data_snapshot_id}.",
        f"- Engine {run.engine_version}; pipeline {run.pipeline_version}; seed {run.seed}.",
        *[f"- Live version paper traded: code hash {h}." for h in paper.live_code],
        "",
    ]
    return "\n".join(lines)


def _monitoring(root: Path, trial_id: str) -> dict[str, Any] | None:
    report = root / MONITORING / trial_id / "report.json"
    return json.loads(report.read_text()) if report.is_file() else None


@dataclass(frozen=True)
class RuleSheet:
    missing: list[str]
    path: Path
    paper: Paper


def rule_sheet(
    db: Engine, workspace_id: str, trial_id: str, *, spec: Spec, exit_config: ExitConfig,
    draft: bool, root: Path = ROOT, clock: Callable[[], datetime],
) -> RuleSheet:  # fmt: skip
    """Write the sheet; without ``draft``, refuse unless every condition is met."""
    run = load_trial(db, workspace_id, trial_id)
    with db.begin() as conn:
        set_workspace(conn, workspace_id)
        gates = load_gate_results(conn, workspace_id, trial_id)
    found = deployments_of(db, workspace_id, run.strategy_id)
    ids, _ = counted(found, run.code_hash, run.parameters, spec, BROKER)
    limits = {int(str(found[d].started["config_version"])):
              (dict(found[d].started["risk"]),  # type: ignore[arg-type]
               bool(found[d].started["risk_set_by_owner"]))
              for d in ids}  # fmt: skip
    check = exit_check(db, workspace_id, trial_id, spec=spec, config=exit_config, root=root,
                       clock=clock)  # fmt: skip
    live_code = sorted({str(found[d].started["live_code_hash"]) for d in ids
                        if "live_code_hash" in found[d].started})  # fmt: skip
    paper = Paper(ids, live_code, limits, check, exit_config, _monitoring(root, trial_id))
    missing = unmet(run, gates, paper)
    if missing and not draft:
        raise RefusedError("not ready to hand over: " + "; ".join(missing))
    text_ = render(run, spec, gates, paper, missing, clock())
    folder = root / REPORTS / trial_id
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / ("rule-sheet-DRAFT.md" if missing else "rule-sheet.md")
    path.write_text(text_)
    return RuleSheet(missing, path, paper)


def main(argv: Sequence[str] | None = None) -> int:
    from pipeline.futures_trial import local_engines

    parser = argparse.ArgumentParser(prog="live.rule_sheet", description=__doc__.split("\n")[0])
    parser.add_argument("--database", required=True)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--trial", required=True)
    parser.add_argument("--exit-config", type=int, default=1)
    parser.add_argument("--draft", action="store_true", help="write it even if not ready")
    args = parser.parse_args(argv)
    _, app = local_engines(args.database)
    try:
        spec = trial_spec(app, args.workspace, args.trial)
        sheet = rule_sheet(app, args.workspace, args.trial, spec=spec,
                           exit_config=load_exit_config(args.exit_config), draft=args.draft,
                           clock=lambda: datetime.now(UTC))  # fmt: skip
    except (RefusedError, LookupError) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    print("DRAFT, not a hand-over: " + "; ".join(sheet.missing) if sheet.missing
          else "ready to hand over")  # fmt: skip
    print(f"rule sheet: {sheet.path}")
    return 1 if sheet.missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
