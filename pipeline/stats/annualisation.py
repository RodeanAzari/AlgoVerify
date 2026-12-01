"""Periods per year, the Sharpe convention and the risk-free treatment (docs/07, decision 0013).

This is the only place these are defined. Nothing else hard-codes 252.

- Returns are simple daily returns of the equity curve: ``r_t = E_t / E_{t-1} - 1``.
- The risk-free rate is zero, so excess return equals return.
- Sharpe per period is ``mean(r - rf) / std(r)`` with the sample standard deviation
  (``ddof=1``). This per-period value is what the Probabilistic and Deflated Sharpe Ratio
  take (Bailey and Lopez de Prado, 2014).
- Annualised Sharpe is the per-period value times ``sqrt(PERIODS_PER_YEAR)``, which
  assumes returns independent across periods (Lo, 2002, "The Statistics of Sharpe Ratios").

Anything that makes the ratio undefined raises ``ValueError`` so the gate reports
``error``, never a value: a missing or non-finite value, equity at or below zero, fewer
than two returns, or returns with no variation.
"""

import math
from collections.abc import Sequence

import numpy as np
from numpy.typing import NDArray

PERIODS_PER_YEAR = 252
RISK_FREE_RATE = 0.0  # annual

# Below this ratio of standard deviation to |mean| the variation is rounding noise
# (for example equity compounding at a fixed rate), not risk.
_DEGENERATE_STD_RATIO = 1e-9


def _float_array(values: Sequence[float] | NDArray[np.float64], name: str) -> NDArray[np.float64]:
    a = np.asarray(values, dtype=np.float64)
    if a.ndim != 1:
        raise ValueError(f"{name} must be one-dimensional")
    if not np.all(np.isfinite(a)):
        raise ValueError(f"{name} contains missing or non-finite values")
    return a


def simple_returns(equity: Sequence[float] | NDArray[np.float64]) -> NDArray[np.float64]:
    """Simple per-period returns of an equity curve, one fewer than the equity points.

    Equity is in account currency, one point per period, oldest first.
    """
    e = _float_array(equity, "equity")
    if np.any(e <= 0):
        raise ValueError("equity must be above zero for returns to be defined")
    return e[1:] / e[:-1] - 1.0


def sharpe_ratio(returns: Sequence[float] | NDArray[np.float64]) -> float:
    """Per-period Sharpe ratio of simple returns: mean excess return over sample std."""
    r = _float_array(returns, "returns")
    if r.size < 2:
        raise ValueError("Sharpe needs at least two returns")
    excess = r - RISK_FREE_RATE / PERIODS_PER_YEAR
    mean = float(np.mean(excess))
    std = float(np.std(r, ddof=1))
    if std == 0.0 or std <= _DEGENERATE_STD_RATIO * abs(mean):
        raise ValueError("returns have no variation; Sharpe is undefined")
    return mean / std


def sharpe_ratios(returns: NDArray[np.float64]) -> NDArray[np.float64]:
    """Per-period Sharpe of each column of a (periods x series) matrix; same convention
    and the same errors as ``sharpe_ratio``, for speed when there are many columns."""
    r = np.asarray(returns, dtype=np.float64)
    if r.ndim != 2:
        raise ValueError("returns must be a two-dimensional matrix")
    if not np.all(np.isfinite(r)):
        raise ValueError("returns contains missing or non-finite values")
    if r.shape[0] < 2:
        raise ValueError("Sharpe needs at least two returns")
    mean = np.mean(r - RISK_FREE_RATE / PERIODS_PER_YEAR, axis=0)
    std = np.std(r, axis=0, ddof=1)
    if np.any((std == 0.0) | (std <= _DEGENERATE_STD_RATIO * np.abs(mean))):
        raise ValueError("returns have no variation; Sharpe is undefined")
    return np.asarray(mean / std, dtype=np.float64)


def annualised_sharpe(returns: Sequence[float] | NDArray[np.float64]) -> float:
    """Sharpe ratio annualised with ``PERIODS_PER_YEAR`` periods; risk-free rate zero."""
    return sharpe_ratio(returns) * math.sqrt(PERIODS_PER_YEAR)
