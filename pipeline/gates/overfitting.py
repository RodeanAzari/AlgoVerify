"""Gate 05, out-of-sample structure: probability of backtest overfitting (decisions 0016, 0017).

The configurations are the trial's grid runs (``pipeline.gates.grid``), each a backtest
of the same data. Their daily returns form the (T x N) matrix; every run must cover
exactly the same dates, or the gate cannot run. With S = 16 blocks, the oldest T mod 16
returns are left out and counted in the details. The combinations are purged (decision
0032): in-sample returns within an embargo of 1% of the returns used, rounded up, of
the out-of-sample half are left out of the in-sample Sharpe.

Walk-forward (decision 0032) is reported in the details, with no mark: over the same
returns, blocks and embargo, the best configuration on all earlier blocks is re-picked
for each next block. The details give the annualised Sharpe of the stitched
out-of-sample returns, the mean annualised in-sample Sharpe of the picks, and their
ratio, the walk-forward efficiency. Each is null where it is undefined: an out-of-sample
record of all-zero returns has no Sharpe, and the ratio needs a positive in-sample mean.
"""

import math
from collections.abc import Sequence
from decimal import Decimal

import numpy as np

from pipeline.gates.runner import Gate, Measurement
from pipeline.ledger.canonical import JSONValue
from pipeline.runs import GridRun
from pipeline.stats.annualisation import PERIODS_PER_YEAR, annualised_sharpe, simple_returns
from pipeline.stats.overfitting import probability_of_backtest_overfitting
from pipeline.stats.walkforward import walk_forward

N_BLOCKS = 16
EMBARGO_FRACTION = Decimal("0.01")


def measure_pbo(grid: Sequence[GridRun]) -> Measurement:
    """PBO of choosing the best grid configuration in-sample. Raises if it cannot run
    (no grid, fewer than two configurations, different dates, too few days)."""
    dates = [t for t, _ in grid[0].output.equity]
    if any([t for t, _ in run.output.equity] != dates for run in grid[1:]):
        raise ValueError("grid runs cover different dates")
    columns = [simple_returns([float(v) for _, v in run.output.equity]) for run in grid]
    matrix = np.column_stack(columns)
    dropped = matrix.shape[0] % N_BLOCKS
    used = matrix.shape[0] - dropped
    embargo = math.ceil(used * EMBARGO_FRACTION)
    result = probability_of_backtest_overfitting(matrix[dropped:], N_BLOCKS, embargo)
    walk = _walk_forward_details(matrix[dropped:], embargo)
    return Measurement(
        "probability_of_backtest_overfitting",
        Decimal(repr(result.pbo)),
        {
            "n_configurations": len(grid),
            "n_blocks": N_BLOCKS,
            "n_combinations": result.n_combinations,
            "n_returns_used": used,
            "embargo_returns": embargo,
            "oldest_returns_dropped": dropped,
            "flat_halves": result.flat_halves,
            "walk_forward": walk,
        },
    )


def _walk_forward_details(matrix: np.ndarray, embargo: int) -> dict[str, JSONValue]:
    wf = walk_forward(matrix, N_BLOCKS, embargo)
    oos = None if not np.any(wf.out_of_sample) else annualised_sharpe(wf.out_of_sample)
    is_mean = float(np.mean(wf.in_sample_sharpes)) * math.sqrt(PERIODS_PER_YEAR)
    efficiency = oos / is_mean if oos is not None and is_mean > 0 else None
    return {
        "folds": len(wf.chosen),
        "out_of_sample_returns": len(wf.out_of_sample),
        "out_of_sample_sharpe_annualised": None if oos is None else repr(oos),
        "in_sample_sharpe_annualised_mean": repr(is_mean),
        "efficiency": None if efficiency is None else repr(efficiency),
    }


def gate_05(grid: Sequence[GridRun]) -> Gate:
    """Gate 05 for one run's grid, for a gate builder passed to ``run_trial``."""
    return Gate("05", lambda: measure_pbo(grid))
