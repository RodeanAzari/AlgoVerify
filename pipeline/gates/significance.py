"""Gate 06, significance: the Deflated Sharpe Ratio (docs/03, decisions 0014 and 0015).

The statistic is the probability that the trial's true Sharpe exceeds the Sharpe that
the best of N zero-skill trials would reach by chance (Bailey and Lopez de Prado, 2014).

- N is the trial's number in the ledger, every earlier trial of the strategy included.
- V, the variance of Sharpe across trials, is the sample variance (``ddof=1``) of the
  strategy's defined trial Sharpes, never below 1/T. With fewer than two Sharpes there is
  no measured variance and the floor is used.
- All values are per period (decision 0013).

Details record every input, so each result can be checked by hand. The gate only
measures; the runner applies the mark.

The permutation test (decision 0033) is reported beside it, with no mark, when the trial
was rerun on permuted markets (futures): p = (1 + k) / (B + 1), where k of the B
permuted runs have a per-period Sharpe at or above the trial's. A permuted run whose
returns are all zero (it never traded) has Sharpe 0. ``permutations`` None means the
trial kind has no permutation runs (equity), reported as null; an empty sequence means
they were expected and are missing, which is an error.
"""

from collections.abc import Sequence
from decimal import Decimal

import numpy as np

from engine.runner import RunOutput
from pipeline.gates.runner import Gate, Measurement
from pipeline.ledger.canonical import JSONValue
from pipeline.runs import GridRun, TrialHistory
from pipeline.stats.annualisation import sharpe_ratio, simple_returns
from pipeline.stats.deflated_sharpe import (
    expected_max_sharpe,
    probabilistic_sharpe,
    skewness_kurtosis,
)

N_PERMUTATIONS = 100  # owner, 2 Dec (decision 0033): p in steps of 1/101


def _permutation_test(sharpe: float, runs: Sequence[GridRun]) -> dict[str, JSONValue]:
    if not runs:
        raise ValueError("no permutation runs")
    at_or_above = flat = 0
    for run in runs:
        returns = simple_returns([float(v) for _, v in run.output.equity])
        if not np.any(returns):
            flat += 1
            permuted = 0.0
        else:
            permuted = sharpe_ratio(returns)
        at_or_above += permuted >= sharpe
    return {
        "n_permutations": len(runs),
        "at_or_above": at_or_above,
        "flat_runs": flat,
        "p_value": repr((1 + at_or_above) / (len(runs) + 1)),
    }


def sharpe_variance(sharpes: Sequence[float], n_returns: int) -> float:
    """V for gate 06 (decision 0015): the sample variance of the trials' Sharpes, never
    below 1/T; the floor alone with fewer than two Sharpes."""
    if n_returns < 1:
        raise ValueError("n_returns must be at least 1")
    floor = 1.0 / n_returns
    if len(sharpes) < 2:
        return floor
    return max(float(np.var(sharpes, ddof=1)), floor)


def measure_deflated_sharpe(
    output: RunOutput, history: TrialHistory, permutations: Sequence[GridRun] | None = None
) -> Measurement:
    """Deflated Sharpe of the run's daily equity. Raises if any input is undefined.

    Floats in the details are their shortest exact representation, as strings.
    """
    returns = simple_returns([float(v) for _, v in output.equity])
    sharpe = sharpe_ratio(returns)
    skew, kurt = skewness_kurtosis(returns)
    n_returns = len(returns)

    floor = 1.0 / n_returns
    measured = float(np.var(history.sharpes, ddof=1)) if len(history.sharpes) >= 2 else None
    variance = sharpe_variance(history.sharpes, n_returns)
    benchmark = expected_max_sharpe(history.n_trials, variance)
    dsr = probabilistic_sharpe(sharpe, benchmark, n_returns, skew, kurt)
    permutation = None if permutations is None else _permutation_test(sharpe, permutations)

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
            "permutation_test": permutation,
        },
    )


def gate_06(
    output: RunOutput, history: TrialHistory, permutations: Sequence[GridRun] | None = None
) -> Gate:
    """Gate 06 for one run, for a gate builder passed to ``run_trial``."""
    return Gate("06", lambda: measure_deflated_sharpe(output, history, permutations))
