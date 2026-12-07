"""Phase A2 exit harness (docs/12-owner-first.md; docs/03 "Tests the pipeline must always
pass"): strategies with no edge must be rejected every time.

``make exit-harness`` runs each part on synthetic NQ-shaped data (decision 0022), where
no strategy has an edge by construction, in standard mode, as the owner's trials run.
Trials go to their own database, ``algoverify_harness``, never the owner's ledger
(owner, 4 Dec). Every run of the command adds trials there; that is the ledger working.

Parts (owner, 4 Dec):

- ``random``: a random-entry strategy (``engine/algorithms/nq_random_entry``) on each of
  ``SEEDS`` seeds. Each seed is its own strategy, on its own synthetic market.
- ``overfit``: a rule with four knobs (``engine/algorithms/nq_overfit``) run as research
  on ``OVERFIT_SETS`` random settings, each a counted trial; the best in-sample Sharpe
  then goes through the gates as the next trial of the same strategy.
- ``real`` (with ``--snapshot``): one confirmation on the owner's real NQ development
  data, at real costs: one random-entry seed, and the best of ``REAL_SETS`` overfit
  settings. The snapshot must end before the NQ holdout (``real_market`` refuses it
  otherwise).
- ``optimiser``: the counted optimiser (``pipeline.sweep``) on the same rule, on another
  market: ``SWEEP_VALUES`` values per knob, every cell a trial. Both settings it can be
  said to find go through the gates, each recorded as the owner's pick: the single best
  cell, which it never suggests, and its suggestion.

A rejection counts only if gate 00 passed, so the strategy had enough data and no
look-ahead, and a later gate failed on its mark. A gate error is not a rejection: it is a
harness failure to investigate. Six full calendar years of data make gate 00 pass on
data length, so a short window cannot "reject" a strategy for the wrong reason.
"""

import argparse
import shutil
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
from pipeline.holdout import HoldoutWindows, load_holdout_windows
from pipeline.marketdata.futures import read_futures_snapshot
from pipeline.marketdata.synthetic_futures import build_futures_snapshot
from pipeline.outputs import OutputStore
from pipeline.runs import (
    Market,
    TrialResult,
    git_pipeline_version,
    run_exploration,
    run_trial,
    trial_sharpe,
)
from pipeline.spec.schema import (
    FuturesUniverse,
    Section,
    Spec,
    spec_hash,
    with_parameter_values,
)
from pipeline.sweep import choose_setting, plan_sweep, run_planned_sweep

HARNESS_DATABASE = "algoverify_harness"
HARNESS_OUTPUTS_BUCKET = "algoverify-harness-outputs"
RANDOM_ENTRY = REPO / "engine/algorithms/nq_random_entry"
OVERFIT = REPO / "engine/algorithms/nq_overfit"
SEEDS = 10  # owner, 4 Dec
OVERFIT_SETS = 300  # owner, 4 Dec: "best of several hundred" (docs/03)
SWEEP_VALUES = 4  # per knob: 4**4 = 256 cells, near the overfit part's 300
# Six full calendar years, 2017 to 2022, with margin either side for the roll schedule.
DATA_START, DATA_END = date(2016, 12, 1), date(2023, 1, 31)
START, END = date(2016, 12, 15), date(2023, 1, 20)
# Costs as large against the synthetic market's moves as real costs are against NQ's
# (decision 0042, measured 5 Dec): a round trip of 1 tick slippage a side and $2.25
# commission a side ($14.50) is 1.1% of real NQ's one-hour move (s.d. $1,275, 2019 to
# Nov 2023); the synthetic one-hour move is $64, so $0.73: $0.36 a side, no slippage.
# At real costs every setting on the quiet synthetic market loses, and the overfit part
# would be rejected by costs alone, never testing gates 05 and 06.
FIXTURE_COSTS = {"slippage_ticks": 0, "commission_per_contract": "0.36"}
# The real-data check pays the A1 strategy's real costs (decision 0026).
REAL_COSTS = {"slippage_ticks": 1, "commission_per_contract": "2.25"}
REAL_SETS = 30
# Research sees development data only. The harness's synthetic holdout starts after the
# window, so research and the gated trial judge the same sessions.
HARNESS_HOLDOUT = HoldoutWindows(
    version=1, note="exit harness, synthetic data only", starts={"SYN_NQ": date(2023, 2, 1)}
)


def _fixture_spec(name: str, rules: dict[str, dict[str, object]],
                  parameters: dict[str, dict[str, object]], root: str,
                  costs: dict[str, object]) -> Spec:  # fmt: skip
    """A harness fixture as a spec: the A1 strategy's roll, one contract, and the given
    costs (``FIXTURE_COSTS`` on the synthetic market, ``REAL_COSTS`` on real NQ)."""
    data = "synthetic data" if costs == FIXTURE_COSTS else "real data"
    return Spec.model_validate(
        {
            "schema_version": 1,
            "name": f"{name} (exit-harness fixture, {data})",
            "source": "code",
            "universe": {
                "root": root,
                "roll": {"rule": "sessions_before_last_trade", "sessions": 8},
            },
            **rules,
            "weighting": {"scheme": "fixed_contracts"},
            "index_changes": "not_applicable",
            "costs": costs,
            "parameters": parameters,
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


def random_entry_spec(root: str = "SYN_NQ", costs: dict[str, object] = FIXTURE_COSTS) -> Spec:
    """The random-entry fixture."""
    return _fixture_spec(
        "NQ random entries",
        {
            "signal": {"direction": "random_even_odds", "entry_minute": "random_0935_to_1500"},
            "entry": {"window": "0935_to_1530", "contracts": 1, "per_session": 1},
            "exit": {"after": "hold_minutes", "at": "15:45"},
        },
        {"hold_minutes": {"value": 60, "range": [10, 120]}},
        root,
        costs,
    )


def overfit_spec(root: str = "SYN_NQ", costs: dict[str, object] = FIXTURE_COSTS) -> Spec:
    """The many-knob fixture the overfit part searches."""
    return _fixture_spec(
        "NQ momentum with four knobs",
        {
            "signal": {
                "move": "close_now_less_close_lookback_minutes_ago",
                "trigger": "abs_move_at_least_threshold_tenths_of_a_tick",
            },
            "entry": {
                "at": "0930_plus_entry_minute",
                "side": "with_the_move",
                "contracts": 1,
                "per_session": 1,
            },
            "exit": {"after": "hold_minutes", "at": "15:45"},
        },
        {
            "entry_minute": {"value": 60, "range": [5, 300]},
            "lookback_minutes": {"value": 30, "range": [5, 120]},
            "threshold_tenths": {"value": 20, "range": [0, 40]},
            "hold_minutes": {"value": 60, "range": [10, 120]},
        },
        root,
        costs,
    )


def random_settings(spec: Spec, rng: np.random.Generator, n: int) -> list[dict[str, str]]:
    """``n`` settings, each parameter a whole number drawn uniformly from its range."""
    names = sorted(spec.parameters)
    return [
        {name: str(int(rng.integers(int(spec.parameters[name].range[0]),
                                    int(spec.parameters[name].range[1]) + 1)))
         for name in names}
        for _ in range(n)
    ]  # fmt: skip


def best_setting(sharpes: Sequence[tuple[dict[str, str], float | None]]) -> dict[str, str]:
    """The setting with the highest in-sample Sharpe; the first on a tie. Settings with
    an undefined Sharpe are never chosen. Raises if none is defined."""
    defined = [(params, sharpe) for params, sharpe in sharpes if sharpe is not None]
    if not defined:
        raise ValueError("no setting has a defined Sharpe")
    return max(defined, key=lambda item: item[1])[0]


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


def _market(seed: int, out: Path, spec: Spec) -> tuple[Path, dict[str, str]]:
    """A synthetic market built from ``seed`` and the spec's parameters on it."""
    snapshot_dir = out / "snapshot"
    build_futures_snapshot(snapshot_dir, seed=seed, start=DATA_START, end=DATA_END)
    tables = read_futures_snapshot(snapshot_dir).tables
    params = opening_range_parameters(tables, spec, start=START, end=END, cash=CASH,
                                      margin=MARGIN, lean_future="NQ")  # fmt: skip
    return snapshot_dir, params


def _gated(
    app: Engine, *, strategy_id: str, algorithm: Path, spec: Spec, snapshot_dir: Path,
    params: dict[str, str], seed: int, work: Path, outputs: OutputStore | None,
    permutations: int, grid_every: int, holdout: HoldoutWindows,
) -> TrialResult:  # fmt: skip
    grid = configuration_grid(spec.parameters, np.random.default_rng(seed))[::grid_every]
    return run_trial(
        app, workspace_id=WORKSPACE, strategy_id=strategy_id, algorithm=algorithm,
        snapshot_dir=snapshot_dir, parameters=params, seed=seed,
        pipeline_version=git_pipeline_version(REPO), work=work,
        clock=lambda: datetime.now(UTC), thresholds=load_thresholds(THRESHOLDS_VERSION),
        mode=Mode.STANDARD, gates=futures_gates(spec, params), applies=spec.applies,
        spec_hash=spec_hash(spec), market=Market.FUTURES, lookahead=True,
        neighbours=neighbour_parameters(spec.parameters, params),
        grid=[{**params, **g} for g in grid], permutations=permutations, outputs=outputs,
        holdout=holdout,
    )  # fmt: skip


def run_random_entry(
    seed: int, out: Path, app: Engine, outputs: OutputStore | None = None,
    permutations: int = N_PERMUTATIONS, grid_every: int = 1,
) -> TrialResult:  # fmt: skip
    """One random-entry trial on a synthetic market built from ``seed``, in standard mode.
    Tests pass fewer ``permutations`` and every n-th grid configuration."""
    spec = random_entry_spec()
    snapshot_dir, params = _market(seed, out, spec)
    params["entry_seed"] = str(seed)
    return _gated(app, strategy_id=f"harness-random-entry-seed-{seed}", algorithm=RANDOM_ENTRY,
                  spec=spec, snapshot_dir=snapshot_dir, params=params, seed=seed,
                  work=out / "trial", outputs=outputs, permutations=permutations,
                  grid_every=grid_every, holdout=HARNESS_HOLDOUT)  # fmt: skip


@dataclass(frozen=True)
class OverfitOutcome:
    searched: int  # research runs made, each a counted trial
    best: dict[str, str]
    best_sharpe: float
    result: TrialResult


def run_overfit(
    seed: int, out: Path, app: Engine, outputs: OutputStore | None = None,
    n_sets: int = OVERFIT_SETS, permutations: int = N_PERMUTATIONS, grid_every: int = 1,
) -> OverfitOutcome:  # fmt: skip
    """Search ``n_sets`` random settings of the many-knob rule as research on a synthetic
    market built from ``seed``, then put the best in-sample one through the gates as the
    next trial of the same strategy, in standard mode."""
    spec = overfit_spec()
    snapshot_dir, base = _market(seed, out, spec)
    return _search_and_gate(f"harness-overfit-seed-{seed}", spec, snapshot_dir, base, seed,
                            out, app, outputs, n_sets, HARNESS_HOLDOUT, permutations,
                            grid_every)  # fmt: skip


def _search_and_gate(
    strategy_id: str, spec: Spec, snapshot_dir: Path, base: dict[str, str], seed: int,
    out: Path, app: Engine, outputs: OutputStore | None, n_sets: int,
    holdout: HoldoutWindows, permutations: int, grid_every: int,
) -> OverfitOutcome:  # fmt: skip
    thresholds = load_thresholds(THRESHOLDS_VERSION)
    sharpes: list[tuple[dict[str, str], float | None]] = []
    for i, setting in enumerate(random_settings(spec, np.random.default_rng(seed), n_sets)):
        params, work = {**base, **setting}, out / "research" / str(i)
        run = run_exploration(
            app, workspace_id=WORKSPACE, strategy_id=strategy_id, algorithm=OVERFIT,
            snapshot_dir=snapshot_dir, parameters=params, seed=seed,
            pipeline_version=git_pipeline_version(REPO), work=work,
            clock=lambda: datetime.now(UTC), thresholds=thresholds, holdout=holdout,
            spec_hash=spec_hash(with_parameter_values(spec, setting)), outputs=outputs,
        )  # fmt: skip
        sharpes.append((params, trial_sharpe(run.output)[0]))
        shutil.rmtree(work)  # its output is stored; 300 copies of the market data are not
    best = best_setting(sharpes)
    best_sharpe = max(sh for p, sh in sharpes if p == best and sh is not None)
    result = _gated(app, strategy_id=strategy_id, algorithm=OVERFIT,
                    spec=with_parameter_values(spec, best),
                    snapshot_dir=snapshot_dir, params=best, seed=seed, work=out / "trial",
                    outputs=outputs, permutations=permutations,
                    grid_every=grid_every, holdout=holdout)  # fmt: skip
    return OverfitOutcome(len(sharpes), best, best_sharpe, result)


def real_market(snapshot_dir: Path, spec: Spec, holdout: HoldoutWindows) -> dict[str, str]:
    """The spec's parameters on a real snapshot, which must end before the root's
    holdout. Gated trials and research both cut their data at the holdout (0036, 0043);
    the real check also runs only on a snapshot that never held it, so its results can be
    reproduced from data that cannot leak (CLAUDE.md rule 6)."""
    tables = read_futures_snapshot(snapshot_dir).tables
    if not isinstance(spec.universe, FuturesUniverse):
        raise ValueError("the real-data check needs a futures spec")
    root = spec.universe.root
    if root not in holdout.starts:
        raise ValueError(f"no holdout window is set for root {root}")
    last = max(d.date() for d in tables.sessions["date"])
    if last >= holdout.starts[root]:
        raise ValueError(
            f"the snapshot runs to {last.isoformat()}, into the holdout from"
            f" {holdout.starts[root].isoformat()}: build one that ends before it"
        )
    return opening_range_parameters(tables, spec, start=START, end=END, cash=CASH,
                                    margin=MARGIN, lean_future="NQ")  # fmt: skip


@dataclass(frozen=True)
class RealOutcome:
    random_entry: TrialResult
    overfit: OverfitOutcome


def run_real(
    snapshot_dir: Path, out: Path, app: Engine, outputs: OutputStore | None = None,
    n_sets: int = REAL_SETS, permutations: int = N_PERMUTATIONS, grid_every: int = 1,
    holdout: HoldoutWindows | None = None,
) -> RealOutcome:  # fmt: skip
    """The real-data confirmation: one random-entry trial and the best of ``n_sets``
    overfit settings, gated, on a real NQ snapshot that ends before the holdout."""
    holdout = holdout or load_holdout_windows()
    random_spec = random_entry_spec("NQ", REAL_COSTS)
    params = {**real_market(snapshot_dir, random_spec, holdout), "entry_seed": "0"}
    random_entry = _gated(app, strategy_id="harness-real-random-entry", algorithm=RANDOM_ENTRY,
                          spec=random_spec, snapshot_dir=snapshot_dir, params=params, seed=0,
                          work=out / "random", outputs=outputs, permutations=permutations,
                          grid_every=grid_every, holdout=holdout)  # fmt: skip
    spec = overfit_spec("NQ", REAL_COSTS)
    base = real_market(snapshot_dir, spec, holdout)
    overfit = _search_and_gate("harness-real-overfit", spec, snapshot_dir, base, 0,
                               out / "overfit", app, outputs, n_sets, holdout, permutations,
                               grid_every)  # fmt: skip
    return RealOutcome(random_entry, overfit)


@dataclass(frozen=True)
class OptimiserOutcome:
    cells: int  # sweep cells, each a counted trial
    best: TrialResult  # the single best cell, picked against the suggestion
    suggested: TrialResult | None  # None if the optimiser suggested nothing


def run_optimiser(
    seed: int, out: Path, app: Engine, outputs: OutputStore | None = None,
    values: int = SWEEP_VALUES, permutations: int = N_PERMUTATIONS, grid_every: int = 1,
) -> OptimiserOutcome:  # fmt: skip
    """Sweep the many-knob rule with the counted optimiser on a synthetic market built
    from ``seed``, then gate its best cell and its suggested cell, each recorded as the
    owner's pick, as the next trials of the same strategy, in standard mode."""
    spec = overfit_spec()
    snapshot_dir, base = _market(seed, out, spec)
    strategy_id = f"harness-optimiser-seed-{seed}"
    thresholds = load_thresholds(THRESHOLDS_VERSION)
    plan = plan_sweep(app, workspace_id=WORKSPACE, strategy_id=strategy_id, spec=spec,
                      base_parameters=base, values={n: values for n in spec.parameters},
                      snapshot_dir=snapshot_dir, thresholds=thresholds)  # fmt: skip
    sweep = run_planned_sweep(
        app, plan, algorithm=OVERFIT, snapshot_dir=snapshot_dir, seed=seed,
        pipeline_version=git_pipeline_version(REPO), work=out / "sweep",
        clock=lambda: datetime.now(UTC), thresholds=thresholds, holdout=HARNESS_HOLDOUT,
        spec_hash=spec_hash(spec), outputs=outputs,
    )  # fmt: skip
    if not sweep.surface.best:
        raise ValueError("no cell of the sweep has a defined Sharpe")
    picks = [sweep.surface.best[0]]
    if sweep.surface.suggested is not None:
        picks.append(sweep.surface.suggested)
    gated: list[TrialResult] = []
    for i, cell in enumerate(picks):
        setting = choose_setting(app, sweep, cell, clock=lambda: datetime.now(UTC))
        gated.append(_gated(app, strategy_id=strategy_id, algorithm=OVERFIT,
                            spec=with_parameter_values(spec, setting), snapshot_dir=snapshot_dir,
                            params=setting, seed=seed, work=out / f"trial-{i}",
                            outputs=outputs, permutations=permutations,
                            grid_every=grid_every, holdout=HARNESS_HOLDOUT))  # fmt: skip
    return OptimiserOutcome(len(plan.cells), gated[0], gated[1] if len(gated) > 1 else None)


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
    parser.add_argument("--part", choices=("all", "random", "overfit", "optimiser", "real"),
                        default="all")  # fmt: skip
    parser.add_argument(
        "--snapshot", type=Path, help="real NQ snapshot ending before the holdout (part real only)"
    )
    parser.add_argument("--seeds", type=int, default=SEEDS)
    parser.add_argument("--sets", type=int, default=OVERFIT_SETS)
    args = parser.parse_args(argv)
    # Not /tmp: under WSL it is a small RAM disk, and a run's data fills it.
    (REPO / "runs").mkdir(exist_ok=True)  # git-ignored
    out: Path = args.out or Path(tempfile.mkdtemp(prefix="exit-harness-", dir=REPO / "runs"))
    _, app = local_engines(HARNESS_DATABASE)
    outputs = local_outputs(HARNESS_OUTPUTS_BUCKET)
    if (args.part == "real") != (args.snapshot is not None):
        parser.error("--snapshot is given with --part real, and only with it")
    data = "Real NQ development data" if args.part == "real" else "Synthetic data, not market data"
    print(f"{data}. Hypothetical results. Output in {out}")
    results: list[Rejection] = []
    if args.part in ("all", "random"):
        for seed in range(args.seeds):
            result = run_random_entry(seed, out / f"random-{seed}", app, outputs)
            results.append(_summary(f"random entry, seed {seed}", result))
    if args.part in ("all", "overfit"):
        o = run_overfit(0, out / "overfit-0", app, outputs, n_sets=args.sets)
        print(f"overfit: best of {o.searched} research trials, in-sample Sharpe "
              f"{o.best_sharpe:.4f} per session at {_knobs(o.best)}")  # fmt: skip
        results.append(_summary("overfit, best in-sample", o.result))
    if args.part in ("all", "optimiser"):
        sw = run_optimiser(1, out / "optimiser-1", app, outputs)
        print(f"optimiser: {sw.cells} cells swept, each a trial")
        results.append(_summary("optimiser, best cell (not suggested)", sw.best))
        if sw.suggested is None:
            print("optimiser: no cell suggested")
        else:
            results.append(_summary("optimiser, suggested cell", sw.suggested))
    if args.part == "real":
        real = run_real(args.snapshot, out / "real", app, outputs)
        results.append(_summary("real NQ, random entry", real.random_entry))
        print(
            f"real NQ overfit: best of {real.overfit.searched} research trials, in-sample "
            f"Sharpe {real.overfit.best_sharpe:.4f} per session at {_knobs(real.overfit.best)}"
        )
        results.append(_summary("real NQ, overfit best in-sample", real.overfit.result))
    rejected = sum(r.ok for r in results)
    print(f"rejected {rejected} of {len(results)}")
    return 0 if rejected == len(results) else 1


def _knobs(params: dict[str, str]) -> str:
    names = sorted(overfit_spec().parameters)
    return ", ".join(f"{n}={params[n]}" for n in names)


if __name__ == "__main__":
    raise SystemExit(main())
