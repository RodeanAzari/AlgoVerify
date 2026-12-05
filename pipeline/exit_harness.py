"""Phase A2 exit harness (docs/12-owner-first.md; docs/03 "Tests the pipeline must always
pass"): strategies with no edge must be rejected every time.

``make exit-harness`` runs each part on synthetic NQ-shaped data (decision 0022), where
no strategy has an edge by construction, in standard mode, as the owner's trials run.
Trials go to their own database, ``algoverify_harness``, never the owner's ledger
(owner, 4 Dec). Every run of the command adds trials there; that is the ledger working.

Parts (owner, 4 Dec):

- ``random``: a random-entry strategy (``engine/algorithms/nq_random_entry``) on each of
  ``SEEDS`` seeds. Each seed is its own strategy, on its own synthetic market.

A rejection counts only if gate 00 passed, so the strategy had enough data and no
look-ahead, and a later gate failed on its mark. A gate error is not a rejection: it is a
harness failure to investigate. Six full calendar years of data make gate 00 pass on
data length, so a short window cannot "reject" a strategy for the wrong reason.
"""

import argparse
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np
from sqlalchemy import Engine

from pipeline.futures_trial import (
    CASH,
    MARGIN,
    REPO,
    THRESHOLDS_VERSION,
    WORKSPACE,
    local_engines,
    local_outputs,
    opening_range_parameters,
)
from pipeline.gates.futures import futures_gates
from pipeline.gates.grid import configuration_grid
from pipeline.gates.neighbours import neighbour_parameters
from pipeline.gates.runner import Mode, Outcome, Verdict
from pipeline.gates.significance import N_PERMUTATIONS
from pipeline.gates.thresholds import load_thresholds
from pipeline.marketdata.futures import read_futures_snapshot
from pipeline.marketdata.synthetic_futures import build_futures_snapshot
from pipeline.outputs import OutputStore
from pipeline.runs import Market, TrialResult, git_pipeline_version, run_trial
from pipeline.spec.schema import Section, Spec, spec_hash

HARNESS_DATABASE = "algoverify_harness"
HARNESS_OUTPUTS_BUCKET = "algoverify-harness-outputs"
RANDOM_ENTRY = REPO / "engine/algorithms/nq_random_entry"
SEEDS = 10  # owner, 4 Dec
# Six full calendar years, 2017 to 2022, with margin either side for the roll schedule.
DATA_START, DATA_END = date(2016, 12, 1), date(2023, 1, 31)
START, END = date(2016, 12, 15), date(2023, 1, 20)


def random_entry_spec(root: str = "SYN_NQ") -> Spec:
    """The random-entry fixture as a spec: the A1 strategy's costs and roll."""
    return Spec.model_validate(
        {
            "schema_version": 1,
            "name": "NQ random entries (exit-harness fixture, synthetic data)",
            "source": "code",
            "universe": {
                "root": root,
                "roll": {"rule": "sessions_before_last_trade", "sessions": 8},
            },
            "signal": {"direction": "random_even_odds", "entry_minute": "random_0935_to_1500"},
            "entry": {"window": "0935_to_1530", "contracts": 1, "per_session": 1},
            "exit": {"after": "hold_minutes", "at": "15:45"},
            "weighting": {"scheme": "fixed_contracts"},
            "index_changes": "not_applicable",
            "costs": {"slippage_ticks": 1, "commission_per_contract": "2.25"},
            "parameters": {"hold_minutes": {"value": 60, "range": [10, 120]}},
            "rationale": "No edge by construction: the gates must reject it.",
            "expected_behaviour": {
                "positions": 1,
                "holding_days": "0.05",
                "turnover_per_week": 5,
                "trades_per_year": 250,
            },
            "applicable_gates": "all",
            "design_choices": [],
            "provenance": {s.value: "user_text" for s in Section},
        }
    )


@dataclass(frozen=True)
class Rejection:
    ok: bool
    reason: str


def judge_rejection(verdict: Verdict) -> Rejection:
    """Whether a verdict is a rejection on edge: gate 00 passed and a later gate failed
    on its mark. Anything else, a pass, an error or a gate 00 failure, is not."""
    by_gate = {r.gate: r for r in verdict.results}
    g00 = by_gate.get("00")
    if g00 is None or g00.result is not Outcome.PASS:
        state = "absent" if g00 is None else g00.result.value
        return Rejection(False, f"gate 00 {state}: not judged on edge")
    first = verdict.first_failed
    if first is None:
        return Rejection(False, "no gate failed: accepted")
    if by_gate[first].result is Outcome.ERROR:
        return Rejection(False, f"gate {first} error: {by_gate[first].details.get('error')}")
    return Rejection(True, f"failed gate {first}")


def run_random_entry(
    seed: int, out: Path, app: Engine, outputs: OutputStore | None = None,
    permutations: int = N_PERMUTATIONS, grid_every: int = 1,
) -> TrialResult:  # fmt: skip
    """One random-entry trial on a synthetic market built from ``seed``, in standard mode.
    Tests pass fewer ``permutations`` and every n-th grid configuration."""
    snapshot_dir = out / "snapshot"
    build_futures_snapshot(snapshot_dir, seed=seed, start=DATA_START, end=DATA_END)
    tables = read_futures_snapshot(snapshot_dir).tables
    spec = random_entry_spec()
    params = opening_range_parameters(tables, spec, start=START, end=END, cash=CASH,
                                      margin=MARGIN, lean_future="NQ")  # fmt: skip
    params["entry_seed"] = str(seed)
    grid = configuration_grid(spec.parameters, np.random.default_rng(seed))[::grid_every]
    return run_trial(
        app, workspace_id=WORKSPACE, strategy_id=f"harness-random-entry-seed-{seed}",
        algorithm=RANDOM_ENTRY, snapshot_dir=snapshot_dir, parameters=params, seed=seed,
        pipeline_version=git_pipeline_version(REPO), work=out / "trial",
        clock=lambda: datetime.now(UTC), thresholds=load_thresholds(THRESHOLDS_VERSION),
        mode=Mode.STANDARD, gates=futures_gates(spec, params), applies=spec.applies,
        spec_hash=spec_hash(spec), market=Market.FUTURES, lookahead=True,
        neighbours=neighbour_parameters(spec.parameters, params),
        grid=[{**params, **g} for g in grid], permutations=permutations, outputs=outputs,
    )  # fmt: skip


def _summary(label: str, result: TrialResult) -> Rejection:
    rejection = judge_rejection(result.verdict)
    gates = " ".join(f"{r.gate}:{r.result.value}({r.value})" for r in result.verdict.results
                     if r.result is not Outcome.NOT_RUN)  # fmt: skip
    mark = "ok  " if rejection.ok else "FAIL"
    print(f"{mark} {label} (trial {result.record.trial_number}): {rejection.reason}  [{gates}]",
          flush=True)  # fmt: skip
    return rejection


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("out", nargs="?", type=Path, help="new folder for data and run output")
    parser.add_argument("--seeds", type=int, default=SEEDS)
    args = parser.parse_args(argv)
    out: Path = args.out or Path(tempfile.mkdtemp(prefix="algoverify-exit-harness-"))
    _, app = local_engines(HARNESS_DATABASE)
    outputs = local_outputs(HARNESS_OUTPUTS_BUCKET)
    print(f"Synthetic data, not market data. Hypothetical results. Output in {out}")
    results = []
    for seed in range(args.seeds):
        result = run_random_entry(seed, out / f"random-{seed}", app, outputs)
        results.append(_summary(f"random entry, seed {seed}", result))
    rejected = sum(r.ok for r in results)
    print(f"random entry: rejected on {rejected} of {len(results)} seeds")
    return 0 if rejected == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
