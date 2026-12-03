"""Gate 05, out-of-sample structure: probability of backtest overfitting (decisions 0016, 0017).

The configurations are the trial's grid runs (``pipeline.gates.grid``), each a backtest
of the same data. Their daily returns form the (T x N) matrix; every run must cover
exactly the same dates, or the gate cannot run. With S = 16 blocks, the oldest T mod 16
returns are left out and counted in the details. The combinations are purged (decision
0032): in-sample returns within an embargo of 1% of the returns used, rounded up, of
the out-of-sample half are left out of the in-sample Sharpe.
"""

import math
from collections.abc import Sequence
from decimal import Decimal

import numpy as np

from pipeline.gates.runner import Gate, Measurement
from pipeline.runs import GridRun
from pipeline.stats.annualisation import simple_returns
from pipeline.stats.overfitting import probability_of_backtest_overfitting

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
        },
    )


def gate_05(grid: Sequence[GridRun]) -> Gate:
    """Gate 05 for one run's grid, for a gate builder passed to ``run_trial``."""
    return Gate("05", lambda: measure_pbo(grid))
