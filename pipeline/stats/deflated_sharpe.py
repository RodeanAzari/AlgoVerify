"""Probabilistic and Deflated Sharpe Ratio.

Source: D. H. Bailey and M. Lopez de Prado (2014), "The Deflated Sharpe Ratio: Correcting
for Selection Bias, Backtest Overfitting and Non-Normality", Journal of Portfolio
Management 40(5), equations (1) and (2) and the numerical example on pp. 9-10.

Conventions (all per period, never annualised; see ``pipeline.stats.annualisation``):

- Sharpe is the per-period value of ``annualisation.sharpe_ratio``.
- ``n_returns`` is the sample length T; the PSR scales by ``sqrt(T - 1)`` as in eq. (2).
- Kurtosis is raw kurtosis (3 for a normal distribution), not excess kurtosis.
- Skewness and kurtosis of a return series are the moment estimators
  ``m3 / m2**1.5`` and ``m4 / m2**2`` with central moments divided by T. The paper takes
  them as given and does not name an estimator.
- ``sharpe_variance`` is the variance of the per-period Sharpe estimates across trials.
- ``n_trials`` is the number of independent trials. Counting every trial as independent
  overstates it when trials are correlated, which raises the bar (appendix A.3), so the
  error is on the conservative side.
"""

import math
from collections.abc import Sequence
from statistics import NormalDist

import numpy as np
from numpy.typing import NDArray

from pipeline.stats.annualisation import sharpe_ratio

_EULER_MASCHERONI = 0.5772156649015329
_Z = NormalDist()


def expected_max_sharpe(n_trials: int, sharpe_variance: float) -> float:
    """Expected maximum of ``n_trials`` Sharpe estimates when the true Sharpe is zero, eq. (1).

    This is the rejection threshold SR_0 of the Deflated Sharpe Ratio. For one trial the
    expected maximum is the mean, zero; eq. (1) is undefined there (Z^-1 of 0).
    """
    if n_trials < 1:
        raise ValueError("n_trials must be at least 1")
    if not math.isfinite(sharpe_variance) or sharpe_variance < 0:
        raise ValueError("sharpe_variance must be finite and not negative")
    if n_trials == 1:
        return 0.0
    g = _EULER_MASCHERONI
    return math.sqrt(sharpe_variance) * (
        (1 - g) * _Z.inv_cdf(1 - 1 / n_trials) + g * _Z.inv_cdf(1 - 1 / (n_trials * math.e))
    )


def probabilistic_sharpe(
    sharpe: float, benchmark: float, n_returns: int, skewness: float, kurtosis: float
) -> float:
    """Probability that the true Sharpe exceeds ``benchmark``, the PSR inside eq. (2)."""
    values = (sharpe, benchmark, skewness, kurtosis)
    if not all(math.isfinite(v) for v in values):
        raise ValueError("PSR inputs must be finite")
    if n_returns < 2:
        raise ValueError("PSR needs at least two returns")
    spread = 1 - skewness * sharpe + (kurtosis - 1) / 4 * sharpe**2
    if spread <= 0:
        raise ValueError("PSR is undefined for these moments")
    return _Z.cdf((sharpe - benchmark) * math.sqrt(n_returns - 1) / math.sqrt(spread))


def skewness_kurtosis(returns: Sequence[float] | NDArray[np.float64]) -> tuple[float, float]:
    """Moment estimators of skewness and raw kurtosis (normal: 0 and 3)."""
    r = np.asarray(returns, dtype=np.float64)
    if r.ndim != 1 or r.size < 2 or not np.all(np.isfinite(r)):
        raise ValueError("returns must be one-dimensional, finite, at least two values")
    d = r - np.mean(r)
    m2 = float(np.mean(d**2))
    if m2 == 0.0:
        raise ValueError("returns have no variation; moments are undefined")
    return float(np.mean(d**3)) / m2**1.5, float(np.mean(d**4)) / m2**2


def deflated_sharpe(
    returns: Sequence[float] | NDArray[np.float64], n_trials: int, sharpe_variance: float
) -> float:
    """Deflated Sharpe Ratio of the selected trial's per-period returns, eq. (2).

    The probability that its true Sharpe exceeds the expected maximum of ``n_trials``
    trials with zero true Sharpe.
    """
    sharpe = sharpe_ratio(returns)
    skew, kurt = skewness_kurtosis(returns)
    benchmark = expected_max_sharpe(n_trials, sharpe_variance)
    return probabilistic_sharpe(sharpe, benchmark, len(returns), skew, kurt)
