"""Deflated Sharpe against the worked example in Bailey and Lopez de Prado (2014), pp. 9-10.

Why it matters: gate 06 passes a strategy only if its Deflated Sharpe clears 0.95. The
paper's example is the one independent check that the threshold SR_0 (eq. 1) and the
non-normality correction (eq. 2) are both right. Its inputs are annualised with 250
observations a year (the paper's choice, used here only to reproduce its numbers).
Printed values are to four decimals, so the tolerance is half the last digit.
"""

import math

import numpy as np
import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from pipeline.stats.deflated_sharpe import (
    expected_max_sharpe,
    probabilistic_sharpe,
    required_sharpe,
    skewness_kurtosis,
)

PAPER_DAYS = 250
PAPER_SHARPE = 2.5 / math.sqrt(PAPER_DAYS)  # annualised 2.5, non-annualised
PAPER_VARIANCE = 0.5 / PAPER_DAYS  # V[{SR_n}] = 1/2 annualised
PAPER_T = 1250
PRINTED = 5e-5


def _paper_dsr(n_trials: int, skew: float, kurt: float) -> float:
    sr0 = expected_max_sharpe(n_trials, PAPER_VARIANCE)
    return probabilistic_sharpe(PAPER_SHARPE, sr0, PAPER_T, skew, kurt)


def test_paper_expected_max_sharpe() -> None:
    assert expected_max_sharpe(100, PAPER_VARIANCE) == pytest.approx(0.1132, abs=PRINTED)


def test_paper_deflated_sharpe_100_trials() -> None:
    assert _paper_dsr(100, -3.0, 10.0) == pytest.approx(0.9004, abs=PRINTED)


def test_paper_deflated_sharpe_46_trials() -> None:
    assert _paper_dsr(46, -3.0, 10.0) == pytest.approx(0.9505, abs=PRINTED)


def test_paper_deflated_sharpe_normal_returns_88_trials() -> None:
    assert _paper_dsr(88, 0.0, 3.0) == pytest.approx(0.9505, abs=PRINTED)


def test_one_trial_threshold_is_zero() -> None:
    # Expected maximum of a single draw is its mean; eq. (1) is undefined at N = 1.
    assert expected_max_sharpe(1, PAPER_VARIANCE) == 0.0


def test_no_variance_across_trials_threshold_is_zero() -> None:
    assert expected_max_sharpe(500, 0.0) == 0.0


def test_psr_at_its_own_benchmark_is_one_half() -> None:
    assert probabilistic_sharpe(0.1, 0.1, 1000, -1.0, 6.0) == pytest.approx(0.5)


def test_moments_hand_computed() -> None:
    # [1, 2, 3, 10]: mean 4, m2 = 25/2, m3 = 45, m4 = 697/2 (exact fractions).
    skew, kurt = skewness_kurtosis([1.0, 2.0, 3.0, 10.0])
    assert skew == pytest.approx(45 / 12.5**1.5, rel=1e-12)
    assert kurt == pytest.approx(1394 / 625, rel=1e-12)


@pytest.mark.parametrize(
    ("n_trials", "variance"),
    [(0, 0.001), (-3, 0.001), (10, -0.001), (10, float("nan")), (10, float("inf"))],
)
def test_bad_threshold_inputs_raise(n_trials: int, variance: float) -> None:
    with pytest.raises(ValueError):
        expected_max_sharpe(n_trials, variance)


@pytest.mark.parametrize(
    "args",
    [
        (0.1, 0.0, 1, 0.0, 3.0),
        (float("nan"), 0.0, 100, 0.0, 3.0),
        (0.1, 0.0, 100, float("inf"), 3.0),
        (2.0, 0.0, 100, 2.0, 1.0),  # impossible moments: spread 1 - 4 + 0 < 0
        (1.0, 0.0, 100, 2.0, 5.0),  # two-point distribution: spread 1 - 2 + 1 = 0
    ],
    ids=["one-return", "nan-sharpe", "inf-skew", "impossible-moments", "zero-spread"],
)
def test_bad_psr_inputs_raise(args: tuple[float, float, int, float, float]) -> None:
    with pytest.raises(ValueError, match="PSR"):
        probabilistic_sharpe(*args)


@pytest.mark.parametrize(
    "returns", [[0.01], [0.01, 0.01, 0.01], [0.01, float("nan"), 0.0]], ids=["one", "flat", "nan"]
)
def test_bad_moment_inputs_raise(returns: list[float]) -> None:
    with pytest.raises(ValueError):
        skewness_kurtosis(returns)


_sharpe = st.floats(min_value=-0.3, max_value=0.3)
_variance = st.floats(min_value=1e-6, max_value=0.05)
_trials = st.integers(min_value=1, max_value=100_000)


@given(_sharpe, _variance, _trials, _trials)
def test_more_trials_never_raise_dsr(sr: float, v: float, a: int, b: int) -> None:
    # docs/07: the Deflated Sharpe does not rise when the trial count rises.
    lo, hi = sorted((a, b))
    dsr = [probabilistic_sharpe(sr, expected_max_sharpe(n, v), 500, -0.5, 5.0) for n in (lo, hi)]
    assert dsr[1] <= dsr[0]


@given(_sharpe, _variance, _variance, st.integers(min_value=2, max_value=100_000))
def test_more_variance_never_raises_dsr(sr: float, v1: float, v2: float, n: int) -> None:
    lo, hi = sorted((v1, v2))
    dsr = [probabilistic_sharpe(sr, expected_max_sharpe(n, v), 500, -0.5, 5.0) for v in (lo, hi)]
    assert dsr[1] <= dsr[0]


@given(_sharpe, _sharpe, st.integers(min_value=2, max_value=5000))
def test_higher_sharpe_never_lowers_psr_normal(s1: float, s2: float, t: int) -> None:
    lo, hi = sorted((s1, s2))
    assert probabilistic_sharpe(hi, 0.0, t, 0.0, 3.0) >= probabilistic_sharpe(lo, 0.0, t, 0.0, 3.0)


@given(st.lists(st.floats(min_value=-0.5, max_value=0.5), min_size=3, max_size=200))
def test_sample_moments_always_give_a_defined_psr(r: list[float]) -> None:
    # Any sample has kurtosis >= 1 + skewness^2, so the PSR denominator stays positive.
    assume(float(np.std(r)) > 1e-6)
    skew, kurt = skewness_kurtosis(r)
    assert kurt >= 1 + skew**2 - 1e-9
    for sr in (-0.5, 0.0, 0.5):
        assert 0.0 <= probabilistic_sharpe(sr, 0.0, len(r), skew, kurt) <= 1.0


# Required Sharpe (decision 0036): the Sharpe a trial needs for its PSR to reach gate
# 06's mark. The viewer shows it, so the owner sees what the trial count costs.


def test_required_sharpe_hand_computed_normal_returns() -> None:
    # Skewness 0, kurtosis 3, SR_0 = 0: SR^2 (T - 1) = z^2 (1 + SR^2 / 2), so
    # SR = z / sqrt(T - 1 - z^2 / 2) with z = 1.6448536269514722 (95%).
    assert required_sharpe(0.0, 1251, 0.0, 3.0, 0.95) == pytest.approx(0.0465487, abs=5e-8)


@pytest.mark.parametrize(("n_trials", "skew", "kurt"), [(46, -3.0, 10.0), (88, 0.0, 3.0)])
def test_required_sharpe_inverts_the_paper_example(n_trials: int, skew: float, kurt: float) -> None:
    # The paper's Sharpe gives DSR 0.9505 at these trial counts, so the Sharpe required
    # for exactly that DSR is the paper's, and for 0.95 it is a little lower.
    sr0 = expected_max_sharpe(n_trials, PAPER_VARIANCE)
    dsr = _paper_dsr(n_trials, skew, kurt)
    assert required_sharpe(sr0, PAPER_T, skew, kurt, dsr) == pytest.approx(PAPER_SHARPE, rel=1e-9)
    below = required_sharpe(sr0, PAPER_T, skew, kurt, 0.95)
    assert below is not None
    assert sr0 < below < PAPER_SHARPE


@given(
    st.floats(min_value=-0.2, max_value=0.3),
    st.integers(min_value=30, max_value=10_000),
    st.floats(min_value=-2.0, max_value=2.0),
    st.floats(min_value=0.0, max_value=20.0),
    st.floats(min_value=0.51, max_value=0.999),
)
def test_required_sharpe_is_the_smallest_that_reaches_the_mark(
    sr0: float, t: int, skew: float, excess: float, p: float
) -> None:
    kurt = 1 + skew**2 + excess  # any sample's kurtosis is at least 1 + skewness^2
    assume(1 - skew * sr0 + (kurt - 1) / 4 * sr0**2 > 0)
    sr = required_sharpe(sr0, t, skew, kurt, p)
    assume(sr is not None)
    assert sr is not None
    assert sr > sr0
    assert probabilistic_sharpe(sr, sr0, t, skew, kurt) == pytest.approx(p, abs=1e-9)
    step = 1e-6 * max(abs(sr), 1e-3)
    assert probabilistic_sharpe(sr - step, sr0, t, skew, kurt) < p


def test_required_sharpe_is_none_when_no_sharpe_reaches_the_mark() -> None:
    # Three returns and kurtosis 10: the PSR levels off near
    # Z(sqrt(T - 1) / sqrt((kurtosis - 1) / 4)) = Z(0.943) = 0.83, below 0.95.
    assert required_sharpe(0.0, 3, 0.0, 10.0, 0.95) is None
    assert max(probabilistic_sharpe(s, 0.0, 3, 0.0, 10.0) for s in (1.0, 10.0, 1e3, 1e6)) < 0.95


def test_required_sharpe_where_the_mark_is_reached_only_over_a_range() -> None:
    # T = 3, kurtosis 4.25, skewness 1.5: A = 2 - 2.7055 * 0.8125 < 0, yet positive skew
    # lifts the PSR above 0.95 between about 0.69 and 19.8 before it levels off below.
    # Hand-solved: f(SR) = -0.19825 SR^2 + 4.05832 SR - 2.70554 has roots 0.68992 and 19.78.
    sr = required_sharpe(0.0, 3, 1.5, 4.25, 0.95)
    assert sr is not None
    assert sr == pytest.approx(0.68992, abs=1e-5)
    assert probabilistic_sharpe(sr, 0.0, 3, 1.5, 4.25) == pytest.approx(0.95, abs=1e-9)
    assert probabilistic_sharpe(sr * 0.99, 0.0, 3, 1.5, 4.25) < 0.95
    assert probabilistic_sharpe(5.0, 0.0, 3, 1.5, 4.25) > 0.95
    assert probabilistic_sharpe(1e4, 0.0, 3, 1.5, 4.25) < 0.95


def test_more_trials_require_a_higher_sharpe() -> None:
    required = [required_sharpe(expected_max_sharpe(n, PAPER_VARIANCE), PAPER_T, -0.5, 5.0, 0.95)
                for n in (1, 2, 10, 100, 1000)]  # fmt: skip
    assert all(r is not None for r in required)
    assert required == sorted(required)  # type: ignore[type-var]
    assert len(set(required)) == len(required)


@pytest.mark.parametrize(
    "args",
    [
        (0.0, 1250, 0.0, 3.0, 0.5),  # at 0.5 the required Sharpe is SR_0 itself: refused
        (0.0, 1250, 0.0, 3.0, 1.0),
        (0.0, 1, 0.0, 3.0, 0.95),
        (math.nan, 1250, 0.0, 3.0, 0.95),
        (0.0, 1250, math.inf, 3.0, 0.95),
        (1.0, 1250, 2.0, 1.0, 0.95),  # spread at SR_0 is 1 - 2 = -1
    ],
)
def test_bad_required_sharpe_inputs_raise(args: tuple[float, int, float, float, float]) -> None:
    with pytest.raises(ValueError):
        required_sharpe(*args)
