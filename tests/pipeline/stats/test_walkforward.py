"""Anchored walk-forward re-selection (decision 0032), checked by hand.

Why it matters: walk-forward shows what re-picking the best grid configuration on past
data would have earned next. A fold that peeked at its own out-of-sample block, kept the
wrong block, or ignored the embargo would report an out-of-sample record that no one
could have had.
"""

import numpy as np
import pytest

from pipeline.stats.walkforward import walk_forward

# Columns A and B, four blocks of two rows. Hand-computed per-period Sharpes (mean/sd):
# rows 0-1: A 2.121, B 0.707 -> A. Rows 0-3: A 0.387, B 1.162 -> B.
# Rows 0-5: A 0.645, B 0.381 -> A.
M = np.array(
    [
        [0.01, 0.00],
        [0.02, 0.02],
        [0.00, 0.03],
        [-0.01, 0.01],
        [0.01, -0.02],
        [0.01, 0.00],
        [0.03, 0.00],
        [0.01, 0.01],
    ]
)


def test_each_fold_picks_on_all_earlier_rows_and_keeps_the_next_block() -> None:
    r = walk_forward(M, 4)
    assert r.chosen == (0, 1, 0)
    np.testing.assert_array_equal(r.out_of_sample, [0.00, -0.01, -0.02, 0.00, 0.03, 0.01])
    assert r.in_sample_sharpes == pytest.approx((2.1213203, 1.1618950, 0.6454972), abs=1e-6)


def test_embargo_leaves_the_last_in_sample_rows_out() -> None:
    # One fold, three rows per block. Rows 0-2: A 0.16, B 0.32 -> B. With the embargo,
    # rows 0-1: A 2.12, B -0.71 -> A.
    m = np.array([[0.02, 0.00], [0.01, -0.01], [-0.02, 0.03],
                  [0.01, 0.00], [0.02, 0.01], [0.00, -0.01]])  # fmt: skip
    assert walk_forward(m, 2).chosen == (1,)
    purged = walk_forward(m, 2, embargo=1)
    assert purged.chosen == (0,)
    np.testing.assert_array_equal(purged.out_of_sample, [0.01, 0.02, 0.00])


def test_tie_in_sample_takes_the_lower_out_of_sample_mean() -> None:
    m = np.array([[0.01, 0.01, 0.0], [0.02, 0.02, 0.0], [0.05, -0.01, 0.0], [0.0, 0.0, 0.0]])
    assert walk_forward(m, 2).chosen == (1,)


def test_flat_in_sample_column_has_sharpe_zero() -> None:
    # Column 1 never traded in sample: Sharpe 0 beats column 0's negative Sharpe.
    m = np.array([[-0.01, 0.0], [-0.02, 0.0], [0.01, 0.02], [0.01, 0.01]])
    r = walk_forward(m, 2)
    assert r.chosen == (1,) and r.in_sample_sharpes == (0.0,)


@pytest.mark.parametrize(
    ("matrix", "s", "embargo"),
    [
        (np.zeros((8, 1)), 4, 0),  # one configuration
        (np.full((8, 2), np.nan), 4, 0),
        (np.ones((7, 2)), 4, 0),  # not equal blocks
        (np.ones((8, 2)), 1, 0),
        (np.zeros((8, 2)), 4, -1),
        (np.zeros((8, 2)), 4, 1),  # first fold keeps one in-sample row
    ],
)
def test_bad_input_raises(matrix: np.ndarray, s: int, embargo: int) -> None:
    with pytest.raises(ValueError):
        walk_forward(matrix, s, embargo)
