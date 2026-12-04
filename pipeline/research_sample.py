"""A research run on synthetic NQ, to see research mode work (docs/12; decision 0036).

``make sample-nq-research`` builds the A1 synthetic snapshot (January to June 2024),
runs the opening-range breakout as a research run, and then reruns it unchanged, in the
sample database (``algoverify_sample``), never the owner's ledger. The first run of the
command is a new trial and the rerun keeps its number; later runs of the command repeat
the same setting, so the count stays put. The synthetic root has no holdout in the
owner's config, so this sample states its own: from 1 May 2024.
"""

import argparse
import tempfile
from collections.abc import Sequence
from datetime import UTC, date, datetime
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
from pipeline.holdout import HoldoutWindows
from pipeline.ledger.chain import verify_chain
from pipeline.ledger.store import load_chain, set_workspace
from pipeline.marketdata.futures import read_futures_snapshot
from pipeline.marketdata.synthetic_futures import build_futures_snapshot
from pipeline.research import ResearchStats, annualised, research_statistics
from pipeline.runs import git_pipeline_version, run_exploration

STRATEGY = "nq-opening-range-synthetic-research"
START, END = date(2024, 1, 3), date(2024, 4, 30)
SAMPLE_HOLDOUT = HoldoutWindows(
    version=1, note="synthetic sample only", starts={"SYN_NQ": date(2024, 5, 1)}
)


def _fmt(sharpe: float | None) -> str:
    value = annualised(sharpe)
    return "undefined" if value is None else f"{value:.2f}"


def _print(label: str, s: ResearchStats) -> None:
    print(f"{label}: {'rerun, not a new trial' if s.rerun else 'new trial'}")
    print(f"  Sharpe (annualised) {_fmt(s.sharpe)} over {s.n_returns} session returns")
    print(f"  net P&L ${s.net_pnl:,.2f}  max drawdown {s.max_drawdown:.2%}  fills {s.fills}")
    print(f"  trials of this strategy so far: {s.trials}")
    r = s.required
    if r is None:
        print("  gate 06 bar: undefined (this run's Sharpe is undefined)")
    else:
        bar = "no Sharpe reaches it" if r.sharpe is None else _fmt(r.sharpe)
        print(f"  gate 06 would now require Sharpe {bar} (annualised) for trial {r.n_trials},"
              f" Deflated Sharpe >= {r.mark}")  # fmt: skip


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("out", nargs="?", type=Path, help="new folder for data and run output")
    args = parser.parse_args(argv)
    out: Path = args.out or Path(tempfile.mkdtemp(prefix="algoverify-nq-research-"))
    _, app = sample_engines()
    snapshot_dir = out / "snapshot"
    build_futures_snapshot(snapshot_dir, seed=SEED, start=DATA_START, end=DATA_END)
    tables = read_futures_snapshot(snapshot_dir).tables
    params = opening_range_parameters(tables, opening_range_spec(), start=START, end=END,
                                      cash=CASH, margin=MARGIN, lean_future="NQ")  # fmt: skip
    thresholds = load_thresholds(THRESHOLDS_VERSION)
    outputs = sample_outputs()
    print(f"Synthetic data, not market data. Hypothetical results. Output in {out}")
    print(f"holdout from {SAMPLE_HOLDOUT.starts['SYN_NQ']}: never mounted for research")
    for label in ("run", "rerun"):
        result = run_exploration(
            app, workspace_id=WORKSPACE, strategy_id=STRATEGY, algorithm=ALGORITHM,
            snapshot_dir=snapshot_dir, parameters=params, seed=SEED,
            pipeline_version=git_pipeline_version(REPO), work=out / label,
            clock=lambda: datetime.now(UTC), thresholds=thresholds, holdout=SAMPLE_HOLDOUT,
            outputs=outputs,
        )  # fmt: skip
        _print(f"{label} (trial {result.record.trial_number})",
               research_statistics(app, result, thresholds))  # fmt: skip
    with app.begin() as conn:
        set_workspace(conn, WORKSPACE)
        ok = verify_chain(load_chain(conn, WORKSPACE)).ok
    print(f"{'ok  ' if ok else 'FAIL'} ledger chain verifies")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
