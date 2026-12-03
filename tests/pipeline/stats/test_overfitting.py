"""PBO by CSCV (Bailey, Borwein, Lopez de Prado and Zhu, 2017; decision 0016).

Why it matters: gate 05 rejects a strategy when choosing its best configuration in-sample
does not carry over out-of-sample. The paper gives the algorithm and the ranking
convention but no worked example with published inputs, so the value is checked on a
case computed by hand, on the paper's own ranking example, and on the behaviour the paper
states: a selection with no information has logits near a standard normal (PBO near 0.5),
and a configuration that is truly better gives PBO near 0.
"""

import math

import numpy as np
import pytest

from pipeline.stats.overfitting import probability_of_backtest_overfitting, selection_logit


def _pbo(m: np.ndarray, s: int) -> float:
    return probability_of_backtest_overfitting(m, s).pbo


def test_hand_computed_two_blocks() -> None:
    # Per-block Sharpe (2 rows each, by hand): block 0 = (1.414, 0.707, 0),
    # block 1 = (0, 1.414, 0.707).
    m = np.array(
        [
            [0.03, 0.02, -0.01],
            [0.01, 0.00, 0.01],
            [-0.01, 0.03, 0.02],
            [0.01, 0.01, 0.00],
        ]
    )
    r = probability_of_backtest_overfitting(m, 2)
    # In-sample block 0: best is column 1, out-of-sample rank 1 of 3: w = 1/4.
    # In-sample block 1: best is column 2, out-of-sample rank 2 of 3: w = 1/2, logit 0,
    # which counts as overfit.
    assert r.n_combinations == 2
    assert r.logits == pytest.approx((math.log(1 / 3), 0.0), abs=1e-12)
    assert r.pbo == 1.0
    assert r.flat_halves == 0


def test_embargo_purges_in_sample_rows_next_to_the_out_of_sample_half() -> None:
    # S = 2, three rows per block, columns A and B. Hand-computed Sharpes (mean / sd):
    # rows 0-2: A 0.16, B 0.32; rows 0-1: A 2.12, B -0.71; rows 3-5: A 1.0, B 0;
    # rows 4-5: A 0.71, B 0.
    m = np.array(
        [
            [0.02, 0.00],
            [0.01, -0.01],
            [-0.02, 0.03],  # last in-sample row before block 1: favours B
            [0.01, 0.00],  # first in-sample row after block 0
            [0.02, 0.01],
            [0.00, -0.01],
        ]
    )
    # Without an embargo: IS block 0 picks B, which ranks 1 of 2 out of sample (rows 3-5);
    # IS block 1 picks A, which ranks 1 of 2 on rows 0-2. Logits ln(1/2), ln(1/2).
    plain = probability_of_backtest_overfitting(m, 2)
    assert plain.logits == pytest.approx((math.log(0.5), math.log(0.5)), abs=1e-12)
    # Embargo 1: IS block 0 loses row 2 (before the out-of-sample block), picks A, rank
    # 2 of 2: ln 2. IS block 1 loses row 3 (after it), still picks A: ln(1/2).
    purged = probability_of_backtest_overfitting(m, 2, embargo=1)
    assert purged.logits == pytest.approx((math.log(2), math.log(0.5)), abs=1e-12)
    assert (plain.pbo, purged.pbo) == (1.0, 0.5)


def test_embargo_that_empties_the_in_sample_half_raises() -> None:
    m = np.random.default_rng(0).normal(0, 0.01, (6, 3))  # S = 2: three rows per half
    probability_of_backtest_overfitting(m, 2, embargo=1)  # two in-sample rows remain
    with pytest.raises(ValueError, match="embargo"):
        probability_of_backtest_overfitting(m, 2, embargo=2)  # one remains
    with pytest.raises(ValueError, match="embargo"):
        probability_of_backtest_overfitting(m, 2, embargo=-1)


def test_paper_ranking_example() -> None:
    # Section 2.1: R = (0.5, 1.1, 0.7) ranks (1, 3, 2); R-bar = (0.6, 0.7, 1.3) ranks
    # (1, 2, 3). The in-sample best (the second) has out-of-sample rank 2 of 3: w = 1/2.
    is_, oos = np.array([0.5, 1.1, 0.7]), np.array([0.6, 0.7, 1.3])
    assert selection_logit(is_, oos) == pytest.approx(0.0, abs=1e-15)
    assert selection_logit(is_, np.array([0.6, 1.3, 0.7])) == pytest.approx(math.log(3))


def test_in_sample_tie_takes_the_worse_out_of_sample() -> None:
    assert selection_logit(np.array([1.0, 1.0, 0.0]), np.array([0.5, 0.2, 0.9])) == (
        pytest.approx(math.log(1 / 3))
    )


def test_out_of_sample_tie_counts_against_the_selection() -> None:
    assert selection_logit(np.array([1.0, 0.0, 0.0]), np.array([0.5, 0.5, 0.9])) == (
        pytest.approx(math.log(1 / 3))
    )


@pytest.mark.parametrize(("s", "combinations"), [(2, 2), (4, 6), (8, 70), (16, 12870)])
def test_number_of_combinations(s: int, combinations: int) -> None:
    # Equation (2.3). The paper prints 12,780 for S = 16; C(16, 8) is 12,870.
    m = np.random.default_rng(0).normal(0, 0.01, (s * 2, 3))
    assert probability_of_backtest_overfitting(m, s).n_combinations == combinations


def test_a_truly_better_configuration_gives_zero() -> None:
    rng = np.random.default_rng(7)
    m = rng.normal(0.0, 0.01, (800, 20))
    m[:, 0] += 0.005
    assert _pbo(m, 8) == 0.0


def test_informationless_selection_is_near_one_half() -> None:
    # Section 4: with no information the logits approach a standard normal.
    values = [_pbo(np.random.default_rng(seed).normal(0, 0.01, (800, 20)), 8) for seed in
              range(10)]  # fmt: skip
    assert 0.35 <= float(np.mean(values)) <= 0.65


def test_flat_configuration_has_sharpe_zero_and_is_counted() -> None:
    rng = np.random.default_rng(3)
    m = rng.normal(0.0, 0.01, (40, 3))
    m[:, 2] = 0.0  # never trades
    r = probability_of_backtest_overfitting(m, 2)
    assert r.flat_halves == 2 * 2  # two combinations, two halves each
    m[:, 2] = rng.normal(0.0, 1e-6, 40)  # tiny but varying: defined, not flat
    assert probability_of_backtest_overfitting(m, 2).flat_halves == 0


@pytest.mark.parametrize(
    ("matrix", "s"),
    [
        (np.zeros((8,)), 2),
        (np.random.default_rng(0).normal(0, 0.01, (8, 1)), 2),
        (np.random.default_rng(0).normal(0, 0.01, (8, 3)), 3),
        (np.random.default_rng(0).normal(0, 0.01, (8, 3)), 0),
        (np.random.default_rng(0).normal(0, 0.01, (9, 3)), 2),
        (np.random.default_rng(0).normal(0, 0.01, (2, 3)), 2),
        (np.where(np.eye(8, 3) > 0, np.nan, 0.01), 2),
        (np.full((8, 3), 0.01), 2),
    ],
    ids=["1-d", "one-config", "odd-S", "zero-S", "uneven-blocks", "half-too-short", "nan",
         "constant-nonzero"],
)  # fmt: skip
def test_bad_input_raises(matrix: np.ndarray, s: int) -> None:
    with pytest.raises(ValueError):
        probability_of_backtest_overfitting(matrix, s)
