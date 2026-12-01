"""Gate 06, significance: the Deflated Sharpe Ratio (docs/03, decisions 0014 and 0015).

The statistic is the probability that the trial's true Sharpe exceeds the Sharpe that
the best of N zero-skill trials would reach by chance (Bailey and Lopez de Prado, 2014).

- N is the trial's number in the ledger, every earlier trial of the strategy included.
- V, the variance of Sharpe across trials, is the sample variance (``ddof=1``) of the
  strategy's defined trial Sharpes, never below 1/T. With fewer than two Sharpes there is
  no measured variance and the floor is used.
- All values are per period (decision 0013).

Details record every input, so each result can be checked by hand. The gate only
measures; the runner applies the mark. The permutation test that docs/03 lists beside the
Deflated Sharpe is not built yet.
"""

from decimal import Decimal

import numpy as np

from engine.runner import RunOutput
from pipeline.gates.runner import Gate, Measurement
from pipeline.runs import TrialHistory
from pipeline.stats.annualisation import sharpe_ratio, simple_returns
from pipeline.stats.deflated_sharpe import (
    expected_max_sharpe,
    probabilistic_sharpe,
    skewness_kurtosis,
)


def measure_deflated_sharpe(output: RunOutput, history: TrialHistory) -> Measurement:
    """Deflated Sharpe of the run's daily equity. Raises if any input is undefined.

    Floats in the details are their shortest exact representation, as strings.
    """
    returns = simple_returns([float(v) for _, v in output.equity])
    sharpe = sharpe_ratio(returns)
    skew, kurt = skewness_kurtosis(returns)
    n_returns = len(returns)

    floor = 1.0 / n_returns
    measured = float(np.var(history.sharpes, ddof=1)) if len(history.sharpes) >= 2 else None
    variance = floor if measured is None else max(measured, floor)
    benchmark = expected_max_sharpe(history.n_trials, variance)
    dsr = probabilistic_sharpe(sharpe, benchmark, n_returns, skew, kurt)

    return Measurement(
        "deflated_sharpe",
        Decimal(repr(dsr)),
        {
            "n_trials": history.n_trials,
            "trials_assumed_independent": True,
            "trials_with_sharpe": len(history.sharpes),
            "sharpe_variance_measured": None if measured is None else repr(measured),
            "sharpe_variance_floor": repr(floor),
            "sharpe_variance": repr(variance),
            "expected_max_sharpe": repr(benchmark),
            "sharpe": repr(sharpe),
            "n_returns": n_returns,
            "skewness": repr(skew),
            "kurtosis": repr(kurt),
        },
    )


def gate_06(output: RunOutput, history: TrialHistory) -> Gate:
    """Gate 06 for one run, for a gate builder passed to ``run_trial``."""
    return Gate("06", lambda: measure_deflated_sharpe(output, history))
