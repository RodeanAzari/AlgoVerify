"""A counted sweep on synthetic NQ, to see the optimiser work (docs/12; decision 0037).

``make sample-nq-sweep`` builds the A1 synthetic snapshot (January to June 2024), shows
what a sweep of the opening-range breakout's range over five values will cost, runs it
in the sample database (``algoverify_sample``), never the owner's ledger, and prints the
whole surface, the best cell and the suggestion. It picks nothing: the choice is the
owner's. Every run of the command adds five trials to the sample strategy. The synthetic
root has no holdout in the owner's config, so this sample states its own, as
``make sample-nq-research`` does.
"""

import argparse
import tempfile
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from pipeline.futures_trial import (
    ALGORITHM,
    CASH,
    DATA_END,
    DATA_START,
    MARGIN,
    REPO,
    SEED,
    THRESHOLDS_VERSION,
    WORKSPACE,
    opening_range_parameters,
    opening_range_spec,
    sample_engines,
    sample_outputs,
)
from pipeline.gates.thresholds import load_thresholds
from pipeline.ledger.chain import verify_chain
from pipeline.ledger.store import load_chain, set_workspace
from pipeline.marketdata.futures import read_futures_snapshot
from pipeline.marketdata.synthetic_futures import build_futures_snapshot
from pipeline.research import RequiredSharpe, annualised
from pipeline.research_sample import END, SAMPLE_HOLDOUT, START
from pipeline.runs import git_pipeline_version
from pipeline.spec.schema import spec_hash
from pipeline.sweep import plan_sweep, run_planned_sweep

STRATEGY = "nq-opening-range-synthetic-sweep"
VALUES = {"range_minutes": 5}


def _fmt(sharpe: float | None) -> str:
    value = annualised(sharpe)
    return "  n/a" if value is None else f"{value:5.2f}"


def _bar(b: RequiredSharpe) -> str:
    bar = "no Sharpe reaches it" if b.sharpe is None else _fmt(b.sharpe).strip()
    return f"Sharpe {bar} for trial {b.n_trials}"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("out", nargs="?", type=Path, help="new folder for data and run output")
    args = parser.parse_args(argv)
    out: Path = args.out or Path(tempfile.mkdtemp(prefix="algoverify-nq-sweep-"))
    _, app = sample_engines()
    snapshot_dir = out / "snapshot"
    build_futures_snapshot(snapshot_dir, seed=SEED, start=DATA_START, end=DATA_END)
    tables = read_futures_snapshot(snapshot_dir).tables
    spec = opening_range_spec()
    params = opening_range_parameters(tables, spec, start=START, end=END, cash=CASH,
                                      margin=MARGIN, lean_future="NQ")  # fmt: skip
    thresholds = load_thresholds(THRESHOLDS_VERSION)
    plan = plan_sweep(app, workspace_id=WORKSPACE, strategy_id=STRATEGY, spec=spec,
                      base_parameters=params, values=VALUES, snapshot_dir=snapshot_dir,
                      thresholds=thresholds)  # fmt: skip
    print(f"Synthetic data, not market data. Hypothetical results. Output in {out}")
    print(f"holdout from {SAMPLE_HOLDOUT.starts['SYN_NQ']}: never mounted for research")
    print("Before anything runs (normal returns assumed, annualised):")
    for name, values in plan.axes.items():
        print(f"  {name}: {', '.join(values)}")
    print(f"  trials so far {plan.trials_before}, this sweep adds {len(plan.cells)}")
    print(f"  gate 06 now requires {_bar(plan.bar_before)}")
    print(f"  after the sweep it will require about {_bar(plan.bar_after)}")

    result = run_planned_sweep(
        app, plan, algorithm=ALGORITHM, snapshot_dir=snapshot_dir, seed=SEED,
        pipeline_version=git_pipeline_version(REPO), work=out / "sweep",
        clock=lambda: datetime.now(UTC), thresholds=thresholds, holdout=SAMPLE_HOLDOUT,
        spec_hash=spec_hash(spec), outputs=sample_outputs(),
    )  # fmt: skip
    s = result.surface
    print("The whole surface (annualised Sharpe; mean is the cell with its neighbours):")
    print(f"  {'cell':<20} {'trial':>5} {'Sharpe':>7} {'mean':>6} {'worst':>6}  net P&L")
    for i, c in enumerate(s.cells):
        label = ", ".join(f"{n}={c.record.parameters[n]}" for n in s.names)
        mark = " best, not suggested" if i in s.best else " suggested" if i == s.suggested else ""
        pnl = "error" if c.net_pnl is None else f"${c.net_pnl:,.2f}"
        sharpes = f"{_fmt(c.sharpe):>7} {_fmt(c.neighbour_mean):>6} {_fmt(c.worst_neighbour):>6}"
        print(f"  {label:<20} {c.record.trial_number:>5} {sharpes}  {pnl}{mark}")
    spread = "n/a" if s.spread is None else _fmt(s.spread).strip()
    print(f"  completed {s.completed} of {len(s.cells)}, profitable {s.profitable},"
          f" spread of Sharpe {spread}")  # fmt: skip
    print(f"gate 06 now requires {_bar(result.bar_now)}. The choice is the owner's.")
    with app.begin() as conn:
        set_workspace(conn, WORKSPACE)
        ok = verify_chain(load_chain(conn, WORKSPACE)).ok
    print(f"{'ok  ' if ok else 'FAIL'} ledger chain verifies")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
