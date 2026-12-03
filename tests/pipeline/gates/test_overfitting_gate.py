"""Gate 05 on a trial's grid runs (decisions 0016, 0017).

Why it matters: this gate turns the grid's backtests into the PBO judged against the
owner's 0.3 mark. The returns must be the grid's own, aligned date for date, cut to 16
equal blocks by leaving out the oldest days (the owner's rule), and anything that stops
the statistic from being computed honestly must be an error, never a pass.
"""

import math
from decimal import Decimal

import numpy as np
import pytest
from numpy.typing import NDArray

from engine.runner import RunOutput
from pipeline.gates.overfitting import gate_05, measure_pbo
from pipeline.gates.runner import Mode, Outcome, run_gates
from pipeline.gates.thresholds import load_thresholds
from pipeline.runs import GridRun
from pipeline.stats.annualisation import annualised_sharpe
from pipeline.stats.overfitting import probability_of_backtest_overfitting
from pipeline.stats.walkforward import walk_forward

DAY = 86_400


def _grid(returns: np.ndarray, start: int = 0) -> list[GridRun]:
    runs = []
    for j in range(returns.shape[1]):
        equity = 100_000.0 * np.cumprod(np.concatenate([[1.0], 1.0 + returns[:, j]]))
        points = [((start + i) * DAY, Decimal(repr(float(v)))) for i, v in enumerate(equity)]
        runs.append(GridRun({"x": str(j)}, RunOutput([], points, "")))
    return runs


def _returns_of(grid: list[GridRun]) -> NDArray[np.float64]:
    eq = np.array([[float(v) for _, v in g.output.equity] for g in grid]).T
    return np.asarray(eq[1:] / eq[:-1] - 1.0, dtype=np.float64)


def _judge(grid: list[GridRun]) -> Outcome:
    verdict = run_gates([gate_05(grid)], load_thresholds(2), mode=Mode.STANDARD,
                        applies=lambda _g: True)  # fmt: skip
    return verdict.results[0].result


def test_oldest_days_are_dropped_to_a_multiple_of_16() -> None:
    rng = np.random.default_rng(1)
    r = rng.normal(0.0, 0.01, (16 * 6 + 5, 8))
    r[:5, 0] += 0.05  # the oldest five days favour column 0 strongly
    grid = _grid(r)
    m = measure_pbo(grid)
    rets = _returns_of(grid)
    expected = probability_of_backtest_overfitting(rets[5:], 16, embargo=1).pbo
    newest_dropped = probability_of_backtest_overfitting(rets[:-5], 16, embargo=1).pbo
    assert expected != newest_dropped  # the test can tell which end was cut
    assert m.value == Decimal(repr(expected))
    assert m.details["oldest_returns_dropped"] == 5
    assert m.details["n_returns_used"] == 96
    assert m.details["n_configurations"] == 8
    assert m.details["n_combinations"] == 12870
    assert m.details["embargo_returns"] == 1  # 1% of 96, rounded up


@pytest.mark.parametrize(("days", "embargo"), [(1264, 13), (1200, 12)])
def test_embargo_is_one_percent_of_the_returns_used_rounded_up(days: int, embargo: int) -> None:
    # Decision 0032. 1264 days: 12.64 -> 13. 1200: exactly 12, not rounded to 13.
    grid = _grid(np.random.default_rng(6).normal(0.0, 0.01, (days, 2)))
    assert measure_pbo(grid).details["embargo_returns"] == embargo


def test_a_clearly_better_configuration_passes() -> None:
    rng = np.random.default_rng(2)
    r = rng.normal(0.0, 0.01, (512, 20))
    r[:, 7] += 0.004
    assert _judge(_grid(r)) is Outcome.PASS


def test_choosing_among_noise_mostly_fails() -> None:
    # Decision 0016: on no-edge configurations PBO <= 0.3 in about 7-13% of cases, so a
    # few passes are expected; most must fail.
    outcomes = [_judge(_grid(np.random.default_rng(seed).normal(0, 0.01, (512, 20))))
                for seed in range(30, 36)]  # fmt: skip
    assert outcomes.count(Outcome.FAIL) >= 5


def test_different_dates_are_an_error() -> None:
    rng = np.random.default_rng(3)
    grid = _grid(rng.normal(0, 0.01, (64, 4)))
    shifted = _grid(rng.normal(0, 0.01, (64, 1)), start=1)
    assert _judge(grid[:3] + shifted) is Outcome.ERROR


@pytest.mark.parametrize("n_configs", [0, 1])
def test_too_few_configurations_is_an_error(n_configs: int) -> None:
    grid = _grid(np.random.default_rng(4).normal(0, 0.01, (64, 2)))[:n_configs]
    assert _judge(grid) is Outcome.ERROR


def test_too_few_days_is_an_error() -> None:
    assert _judge(_grid(np.random.default_rng(5).normal(0, 0.01, (15, 4)))) is Outcome.ERROR


def test_walk_forward_is_reported_over_the_same_returns_blocks_and_embargo() -> None:
    rng = np.random.default_rng(7)
    r = rng.normal(0.0, 0.01, (16 * 4 + 3, 5))
    r[:, 2] += 0.003
    grid = _grid(r)
    wf = measure_pbo(grid).details["walk_forward"]
    expected = walk_forward(_returns_of(grid)[3:], 16, embargo=1)  # oldest 3 dropped; h = 1
    assert isinstance(wf, dict)
    assert wf["folds"] == 15
    assert wf["out_of_sample_returns"] == 60
    oos = annualised_sharpe(expected.out_of_sample)
    is_mean = float(np.mean(expected.in_sample_sharpes)) * math.sqrt(252)
    assert wf["out_of_sample_sharpe_annualised"] == repr(oos)
    assert wf["in_sample_sharpe_annualised_mean"] == repr(is_mean)
    assert wf["efficiency"] == repr(oos / is_mean)


def test_walk_forward_values_are_null_where_undefined() -> None:
    r = np.zeros((64, 3))
    r[:4] = np.random.default_rng(8).normal(0.0, 0.01, (4, 3))  # trades in block 0 only
    wf = measure_pbo(_grid(r)).details["walk_forward"]
    assert isinstance(wf, dict)
    assert wf["out_of_sample_sharpe_annualised"] is None
    assert wf["efficiency"] is None
    r = np.random.default_rng(9).normal(-0.002, 0.01, (64, 3))  # every pick loses in sample
    wf = measure_pbo(_grid(r)).details["walk_forward"]
    assert isinstance(wf, dict)
    assert wf["in_sample_sharpe_annualised_mean"] is not None
    assert float(str(wf["in_sample_sharpe_annualised_mean"])) <= 0
    assert wf["efficiency"] is None
