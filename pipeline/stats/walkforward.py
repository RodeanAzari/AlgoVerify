"""Anchored walk-forward re-selection over a grid of configurations (decision 0032).

Input is a (T x N) matrix of per-period returns, one column per configuration, rows
synchronous, cut into S equal contiguous blocks. For each block k = 1 .. S-1 in turn,
the configuration with the best Sharpe on every row before block k is chosen, and its
returns on block k are kept. The kept returns, in order, are the walk-forward
out-of-sample record: what re-picking the best configuration on past data each time
would have earned on the next stretch.

The rules match PBO's (``pipeline.stats.overfitting``), so the two can be read
together: ``embargo`` = h leaves the last h in-sample rows out of the choice; a column
of all-zero in-sample returns has Sharpe 0; any other undefined Sharpe raises. Ties for
best in-sample take the tied configuration with the lowest mean out-of-sample return,
the conservative side.
"""

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from pipeline.stats.overfitting import block_performance


@dataclass(frozen=True)
class WalkForwardResult:
    out_of_sample: NDArray[np.float64]  # blocks 1 .. S-1, the chosen column's returns
    chosen: tuple[int, ...]  # column chosen for each fold
    in_sample_sharpes: tuple[float, ...]  # per-period Sharpe of each choice, in sample


def walk_forward(
    returns: NDArray[np.float64], n_blocks: int, embargo: int = 0
) -> WalkForwardResult:
    """Walk-forward re-selection of the best-Sharpe column of ``returns`` (T x N) over
    S = ``n_blocks`` folds. T must divide into S equal blocks; nothing is trimmed here."""
    m = np.asarray(returns, dtype=np.float64)
    if m.ndim != 2 or m.shape[1] < 2:
        raise ValueError("returns must be a matrix with at least two configurations")
    if not np.all(np.isfinite(m)):
        raise ValueError("returns contains missing or non-finite values")
    if n_blocks < 2 or m.shape[0] % n_blocks:
        raise ValueError("rows must divide into at least two equal blocks")
    if embargo < 0:
        raise ValueError("the embargo cannot be negative")
    size = m.shape[0] // n_blocks
    if size - embargo < 2:
        raise ValueError("the embargo leaves fewer than two in-sample rows in the first fold")

    kept: list[NDArray[np.float64]] = []
    chosen: list[int] = []
    sharpes: list[float] = []
    for k in range(1, n_blocks):
        perf, _ = block_performance(m[: k * size - embargo])
        oos = m[k * size : (k + 1) * size]
        best = np.flatnonzero(perf == np.max(perf))
        pick = int(best[np.argmin(np.mean(oos[:, best], axis=0))])
        kept.append(oos[:, pick])
        chosen.append(pick)
        sharpes.append(float(perf[pick]))
    return WalkForwardResult(np.concatenate(kept), tuple(chosen), tuple(sharpes))
