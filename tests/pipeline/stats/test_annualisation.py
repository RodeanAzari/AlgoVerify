"""Sharpe convention against hand-computed values (decision 0013, docs/07 "Annualisation").

Why it matters: gates 03 and 06 judge Sharpe values against fixed marks, so a change of
convention (population vs sample std, 252 vs 365 periods, a non-zero risk-free rate)
would silently move every verdict. The literals below were computed by hand with exact
decimal arithmetic, not with this module.
"""

import math

import numpy as np
import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from pipeline.stats.annualisation import (
    PERIODS_PER_YEAR,
    RISK_FREE_RATE,
    annualised_sharpe,
    sharpe_ratio,
    sharpe_ratios,
    simple_returns,
)

# mean 0.005, sample variance 0.0013 / 3, sample std 0.020816659994661327
RETURNS = [0.01, -0.02, 0.03, 0.0]
SHARPE = 0.2401922307076307
ANNUAL_SHARPE = 3.8129334558134552


def test_convention_is_the_owners_choice() -> None:
    assert PERIODS_PER_YEAR == 252
    assert RISK_FREE_RATE == 0.0


def test_sharpe_hand_computed() -> None:
    # Population std (ddof=0) would give 0.2773...; annualising with 365 would give 4.589...
    assert sharpe_ratio(RETURNS) == pytest.approx(SHARPE, rel=1e-12)
    assert annualised_sharpe(RETURNS) == pytest.approx(ANNUAL_SHARPE, rel=1e-12)


def test_negative_sharpe_keeps_its_sign() -> None:
    assert sharpe_ratio([-x for x in RETURNS]) == pytest.approx(-SHARPE, rel=1e-12)


def test_simple_returns_hand_computed() -> None:
    np.testing.assert_allclose(simple_returns([100.0, 110.0, 99.0, 99.0]), [0.1, -0.1, 0.0])


def test_returns_from_equity_feed_sharpe() -> None:
    equity = [100.0, 101.0, 98.98, 101.9494, 101.9494]  # built from RETURNS
    assert sharpe_ratio(simple_returns(equity)) == pytest.approx(SHARPE, rel=1e-9)


@pytest.mark.parametrize(
    "returns",
    [
        [],
        [0.01],
        [0.0, 0.0, 0.0],
        [0.01, 0.01, 0.01],
        [0.01, float("nan"), 0.02],
        [0.01, float("inf"), 0.02],
        [[0.01, 0.02], [0.03, 0.04]],
    ],
    ids=["empty", "one", "zeros", "constant", "nan", "inf", "two-dimensional"],
)
def test_undefined_sharpe_raises(returns: list[float]) -> None:
    with pytest.raises(ValueError, match=r"Sharpe|returns"):
        sharpe_ratio(returns)


def test_fixed_compounding_is_not_a_huge_sharpe() -> None:
    # Returns differ only by rounding: the std is tiny but not zero.
    equity = 100.0 * 1.0003 ** np.arange(500, dtype=np.float64)
    r = simple_returns(equity)
    assert float(np.std(r, ddof=1)) > 0.0
    with pytest.raises(ValueError, match="no variation"):
        sharpe_ratio(r)


@pytest.mark.parametrize(
    "equity",
    [[100.0, 0.0, 50.0], [100.0, -5.0], [100.0, float("nan"), 101.0], [100.0, float("inf")]],
    ids=["zero", "negative", "nan", "inf"],
)
def test_bad_equity_raises(equity: list[float]) -> None:
    with pytest.raises(ValueError, match="equity"):
        simple_returns(equity)


_returns = st.lists(
    st.floats(min_value=-0.5, max_value=0.5, allow_nan=False, allow_subnormal=False),
    min_size=2,
    max_size=300,
)


def _defined(r: list[float]) -> bool:
    a = np.asarray(r)
    return float(np.std(a, ddof=1)) > 1e-6


@given(_returns, st.floats(min_value=0.01, max_value=100.0))
def test_scale_invariant(r: list[float], c: float) -> None:
    # With zero risk-free, leverage does not change Sharpe.
    assume(_defined(r))
    assert sharpe_ratio([c * x for x in r]) == pytest.approx(sharpe_ratio(r), rel=1e-9, abs=1e-9)


@given(_returns)
def test_annualised_is_per_period_times_root_252(r: list[float]) -> None:
    assume(_defined(r))
    assert annualised_sharpe(r) == pytest.approx(sharpe_ratio(r) * math.sqrt(252), rel=1e-12)


@given(_returns)
def test_order_does_not_matter(r: list[float]) -> None:
    assume(_defined(r))
    assert sharpe_ratio(r[::-1]) == pytest.approx(sharpe_ratio(r), rel=1e-9, abs=1e-12)


def test_sharpe_ratios_by_column_match_sharpe_ratio() -> None:
    m = np.column_stack([RETURNS, [-x for x in RETURNS], [0.02, 0.01, -0.01, 0.005]])
    expected = [sharpe_ratio(m[:, j]) for j in range(3)]
    np.testing.assert_allclose(sharpe_ratios(m), expected, rtol=1e-12)
    assert sharpe_ratios(m)[0] == pytest.approx(SHARPE, rel=1e-12)


@pytest.mark.parametrize(
    "matrix",
    [
        np.array([0.01, 0.02]),
        np.array([[0.01, 0.02]]),
        np.array([[0.01, 0.0], [0.02, 0.0]]),
        np.array([[0.01, 0.01], [0.02, 0.01], [0.0, 0.01]]),
        np.array([[0.01, np.nan], [0.02, 0.01]]),
    ],
    ids=["one-dimensional", "one-row", "zero-column", "constant-column", "nan"],
)
def test_sharpe_ratios_undefined_raises(matrix: np.ndarray) -> None:
    with pytest.raises(ValueError, match=r"Sharpe|returns"):
        sharpe_ratios(matrix)
