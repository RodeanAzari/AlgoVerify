"""Probability of backtest overfitting (PBO) by combinatorially symmetric cross-validation.

Source: D. H. Bailey, J. M. Borwein, M. Lopez de Prado and Q. J. Zhu (2017), "The
Probability of Backtest Overfitting", Journal of Computational Finance 20(4): Algorithm
2.3 (CSCV) and section 3.1 (PBO), read from the authors' PDF (davidhbailey.com).

Input is a (T x N) matrix of per-period returns, one column per configuration of the
strategy, rows synchronous. Rows are cut into S equal contiguous blocks. For each of the
C(S, S/2) ways to pick S/2 blocks as in-sample (the rest, in order, out-of-sample), the
configuration with the best in-sample Sharpe is taken and its out-of-sample rank r among
the N is turned into the logit ln(w / (1 - w)), with w = r / (N + 1). Rank N is best, as
in the paper's example. PBO is the share of logits at or below zero.

Purging and embargo (decision 0032; M. Lopez de Prado (2018), "Advances in Financial
Machine Learning", sections 7.4.1-7.4.2 and 12.4): with ``embargo`` = h, in-sample rows
within h rows of any out-of-sample row, on either side, are left out of the in-sample
Sharpe, so returns that share a position or serial dependence across a block boundary
do not leak between the halves. Out-of-sample rows are all kept.

Choices the paper leaves open, each on the conservative side (decision 0016):

- A logit of exactly zero (out-of-sample exactly at the median) counts as overfit, as in
  the paper's integral from minus infinity to zero.
- Ties for best in-sample: the tied configuration with the worst out-of-sample Sharpe.
- Ties out-of-sample count against the selected configuration (it takes the lowest rank).
- A configuration whose returns in a half are all exactly zero (it did not trade) has
  Sharpe 0 there; such cases are counted in the result. Any other undefined Sharpe raises.
"""

import itertools
import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from pipeline.stats.annualisation import sharpe_ratios


@dataclass(frozen=True)
class OverfittingResult:
    pbo: float
    n_combinations: int
    logits: tuple[float, ...]  # one per combination, in combination order
    flat_halves: int  # (combination, half, configuration) cases with all-zero returns


def selection_logit(in_sample: NDArray[np.float64], out_of_sample: NDArray[np.float64]) -> float:
    """Logit of the out-of-sample relative rank of the best in-sample configuration."""
    n = len(in_sample)
    best = np.flatnonzero(in_sample == np.max(in_sample))
    chosen = best[np.argmin(out_of_sample[best])]
    rank = 1 + int(np.sum(out_of_sample < out_of_sample[chosen]))
    w = rank / (n + 1)
    return math.log(w / (1 - w))


def block_performance(block: NDArray[np.float64]) -> tuple[NDArray[np.float64], int]:
    """Per-period Sharpe of each column, 0 for a column of all-zero returns, and the
    number of such columns."""
    flat = np.all(block == 0.0, axis=0)
    perf = np.zeros(block.shape[1])
    if not np.all(flat):
        perf[~flat] = sharpe_ratios(block[:, ~flat])
    return perf, int(np.sum(flat))


def probability_of_backtest_overfitting(
    returns: NDArray[np.float64], n_blocks: int, embargo: int = 0
) -> OverfittingResult:
    """PBO of choosing the best-Sharpe column of ``returns`` (T x N), with S = ``n_blocks``
    and ``embargo`` rows purged from the in-sample half at each boundary.

    T must divide into S equal blocks; nothing is trimmed here.
    """
    m = np.asarray(returns, dtype=np.float64)
    if m.ndim != 2 or m.shape[1] < 2:
        raise ValueError("returns must be a matrix with at least two configurations")
    if not np.all(np.isfinite(m)):
        raise ValueError("returns contains missing or non-finite values")
    if n_blocks < 2 or n_blocks % 2:
        raise ValueError("the number of blocks must be even and at least 2")
    t = m.shape[0]
    if t % n_blocks or t // 2 < 2:
        raise ValueError("rows must divide into equal blocks, at least two rows per half")
    if embargo < 0:
        raise ValueError("the embargo cannot be negative")

    size = t // n_blocks
    logits: list[float] = []
    flat = 0
    for chosen in itertools.combinations(range(n_blocks), n_blocks // 2):
        in_rows = np.zeros(t, dtype=bool)
        for b in chosen:
            in_rows[b * size : (b + 1) * size] = True
        kept = in_rows
        if embargo:
            window = np.ones(2 * embargo + 1, dtype=np.int64)
            near = np.convolve((~in_rows).astype(np.int64), window, mode="same") > 0
            kept = in_rows & ~near
        if np.sum(kept) < 2:
            raise ValueError("the embargo leaves fewer than two in-sample rows")
        is_perf, is_flat = block_performance(m[kept])
        oos_perf, oos_flat = block_performance(m[~in_rows])
        flat += is_flat + oos_flat
        logits.append(selection_logit(is_perf, oos_perf))

    pbo = sum(1 for x in logits if x <= 0) / len(logits)
    return OverfittingResult(pbo, len(logits), tuple(logits), flat)
