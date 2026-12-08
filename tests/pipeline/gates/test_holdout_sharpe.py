"""Gate 09's statistic (docs/03 gate 09; owner's rule, 8 Dec 2026; decision 0047).

Why each test matters: gate 09 spends the holdout, so its statistic must put a holdout
far below what development predicts under the mark, far above it at the top (and say
it is above the range, without failing it), and one drawn from the same distribution in
the middle. The expected middle value is computed by hand: with development returns of
+1% and -1% in equal measure and an odd window length, a window's Sharpe is negative
exactly when it draws more losses than gains, probability 1/2, and the holdout's Sharpe
here is 0. A gate that can't be measured must raise (rule 5), and the same seed must
give the same value (CLAUDE.md, seeded randomness).
"""

from decimal import Decimal

import numpy as np
import pytest

from pipeline.gates.holdout_sharpe import PATHS, STATISTIC, holdout_sharpe_percentile
from pipeline.gates.runner import Gate, Mode, Outcome, run_gates
from pipeline.gates.thresholds import load_thresholds
from pipeline.ledger.canonical import canonical_json


def _equity(returns: list[float]) -> list[Decimal]:
    values = [100_000.0]
    for r in returns:
        values.append(values[-1] * (1 + r))
    return [Decimal(repr(v)) for v in values]


DEVELOPMENT = _equity([0.01, -0.01] * 100)
UP = _equity([0.02, 0.01] * 30 + [0.02])  # 61 returns, every one a gain
DOWN = _equity([-0.02, -0.01] * 30 + [-0.02])
FLAT_MEAN = _equity([0.01, -0.01] * 30 + [0.0])  # 61 returns, mean 0


def _rng(seed: int = 1) -> np.random.Generator:
    return np.random.default_rng(seed)


def test_a_holdout_far_above_development_is_at_the_top_and_reported_above_the_range() -> None:
    m = holdout_sharpe_percentile(DEVELOPMENT, UP, _rng())
    assert m.statistic == STATISTIC
    assert m.value == Decimal(1)
    assert m.details["above_range"] is True
    assert m.details["holdout_returns"] == 61
    assert m.details["development_returns"] == 200
    assert m.details["paths"] == PATHS


def test_a_holdout_far_below_development_is_at_the_bottom() -> None:
    m = holdout_sharpe_percentile(DEVELOPMENT, DOWN, _rng())
    assert m.value == Decimal(0)
    assert m.details["above_range"] is False


def test_a_holdout_like_development_is_in_the_middle() -> None:
    m = holdout_sharpe_percentile(DEVELOPMENT, FLAT_MEAN, _rng())
    assert m.value is not None
    # 1/2 by hand; 10,000 paths give a standard error of 0.005.
    assert Decimal("0.48") < m.value < Decimal("0.52")
    assert float(m.details["window_sharpe_p05"]) < 0 < float(m.details["window_sharpe_p95"])  # type: ignore[arg-type]


def test_the_value_is_an_exact_share_of_the_paths_and_the_details_are_canonical() -> None:
    m = holdout_sharpe_percentile(DEVELOPMENT, FLAT_MEAN, _rng(), paths=7)
    assert m.value is not None
    assert (m.value * 7) == (m.value * 7).to_integral_value()
    canonical_json(m.details)


def test_the_same_seed_gives_the_same_value() -> None:
    a = holdout_sharpe_percentile(DEVELOPMENT, FLAT_MEAN, _rng(5))
    b = holdout_sharpe_percentile(DEVELOPMENT, FLAT_MEAN, _rng(5))
    c = holdout_sharpe_percentile(DEVELOPMENT, FLAT_MEAN, _rng(6))
    assert a == b
    assert a.value != c.value


@pytest.mark.parametrize(
    ("development", "holdout", "match"),
    [
        (DEVELOPMENT, _equity([0.01]), "at least two"),
        (_equity([0.01]), UP, "at least two"),
        (DEVELOPMENT, _equity([0.0] * 10), "no variation"),
        (_equity([0.01] * 50), UP, "no variation"),  # every window is flat
    ],
)
def test_a_gate_that_cannot_be_measured_raises(
    development: list[Decimal], holdout: list[Decimal], match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        holdout_sharpe_percentile(development, holdout, _rng())


def test_the_owners_mark_fails_the_bottom_and_passes_the_top() -> None:
    thresholds = load_thresholds(3)

    def judge(holdout: list[Decimal]) -> Outcome:
        gate = Gate("09", lambda: holdout_sharpe_percentile(DEVELOPMENT, holdout, _rng()))
        (result,) = run_gates([gate], thresholds, mode=Mode.STANDARD,
                              applies=lambda _g: True).results  # fmt: skip
        return result.result

    assert judge(DOWN) is Outcome.FAIL
    assert judge(UP) is Outcome.PASS
    assert judge(FLAT_MEAN) is Outcome.PASS
